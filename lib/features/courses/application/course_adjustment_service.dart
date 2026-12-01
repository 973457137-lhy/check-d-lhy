import '../../../core/database/app_database.dart';
import '../../calendar/domain/calendar_models.dart';
import '../../calendar/domain/calendar_occurrence_builder.dart';
import '../../schedule/data/day_schedule_repository.dart';
import '../../schedule/domain/day_schedule_models.dart';
import '../../tasks/domain/task_models.dart';
import '../data/course_repository.dart';
import '../data/semester_repository.dart';

class CourseAdjustment {
  const CourseAdjustment({
    this.cancel = false,
    this.shiftDays = 0,
    this.start,
    this.end,
    this.classroom,
  });

  final bool cancel;
  final int shiftDays;
  final int? start, end;
  final String? classroom;

  DateTime destination(DateTime date) =>
      DateTime(date.year, date.month, date.day + shiftDays);
}

DateTime courseLessonStart(DateTime date, int minute) =>
    DateTime(date.year, date.month, date.day, minute ~/ 60, minute % 60);

class CourseAdjustmentService {
  CourseAdjustmentService(
    this.database,
    this.courses,
    this.semesters,
    this.schedule,
  );

  final AppDatabase database;
  final CourseRepository courses;
  final SemesterRepository semesters;
  final DayScheduleRepository schedule;

  Future<List<CalendarOccurrence>> lessons(
    String courseId,
    DateTime from,
    DateTime through,
  ) async {
    final course = (await courses.loadCourses())
        .where((c) => c.id == courseId)
        .firstOrNull;
    if (course == null) throw StateError('课程已归档或已切换账号，请返回课程管理');
    final templates = await courses.watchScheduleTemplates().first;
    final terms = await semesters.watchSemesters().first;
    final exceptions = <String, List<DailyItemOverride>>{};
    for (final row in await schedule.loadCourseOverrides(from, through)) {
      (exceptions[localDateKey(row.localDate)] ??= []).add(row);
    }
    final result = <CalendarOccurrence>[];
    for (
      var day = calendarDateOnly(from);
      !day.isAfter(through);
      day = DateTime(day.year, day.month, day.day + 1)
    ) {
      result.addAll(
        buildCourseOccurrencesForDate(
          date: day,
          courses: [course],
          semesters: terms,
          templates: templates,
          overrides: exceptions[localDateKey(day)] ?? const [],
        ).where((lesson) => lesson.courseRule != null),
      );
    }
    return result;
  }

  Future<void> apply(
    String courseId,
    List<CalendarOccurrence> selected,
    CourseAdjustment change,
  ) => database.transaction(() async {
    if (selected.isEmpty ||
        selected.map((c) => c.id).toSet().length != selected.length) {
      throw const FormatException('请选择要调整的课次');
    }
    if (!change.cancel &&
        change.shiftDays == 0 &&
        change.start == null &&
        change.classroom == null) {
      throw const FormatException('请填写新的日期、时间或教室');
    }
    final dates = [
      for (final lesson in selected) ...[
        lesson.date,
        change.destination(lesson.date),
      ],
    ]..sort();
    if (dates.first.isBefore(calendarDateOnly(DateTime.now()))) {
      throw const FormatException('只能调整今天及以后的课次');
    }
    final fresh = await lessons(courseId, dates.first, dates.last);
    final byId = {for (final lesson in fresh) lesson.id: lesson};
    final datedReminders = change.shiftDays == 0
        ? const <ReminderRule>[]
        : (await schedule.loadReminderRules())
              .where(
                (r) => r.ownerType == DayItemType.course && r.localDate != null,
              )
              .toList();
    final overrides = {
      for (final row in await schedule.loadCourseOverrides(
        dates.first,
        dates.last,
      ))
        (row.itemId, localDateKey(row.localDate)): row,
    };
    final moving = !change.cancel && change.shiftDays != 0;
    final departing = {
      for (final c in selected) (c.courseRule?.id, localDateKey(c.date)),
    };
    // Vacate the destination first when shifting successive weeks as a group.
    final ordered = [...selected]
      ..sort(
        (a, b) => change.shiftDays > 0
            ? b.date.compareTo(a.date)
            : a.date.compareTo(b.date),
      );
    for (final expected in ordered) {
      final current = byId[expected.id];
      if (current == null ||
          current.startMinute != expected.startMinute ||
          current.endMinute != expected.endMinute ||
          current.classroom != expected.classroom ||
          current.title != expected.title) {
        throw const FormatException('课表已更新，请重新选择要调整的课次');
      }
      final ruleId = current.courseRule!.id;
      final now = DateTime.now();
      if (courseLessonStart(current.date, current.startMinute!).isBefore(now) ||
          (!change.cancel &&
              courseLessonStart(
                change.destination(current.date),
                change.start ?? current.startMinute!,
              ).isBefore(now))) {
        throw const FormatException('课次已开始，或新时间已经过去，请重新选择');
      }
      final day = localDateKey(current.date);
      final courseOverride = overrides[(courseId, day)];
      final previous =
          overrides[(ruleId, day)] ??
          (courseOverride?.action == DayOverrideAction.extraCourse
              ? null
              : courseOverride);
      if (moving) {
        final target = change.destination(current.date);
        final targetKey = (ruleId, localDateKey(target));
        final targetOverride = overrides[targetKey];
        if (!departing.contains(targetKey) &&
            ((targetOverride != null &&
                    targetOverride.action != DayOverrideAction.skip) ||
                datedReminders.any(
                  (r) =>
                      r.ownerId == ruleId &&
                      localDateKey(r.localDate!) == localDateKey(target),
                ) ||
                fresh.any(
                  (item) =>
                      item.courseRule!.id == ruleId && item.date == target,
                ))) {
          throw FormatException('${localDateKey(target)} 已有这节课或临时安排，请另选日期');
        }
      }
      final extra = current.id.startsWith('course-extra:');
      await schedule.saveDailyOverride(
        DailyItemOverrideDraft(
          itemType: DayItemType.course,
          itemId: ruleId,
          localDate: current.date,
          action: change.cancel || moving
              ? DayOverrideAction.skip
              : extra
              ? DayOverrideAction.extraCourse
              : DayOverrideAction.courseChange,
          // For a room-only change retain period segments and their breaks.
          plannedStartMinute: change.cancel || moving
              ? null
              : change.start ?? previous?.plannedStartMinute,
          plannedEndMinute: change.cancel || moving
              ? null
              : change.end ?? previous?.plannedEndMinute,
          temporaryClassroom: change.classroom ?? previous?.temporaryClassroom,
          reminderMinuteOfDay: previous?.reminderMinuteOfDay,
          notes: previous?.notes,
        ),
      );
      if (moving) {
        await schedule.saveDailyOverride(
          DailyItemOverrideDraft(
            itemType: DayItemType.course,
            itemId: ruleId,
            localDate: change.destination(current.date),
            action: DayOverrideAction.extraCourse,
            plannedStartMinute: change.start ?? current.startMinute,
            plannedEndMinute: change.end ?? current.endMinute,
            temporaryClassroom: change.classroom ?? current.classroom,
            notes: previous?.notes,
          ),
        );
        for (final reminder in datedReminders.where(
          (r) => r.ownerId == ruleId && localDateKey(r.localDate!) == day,
        )) {
          await schedule.saveReminderRule(
            ReminderRuleDraft(
              ownerType: DayItemType.course,
              ownerId: ruleId,
              reminderKind: reminder.reminderKind,
              enabled: reminder.enabled,
              scheduledMinuteOfDay: change.start ?? current.startMinute!,
              remindBeforeMinutes: reminder.remindBeforeMinutes,
              timezone: reminder.timezone,
              localDate: change.destination(current.date),
            ),
            ruleId: reminder.id,
          );
        }
      }
    }
  });
}
