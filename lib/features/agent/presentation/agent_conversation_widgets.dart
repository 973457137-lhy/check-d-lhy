import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../../core/theme/app_skin.dart';
import '../../../core/theme/app_theme.dart';
import '../../../shared/widgets/mascot.dart';
import '../domain/agent_models.dart';
import 'workbuddy_guide.dart';

class AgentSheepAvatar extends StatelessWidget {
  const AgentSheepAvatar({required this.size, super.key});
  final double size;

  @override
  Widget build(BuildContext context) => ClipRRect(
    borderRadius: BorderRadius.circular(size * .28),
    child: Image.asset(
      AppSkinHost.current.logoAsset,
      width: size,
      height: size,
      excludeFromSemantics: true,
    ),
  );
}

class AgentWelcome extends StatelessWidget {
  const AgentWelcome({required this.onSuggestion, super.key});

  final ValueChanged<String> onSuggestion;

  @override
  Widget build(BuildContext context) {
    const shortcuts = [
      (Icons.calendar_today_outlined, '根据课表安排本周学习'),
      (Icons.edit_calendar_outlined, '帮我修改一项任务'),
      (Icons.history_rounded, '总结本周的真实进度'),
    ];
    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth > 480;
        return Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 540),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DecoratedBox(
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(22),
                    gradient: LinearGradient(
                      begin: Alignment.bottomLeft,
                      end: Alignment.topRight,
                      colors: [
                        AppColors.surfaceSoft,
                        AppColors.blueMist.withValues(alpha: .68),
                      ],
                    ),
                  ),
                  child: Padding(
                    padding: EdgeInsets.fromLTRB(
                      wide ? 24 : 16,
                      16,
                      wide ? 18 : 8,
                      16,
                    ),
                    child: Row(
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                '先说说，你想完成什么？',
                                style: Theme.of(context).textTheme.titleLarge
                                    ?.copyWith(
                                      fontSize: wide ? 24 : 20,
                                      height: 1.35,
                                      fontWeight: FontWeight.w700,
                                      color: AppColors.ink,
                                    ),
                              ),
                              const SizedBox(height: 7),
                              Text(
                                '聊聊今天的事，或一起翻翻课表。',
                                style: TextStyle(
                                  color: AppColors.muted,
                                  height: 1.5,
                                ),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(width: 8),
                        ExcludeSemantics(
                          child: CheckDSheep(
                            state: SheepState.focus,
                            size: wide ? 106 : 76,
                            framed: false,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 14),
                for (var i = 0; i < shortcuts.length; i++) ...[
                  if (i > 0)
                    Divider(
                      height: 1,
                      indent: 44,
                      endIndent: 10,
                      color: AppColors.border.withValues(alpha: .55),
                    ),
                  TextButton(
                    onPressed: () => onSuggestion(shortcuts[i].$2),
                    style: TextButton.styleFrom(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 10,
                      ),
                      minimumSize: const Size(0, 46),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(12),
                      ),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          shortcuts[i].$1,
                          size: 19,
                          color: AppColors.primaryStrong,
                        ),
                        const SizedBox(width: 14),
                        Expanded(
                          child: Text(
                            shortcuts[i].$2,
                            style: TextStyle(color: AppColors.ink),
                            textAlign: TextAlign.start,
                          ),
                        ),
                        Icon(
                          Icons.north_west_rounded,
                          size: 15,
                          color: AppColors.muted,
                        ),
                      ],
                    ),
                  ),
                ],
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    onPressed: () => showWorkBuddyGuide(context),
                    icon: const Icon(Icons.hub_outlined, size: 17),
                    label: const Text('也可以在 WorkBuddy 找 CheckD 专家'),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class AgentConversationMessage extends StatelessWidget {
  const AgentConversationMessage({required this.message, super.key});
  final AgentChatMessage message;

  @override
  Widget build(BuildContext context) {
    final user = message.role == 'user';
    final text = SelectableText(
      message.text,
      style: TextStyle(color: AppColors.ink, fontSize: 15, height: 1.65),
    );
    final time = DateFormat.Hm().format(message.createdAt.toLocal());
    final caption = Theme.of(
      context,
    ).textTheme.labelSmall?.copyWith(color: AppColors.muted);
    return LayoutBuilder(
      builder: (context, constraints) => Padding(
        padding: const EdgeInsets.only(bottom: 20),
        child: Align(
          alignment: user ? Alignment.centerRight : Alignment.centerLeft,
          child: ConstrainedBox(
            constraints: BoxConstraints(
              maxWidth: user
                  ? (constraints.maxWidth * .85).clamp(0, 540).toDouble()
                  : 660,
            ),
            child: user
                ? Column(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      DecoratedBox(
                        decoration: BoxDecoration(
                          color: Color.alphaBlend(
                            AppColors.primary.withValues(alpha: .12),
                            AppColors.surface,
                          ),
                          borderRadius: const BorderRadius.only(
                            topLeft: Radius.circular(18),
                            topRight: Radius.circular(18),
                            bottomLeft: Radius.circular(18),
                            bottomRight: Radius.circular(5),
                          ),
                        ),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 9,
                          ),
                          child: text,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(time, style: caption),
                    ],
                  )
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const AgentSheepAvatar(size: 34),
                          const SizedBox(width: 8),
                          Text(
                            '小羊',
                            style: Theme.of(context).textTheme.titleSmall
                                ?.copyWith(
                                  color: AppColors.ink,
                                  fontWeight: FontWeight.w700,
                                ),
                          ),
                          const SizedBox(width: 8),
                          Text(time, style: caption),
                        ],
                      ),
                      const SizedBox(height: 8),
                      text,
                    ],
                  ),
          ),
        ),
      ),
    );
  }
}
