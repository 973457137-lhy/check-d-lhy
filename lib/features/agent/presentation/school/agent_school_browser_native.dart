import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:webview_flutter/webview_flutter.dart' as mobile;

import 'agent_school_browser_contract.dart';
import 'agent_school_browser_fallback.dart';

AgentSchoolBrowser createSchoolBrowser() => switch (defaultTargetPlatform) {
  TargetPlatform.android ||
  TargetPlatform.iOS ||
  TargetPlatform.macOS => _WebKitOrAndroidSchoolBrowser(),
  _ => FallbackSchoolBrowser(),
};

class _WebKitOrAndroidSchoolBrowser implements AgentSchoolBrowser {
  static Future<void> _closing = Future<void>.value();
  mobile.WebViewController? _controller;
  final _host = ValueNotifier<String?>(null);
  bool _disposed = false;
  @override
  bool get canExtract => true;
  @override
  String get capabilityNote =>
      '在下方教务网页自行登录并打开课表，再点击提取。仅提取可见表格；图片、Canvas和跨域框架请改发截图。';
  @override
  Future<void> open(Uri url) async {
    validateSchoolUrl(url.toString());
    if (_disposed) return;
    await _closing;
    if (_disposed) return;
    final controller = _controller ??= mobile.WebViewController();
    await _clearSiteData(controller);
    if (_disposed) return;
    await controller.setJavaScriptMode(mobile.JavaScriptMode.unrestricted);
    await controller.setNavigationDelegate(
      mobile.NavigationDelegate(
        onUrlChange: (change) {
          if (!_disposed) _host.value = Uri.tryParse(change.url ?? '')?.host;
        },
        onNavigationRequest: (request) {
          if (!request.isMainFrame) return mobile.NavigationDecision.navigate;
          try {
            validateSchoolUrl(request.url);
            return mobile.NavigationDecision.navigate;
          } catch (_) {
            return mobile.NavigationDecision.prevent;
          }
        },
      ),
    );
    if (!_disposed) {
      _host.value = url.host;
      await controller.loadRequest(url);
    }
  }

  @override
  Widget buildView() => _controller == null
      ? const SizedBox.shrink()
      : Column(
          children: [
            ValueListenableBuilder<String?>(
              valueListenable: _host,
              builder: (context, host, _) => Padding(
                padding: const EdgeInsets.all(6),
                child: Text('当前网站　${host ?? ''}', maxLines: 2),
              ),
            ),
            Expanded(child: mobile.WebViewWidget(controller: _controller!)),
          ],
        );

  static Future<void> _clearSiteData(
    mobile.WebViewController controller,
  ) async {
    if (defaultTargetPlatform == TargetPlatform.android) {
      await mobile.WebViewCookieManager().clearCookies();
      await controller.clearLocalStorage();
      await controller.clearCache();
    } else {
      await const MethodChannel(
        'check_d/school_browser',
      ).invokeMethod<void>('clearSiteData');
    }
  }

  @override
  Future<Object?> extract() async {
    final controller = _controller;
    if (controller == null || _disposed) {
      throw const FormatException('请先打开课表网页。');
    }
    validateSchoolUrl(await controller.currentUrl() ?? '');
    return controller.runJavaScriptReturningResult(agentSchoolExtractionScript);
  }

  @override
  void dispose() {
    _disposed = true;
    _host.dispose();
    final controller = _controller;
    if (controller != null) {
      // A new session waits for the previous one, then clears again before
      // accepting credentials. The store belongs to this app's WebView.
      _closing = controller
          .loadHtmlString('')
          .then((_) => _clearSiteData(controller))
          .catchError((_) {});
    }
  }
}
