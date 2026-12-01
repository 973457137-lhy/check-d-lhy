import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../shared/utils/app_time.dart';
import '../../../shared/widgets/check_d_design.dart';
import '../application/agent_providers.dart';
import '../application/school_course_extraction.dart';
import '../domain/agent_models.dart';

class SchoolCourseExtractionPage extends ConsumerStatefulWidget {
  const SchoolCourseExtractionPage({super.key, required this.source});

  final AgentAttachment source;

  @override
  ConsumerState<SchoolCourseExtractionPage> createState() => _ExtractionState();
}

class _ExtractionState extends ConsumerState<SchoolCourseExtractionPage> {
  final _clarification = TextEditingController();
  late final String _owner;
  late final SchoolCourseExtraction _service;
  AgentProposal? _proposal;
  AgentApplyResult? _result;
  String? _error;
  bool _reading = false;
  bool _saving = false;
  bool _editing = false;

  bool get _current =>
      mounted &&
      ModalRoute.of(context)?.isCurrent == true &&
      ref.read(agentOwnerGuardProvider)(_owner);

  @override
  void initState() {
    super.initState();
    _owner = ref.read(agentOwnerProvider);
    _service = SchoolCourseExtraction(
      repository: ref.read(agentRepositoryProvider),
      gateway: ref.read(agentGatewayProvider),
      isCurrent: () => _current,
    );
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_current) _recognize();
    });
  }

  @override
  void dispose() {
    _clarification.dispose();
    super.dispose();
  }

  Future<void> _recognize() async {
    if (_reading || _saving || !_current) return;
    FocusScope.of(context).unfocus();
    setState(() {
      _reading = true;
      _error = null;
      _proposal = null;
    });
    try {
      final proposal = await _service.recognize(
        widget.source,
        clarification: _clarification.text.trim(),
      );
      if (!_current) return;
      setState(() {
        _proposal = proposal;
        _editing = proposal.questions.isNotEmpty;
      });
    } on Object catch (error) {
      if (_current) setState(() => _error = _message(error));
    } finally {
      if (_current) setState(() => _reading = false);
    }
  }

  Future<void> _confirm() async {
    final proposal = _proposal;
    if (!_current ||
        _reading ||
        _saving ||
        _editing ||
        proposal == null ||
        !proposal.hasChanges ||
        proposal.questions.isNotEmpty ||
        _result != null) {
      return;
    }
    setState(() => _saving = true);
    try {
      final result = await _service.confirm(proposal);
      if (_current) setState(() => _result = result);
    } on Object catch (error) {
      if (_current) {
        setState(() {
          _error = _message(error);
          _proposal = null;
        });
      }
    } finally {
      if (_current) setState(() => _saving = false);
    }
  }

  String _message(Object error) => switch (error) {
    AgentException() => error.message,
    FormatException() => error.message,
    _ => '课程提取未完成，课表已保留，可以重试。',
  };

  @override
  Widget build(BuildContext context) {
    final proposal = _proposal;
    final result = _result;
    final theme = Theme.of(context);
    return PopScope(
      canPop: !_saving,
      child: Scaffold(
        appBar: AppBar(title: const Text('课程识别结果')),
        body: SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 680),
                child: CheckDSurface(
                  level: CheckDSurfaceLevel.raised,
                  padding: const EdgeInsets.all(20),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (result != null) ...[
                        Text(
                          result.changedCount > 0
                              ? '已导入 ${result.changedCount} 门课程'
                              : result.summary,
                          style: theme.textTheme.titleLarge,
                        ),
                        const SizedBox(height: 8),
                        const Text('打开「日历 → 课表」可以查看上课安排。'),
                        const SizedBox(height: 16),
                        FilledButton(
                          onPressed: () => Navigator.pop(context, true),
                          child: const Text('完成'),
                        ),
                      ] else if (_error != null) ...[
                        Semantics(
                          liveRegion: true,
                          child: Text(
                            _error!,
                            style: TextStyle(color: theme.colorScheme.error),
                          ),
                        ),
                        const SizedBox(height: 12),
                        FilledButton.icon(
                          onPressed: _recognize,
                          icon: const Icon(Icons.refresh),
                          label: const Text('重新提取'),
                        ),
                      ] else if (proposal == null) ...[
                        const LinearProgressIndicator(),
                        const SizedBox(height: 16),
                        Semantics(
                          liveRegion: true,
                          child: const Text('小羊正在识别课名、周次和上课时间…'),
                        ),
                      ] else ...[
                        Text(
                          proposal.questions.isNotEmpty
                              ? '课表还需要补充信息'
                              : proposal.hasChanges
                              ? '待导入 · ${proposal.operations.length} 门课程'
                              : '课表识别结果',
                          style: theme.textTheme.titleLarge,
                        ),
                        if (proposal.reply.isNotEmpty) ...[
                          const SizedBox(height: 10),
                          SelectableText(proposal.reply),
                        ],
                        for (final operation in proposal.operations)
                          _CourseSummary(operation),
                        for (final warning in proposal.warnings)
                          Padding(
                            padding: const EdgeInsets.only(top: 12),
                            child: Text(warning),
                          ),
                        for (final question in proposal.questions)
                          Padding(
                            padding: const EdgeInsets.only(top: 12),
                            child: Text(
                              question,
                              style: theme.textTheme.titleSmall,
                            ),
                          ),
                        const SizedBox(height: 16),
                        if (_editing) ...[
                          TextField(
                            key: const ValueKey('school-ai-clarification'),
                            controller: _clarification,
                            minLines: 2,
                            maxLines: 5,
                            maxLength: 4000,
                            decoration: const InputDecoration(
                              labelText: '补充或纠正课表信息',
                              hintText: '例如：第一周周一的日期、第 1–2 节的起止时间',
                            ),
                            onChanged: (_) => setState(() {}),
                          ),
                          FilledButton(
                            onPressed: _clarification.text.trim().isEmpty
                                ? null
                                : _recognize,
                            child: const Text('补充后重新提取'),
                          ),
                        ] else ...[
                          if (proposal.hasChanges)
                            FilledButton.icon(
                              onPressed: _saving ? null : _confirm,
                              icon: const Icon(Icons.event_available_outlined),
                              label: Text(_saving ? '正在写入日历…' : '确认导入日历'),
                            ),
                          TextButton(
                            onPressed: _saving
                                ? null
                                : () => setState(() => _editing = true),
                            child: const Text('补充或纠正课表信息'),
                          ),
                        ],
                      ],
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _CourseSummary extends StatelessWidget {
  const _CourseSummary(this.operation);
  final AgentOperation operation;

  @override
  Widget build(BuildContext context) {
    final data = operation.data;
    final rules = data['rules'];
    final details = [
      data['teacher'],
      data['classroom'],
      data['semester'],
    ].whereType<String>().where((s) => s.isNotEmpty);
    final dates = [
      data['semesterStartsOn'],
      data['semesterEndsOn'],
    ].whereType<String>().map((d) => d.split('T').first);
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Divider(),
          Text(
            data['name'].toString(),
            style: Theme.of(context).textTheme.titleMedium,
          ),
          if (details.isNotEmpty) Text(details.join(' · ')),
          if (dates.isNotEmpty) Text(dates.join(' 至 ')),
          if (rules is List)
            for (final rule in rules.whereType<Map>()) Text(_schedule(rule)),
        ],
      ),
    );
  }

  String _schedule(Map rule) {
    final day = rule['weekday'];
    final start = rule['startsAtMinute'], end = rule['endsAtMinute'];
    final from = rule['startWeek'], through = rule['endWeek'];
    final weeks = rule['weekNumbers'];
    final frequency = switch (rule['weekRuleType']) {
      'oddWeeks' => '单周',
      'evenWeeks' => '双周',
      'everyNWeeks' => '每 ${rule['intervalWeeks']} 周',
      'custom' when weeks is List => '第 ${weeks.join('、')} 周',
      _ => '每周',
    };
    return [
      if (day is int && day >= 1 && day <= 7) '周${'一二三四五六日'[day - 1]}',
      if (start is int && end is int)
        '${formatAppTime(start)}–${end == 1440 ? '24:00' : formatAppTime(end)}',
      frequency,
      if (from is int && through is int)
        '第 $from–$through 周'
      else if (from is int)
        '第 $from 周起'
      else if (through is int)
        '至第 $through 周',
      if (rule['classroomOverride'] case final String room when room.isNotEmpty)
        room,
    ].join(' · ');
  }
}
