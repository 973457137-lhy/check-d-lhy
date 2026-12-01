import 'package:flutter/widgets.dart';
import 'package:url_launcher/url_launcher.dart';

import 'agent_school_browser_contract.dart';

AgentSchoolBrowser createSchoolBrowser() => FallbackSchoolBrowser();

class FallbackSchoolBrowser implements AgentSchoolBrowser {
  @override
  bool get canExtract => false;
  @override
  String get capabilityNote =>
      '用系统浏览器在学校网站登录。请核对登录账号，再将课表网页另存为 HTML、复制课表文字或裁剪截图到这里。';
  @override
  Future<void> open(Uri url) async {
    validateSchoolUrl(url.toString());
    if (!await launchUrl(url, mode: LaunchMode.externalApplication)) {
      throw const FormatException('系统浏览器未能打开，请复制学校地址到浏览器后登录。');
    }
  }

  @override
  Widget buildView() => const SizedBox.shrink();
  @override
  Future<Object?> extract() async => null;
  @override
  void dispose() {}
}
