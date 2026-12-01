import 'package:flutter/material.dart';

import '../../../core/theme/app_theme.dart';
import 'agent_conversation_widgets.dart';

class AgentWorkspaceTitle extends StatelessWidget {
  const AgentWorkspaceTitle({required this.local, super.key});

  final bool local;

  @override
  Widget build(BuildContext context) {
    final detailColor = Color.lerp(AppColors.muted, AppColors.ink, .35)!;
    return Row(
      children: [
        const AgentSheepAvatar(size: 40),
        const SizedBox(width: 10),
        Flexible(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'CheckD 智能体',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 18,
                  height: 1.25,
                  fontWeight: FontWeight.w700,
                  color: AppColors.ink,
                ),
              ),
              Text(
                local ? '本机联调' : '共享云端',
                style: TextStyle(fontSize: 12, height: 1.3, color: detailColor),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class AgentWorkspaceTabs extends StatefulWidget {
  const AgentWorkspaceTabs({
    required this.index,
    required this.onSelected,
    super.key,
  });

  final int index;
  final ValueChanged<int> onSelected;

  @override
  State<AgentWorkspaceTabs> createState() => _AgentWorkspaceTabsState();
}

class _AgentWorkspaceTabsState extends State<AgentWorkspaceTabs>
    with SingleTickerProviderStateMixin {
  late final _tabs = TabController(
    length: 3,
    initialIndex: widget.index,
    vsync: this,
  );

  @override
  void didUpdateWidget(AgentWorkspaceTabs oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_tabs.index != widget.index) _tabs.animateTo(widget.index);
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final labelHeight = MediaQuery.textScalerOf(context).scale(14) * 1.35;
    return TabBar(
      controller: _tabs,
      isScrollable: true,
      tabAlignment: TabAlignment.start,
      dividerColor: AppColors.border,
      indicatorColor: AppColors.primaryStrong,
      indicatorWeight: 3,
      labelColor: AppColors.ink,
      unselectedLabelColor: Color.lerp(AppColors.muted, AppColors.ink, .35),
      labelStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
      unselectedLabelStyle: const TextStyle(
        fontSize: 14,
        fontWeight: FontWeight.w500,
      ),
      labelPadding: const EdgeInsets.symmetric(horizontal: 15),
      onTap: widget.onSelected,
      tabs: [
        for (final label in const ['对话', '目标与资料', '变更记录'])
          Tab(
            height: (labelHeight + 20).clamp(44.0, double.infinity).toDouble(),
            child: Text(label, maxLines: 1, softWrap: false),
          ),
      ],
    );
  }
}

class AgentTimeBudget extends StatelessWidget {
  const AgentTimeBudget({
    required this.share,
    required this.sleepStart,
    required this.sleepEnd,
    required this.livingMinutes,
    required this.confirmedFrom,
    required this.confirmedThrough,
    required this.onEdit,
    super.key,
  });

  final double share;
  final String sleepStart;
  final String sleepEnd;
  final int livingMinutes;
  final String? confirmedFrom;
  final String? confirmedThrough;
  final VoidCallback onEdit;

  @override
  Widget build(BuildContext context) {
    final detailColor = Color.lerp(AppColors.muted, AppColors.ink, .4)!;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: Color.lerp(AppColors.surface, AppColors.blush, .35),
        borderRadius: BorderRadius.circular(20),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 6, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    '我的时间预算',
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                ),
                TextButton(onPressed: onEdit, child: const Text('编辑')),
              ],
            ),
            Wrap(
              spacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  '${(share * 100).round()}%',
                  style: TextStyle(
                    fontSize: 28,
                    fontWeight: FontWeight.w700,
                    color: AppColors.ink,
                  ),
                ),
                Text(
                  '闲暇时间分配给目标',
                  style: TextStyle(fontSize: 13, color: detailColor),
                ),
              ],
            ),
            const SizedBox(height: 6),
            ExcludeSemantics(
              child: LinearProgressIndicator(
                value: share.clamp(0, 1).toDouble(),
                minHeight: 4,
                borderRadius: BorderRadius.circular(2),
                color: AppColors.primaryStrong,
                backgroundColor: AppColors.primary.withValues(alpha: .18),
              ),
            ),
            const SizedBox(height: 10),
            Text(
              '先扣除课程、睡眠、生活预留和临时占用，再分配给各个目标。',
              style: TextStyle(fontSize: 13, height: 1.5, color: detailColor),
            ),
            const SizedBox(height: 14),
            for (final (icon, text) in [
              (Icons.bedtime_outlined, '睡眠　$sleepStart – $sleepEnd'),
              (Icons.schedule_rounded, '生活预留　每天 $livingMinutes 分钟'),
              (
                Icons.calendar_today_outlined,
                confirmedThrough == null
                    ? '排程前需确认课表日期'
                    : '课表已确认　${confirmedFrom == null ? '' : '$confirmedFrom 至 '}$confirmedThrough',
              ),
            ])
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 3),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Icon(icon, size: 16, color: detailColor),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        text,
                        style: TextStyle(
                          fontSize: 13,
                          height: 1.45,
                          color: AppColors.ink,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}
