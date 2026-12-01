import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../app/app_providers.dart';
import '../../../shared/utils/app_time.dart';
import '../../calendar/domain/calendar_models.dart';
import '../../calendar/domain/calendar_occurrence_builder.dart';
import '../../schedule/application/day_schedule_providers.dart';
import '../../tasks/application/task_providers.dart';
import '../../tasks/domain/task_models.dart';
import '../application/course_adjustment_service.dart';
import '../application/course_providers.dart';
import '../domain/course_models.dart';

final courseAdjustmentProvider = Provider<CourseAdjustmentService>(
  (ref) => CourseAdjustmentService(
    ref.watch(appDatabaseProvider),
    ref.watch(courseRepositoryProvider),
    ref.watch(semesterRepositoryProvider),
    ref.watch(dayScheduleRepositoryProvider),
  ),
);

class CourseAdjustmentPage extends ConsumerStatefulWidget {
  const CourseAdjustmentPage({required this.course, super.key});
  final CourseDetails course;
  @override
  ConsumerState<CourseAdjustmentPage> createState() =>
      _CourseAdjustmentPageState();
}

class _CourseAdjustmentPageState extends ConsumerState<CourseAdjustmentPage> {
  final _selected = <String>{};
  final _room = TextEditingController();
  final _today = calendarDateOnly(DateTime.now());
  late DateTimeRange _range;
  late Future<List<CalendarOccurrence>> _lessons;
  bool _cancel = false, _busy = false;
  int _shift = 0;
  int? _start, _end;

  @override
  void initState() {
    super.initState();
    final from = widget.course.semesterStartsOn;
    final start = from != null && from.isAfter(_today)
        ? calendarDateOnly(from)
        : _today;
    final through = widget.course.semesterEndsOn;
    _range = DateTimeRange(
      start: start,
      end: through != null && !through.isBefore(start)
          ? calendarDateOnly(through)
          : DateTime(start.year, start.month + 1, start.day),
    );
    _reload();
  }

  void _reload() {
    _selected.clear();
    _lessons = ref
        .read(courseAdjustmentProvider)
        .lessons(widget.course.id, _range.start, _range.end);
  }

  @override
  void dispose() {
    _room.dispose();
    super.dispose();
  }

  Future<void> _pickDates() async {
    final picked = await showDateRangePicker(
      context: context,
      firstDate: _today,
      lastDate: DateUtils.dateOnly(
        _range.end.isAfter(DateTime(_today.year + 5))
            ? _range.end
            : DateTime(_today.year + 5),
      ),
      initialDateRange: _range,
      helpText: '选择需要查看的上课日期',
    );
    if (picked != null && mounted) {
      setState(() {
        _range = picked;
        _reload();
      });
    }
  }

  String _time(int value) =>
      '${(value ~/ 60).toString().padLeft(2, '0')}:${(value % 60).toString().padLeft(2, '0')}';

  Future<void> _pickTime(bool start, CalendarOccurrence first) async {
    final minute = start
        ? _start ?? first.startMinute!
        : _end ?? first.endMinute!;
    final picked = await showAppTimePicker(
      context: context,
      initialTime: TimeOfDay(hour: minute ~/ 60 % 24, minute: minute % 60),
    );
    if (picked == null || !mounted) return;
    setState(() {
      _start ??= first.startMinute;
      _end ??= first.endMinute;
      final value = picked.hour * 60 + picked.minute;
      if (start) {
        _start = value;
      } else {
        _end = value;
      }
    });
  }

  CourseAdjustment get _change => CourseAdjustment(
    cancel: _cancel,
    shiftDays: _cancel ? 0 : _shift,
    start: _start,
    end: _end,
    classroom: _room.text.trim().isEmpty ? null : _room.text.trim(),
  );

  Future<void> _confirm(List<CalendarOccurrence> selected) async {
    final change = _change;
    if (!change.cancel &&
        change.start != null &&
        change.end! <= change.start!) {
      _notice('下课时间须晚于上课时间');
      return;
    }
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('确认调整 ${selected.length} 节课？'),
        content: SizedBox(
          width: 420,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final c in selected)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(
                      '${localDateKey(c.date)}　${_time(c.startMinute!)}–${_time(c.endMinute!)} ${c.classroom ?? ''}',
                    ),
                    subtitle: Text(
                      change.cancel
                          ? '停课'
                          : '→ ${localDateKey(change.destination(c.date))}　${_time(change.start ?? c.startMinute!)}–${_time(change.end ?? c.endMinute!)} ${change.classroom ?? c.classroom ?? ''}',
                    ),
                  ),
              ],
            ),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('返回修改'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('确认保存'),
          ),
        ],
      ),
    );
    if (accepted != true || !mounted) return;
    setState(() => _busy = true);
    try {
      await ref
          .read(courseAdjustmentProvider)
          .apply(widget.course.id, selected, change);
      if (!mounted) return;
      _notice('已更新 ${selected.length} 节课');
      Navigator.pop(context);
    } catch (error) {
      if (mounted) {
        _notice(error is FormatException ? error.message : '调课未保存，请重新核对课表后重试。');
        setState(_reload);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _notice(String message) => ScaffoldMessenger.of(
    context,
  ).showSnackBar(SnackBar(content: Text(message)));

  Future<void> _pickDestination(CalendarOccurrence lesson) async {
    final source = lesson.date;
    final last = DateTime(_range.end.year + 5);
    final proposed = _change.destination(source);
    final chosen = await showDatePicker(
      context: context,
      firstDate: _today,
      lastDate: last,
      initialDate: proposed.isBefore(_today) || proposed.isAfter(last)
          ? source
          : proposed,
      helpText: '为首个课次选择新日期，其余课次等天数移动',
    );
    if (chosen == null || !mounted) return;
    final offset = DateTime.utc(
      chosen.year,
      chosen.month,
      chosen.day,
    ).difference(DateTime.utc(source.year, source.month, source.day)).inDays;
    setState(() => _shift = offset);
  }

  Widget _editOptions(CalendarOccurrence first) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      SwitchListTile(
        title: const Text('所选课次停课'),
        value: _cancel,
        onChanged: (value) => setState(() => _cancel = value),
      ),
      if (!_cancel) ...[
        OutlinedButton.icon(
          onPressed: () => _pickDestination(first),
          icon: const Icon(Icons.edit_calendar_outlined),
          label: Text(
            _shift == 0
                ? '调整上课日期'
                : '全部${_shift < 0 ? '提前' : '顺延'} ${_shift.abs()} 天',
          ),
        ),
        Wrap(
          spacing: 8,
          children: [
            OutlinedButton(
              onPressed: () => _pickTime(true, first),
              child: Text(_start == null ? '上课时间' : '上课 ${_time(_start!)}'),
            ),
            OutlinedButton(
              onPressed: () => _pickTime(false, first),
              child: Text(_end == null ? '下课时间' : '下课 ${_time(_end!)}'),
            ),
            if (_start != null)
              TextButton(
                onPressed: () => setState(() {
                  _start = null;
                  _end = null;
                }),
                child: const Text('沿用原时间'),
              ),
          ],
        ),
        TextField(
          controller: _room,
          onChanged: (_) => setState(() {}),
          decoration: const InputDecoration(labelText: '临时教室（选填）'),
        ),
      ],
      const Divider(),
    ],
  );

  Widget _body(
    BuildContext context,
    AsyncSnapshot<List<CalendarOccurrence>> snapshot,
  ) {
    final now = DateTime.now();
    final ready = snapshot.connectionState == ConnectionState.done;
    final items = (snapshot.data ?? const <CalendarOccurrence>[])
        .where((c) => !courseLessonStart(c.date, c.startMinute!).isBefore(now))
        .toList();
    final selected = items.where((c) => _selected.contains(c.id)).toList();
    final canPreview =
        ready &&
        selected.isNotEmpty &&
        !_busy &&
        (_cancel ||
            _shift != 0 ||
            _start != null ||
            _room.text.trim().isNotEmpty);
    return Column(
      children: [
        Expanded(
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              OutlinedButton.icon(
                onPressed: _pickDates,
                icon: const Icon(Icons.date_range_outlined),
                label: Text(
                  '${localDateKey(_range.start)} 至 ${localDateKey(_range.end)}',
                ),
              ),
              if (!ready)
                const LinearProgressIndicator()
              else if (snapshot.hasError)
                TextButton(
                  onPressed: () => setState(_reload),
                  child: const Text('课表读取失败，点此重试'),
                )
              else if (items.isEmpty)
                const Padding(
                  padding: EdgeInsets.all(12),
                  child: Text('这段日期内没有可调整的课次。'),
                )
              else ...[
                CheckboxListTile(
                  tristate: true,
                  title: const Text('选择此范围的全部课次'),
                  value: selected.isEmpty
                      ? false
                      : selected.length == items.length
                      ? true
                      : null,
                  onChanged: (_) => setState(() {
                    _selected.clear();
                    if (selected.length != items.length) {
                      _selected.addAll(items.map((c) => c.id));
                    }
                  }),
                ),
                if (selected.isNotEmpty) _editOptions(selected.first),
                for (final c in items)
                  CheckboxListTile(
                    value: _selected.contains(c.id),
                    title: Text(
                      '${localDateKey(c.date)}　周${'一二三四五六日'[c.date.weekday - 1]}',
                    ),
                    subtitle: Text(
                      '${_time(c.startMinute!)}–${_time(c.endMinute!)}　${c.classroom ?? ''}',
                    ),
                    onChanged: (value) => setState(() {
                      if (value == true) {
                        _selected.add(c.id);
                      } else {
                        _selected.remove(c.id);
                      }
                    }),
                  ),
              ],
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 8),
          child: FilledButton(
            onPressed: canPreview ? () => _confirm(selected) : null,
            child: Text(_busy ? '正在保存…' : '预览修改（${selected.length}节）'),
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(currentDataOwnerProvider, (previous, next) {
      if (previous == null || previous == next) return;
      final route = ModalRoute.of(context);
      if (route == null) return;
      final navigator = Navigator.of(context);
      navigator.popUntil((current) => current == route || current.isFirst);
      if (route.isCurrent && navigator.canPop()) navigator.pop();
    });
    return Scaffold(
      appBar: AppBar(title: Text('${widget.course.name} · 临时调课')),
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 720),
            child: AbsorbPointer(
              absorbing: _busy,
              child: FutureBuilder<List<CalendarOccurrence>>(
                future: _lessons,
                builder: _body,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
