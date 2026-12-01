import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

Future<void> showWorkBuddyGuide(BuildContext context) => showDialog<void>(
  context: context,
  builder: (context) => AlertDialog(
    title: const Text('在 WorkBuddy 使用 CheckD'),
    content: const SingleChildScrollView(
      child: Text(
        '打开 WorkBuddy，在「专家·技能·连接器」中找到团队分享的 CheckD 专属专家。也可以从团队发来的专家邀请链接进入。\n\n'
        '首次使用时，按连接器提示登录自己的 CheckD 账号，核对授权范围。若看不到专家或连接器，请向团队索取分享入口。\n\n'
        '连接后，可以试试问专家：“我今天有哪些任务？”可用操作以连接器显示的权限为准。',
        style: TextStyle(height: 1.55),
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('关闭'),
      ),
      FilledButton.icon(
        icon: const Icon(Icons.open_in_new, size: 16),
        label: const Text('打开 WorkBuddy 官网'),
        onPressed: () async {
          const url = 'https://cloud.tencent.com/product/workbuddy';
          final messenger = ScaffoldMessenger.of(context);
          try {
            if (await launchUrl(
              Uri.parse(url),
              mode: LaunchMode.externalApplication,
            )) {
              return;
            }
          } on PlatformException {
            // Some desktop installations have no browser handler.
          }
          await Clipboard.setData(const ClipboardData(text: url));
          if (messenger.mounted) {
            messenger.showSnackBar(
              const SnackBar(content: Text('官网地址已复制，可粘贴到浏览器打开。')),
            );
          }
        },
      ),
    ],
  ),
);
