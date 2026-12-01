import 'package:check_d/core/database/app_database.dart';
import 'package:check_d/core/sync/sync_apply_scope.dart';
import 'package:check_d/core/sync/sync_download_service.dart';
import 'package:check_d/core/sync/sync_queue_service.dart';
import 'package:check_d/core/sync/sync_upload_service.dart';
import 'package:check_d/features/courses/application/course_adjustment_service.dart';
import 'package:check_d/features/courses/data/course_repository.dart';
import 'package:check_d/features/courses/data/semester_repository.dart';
import 'package:check_d/features/courses/domain/course_models.dart';
import 'package:check_d/features/schedule/data/day_schedule_repository.dart';
import 'package:check_d/features/schedule/domain/day_schedule_models.dart';
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';

class _MemoryRemote extends Fake implements SyncRemoteStore, SyncRemoteReader {
  final rows = <String, Map<String, Map<String, Object?>>>{};
  @override
  Future<void> upsert(
    String table,
    Map<String, Object?> values, {
    required String onConflict,
  }) async {
    (rows[table] ??= {})[values[onConflict] as String] = Map.of(values);
  }

  @override
  Future<List<Map<String, Object?>>> readTable(
    String table, {
    required String userId,
  }) async =>
      rows[table]?.values.where((row) => row['user_id'] == userId).toList() ??
      [];
}

void main() {
  late AppDatabase db;
  late CourseRepository courses;
  late DayScheduleRepository schedule;
  late CourseAdjustmentService service;
  late String courseId, ruleId;
  final now = DateTime.now();
  final first = DateTime(now.year, now.month, now.day + 8 - now.weekday);
  final last = DateTime(first.year, first.month, first.day + 20);
  setUp(() async {
    db = AppDatabase.forTesting(NativeDatabase.memory());
    final queue = SyncQueueService(db);
    courses = CourseRepository(database: db, syncQueue: queue, userId: 'test');
    schedule = DayScheduleRepository(
      database: db,
      syncQueue: queue,
      userId: 'test',
    );
    service = CourseAdjustmentService(
      db,
      courses,
      SemesterRepository(database: db, syncQueue: queue, userId: 'test'),
      schedule,
    );
    courseId = await courses.saveCourse(
      CourseDraft(
        name: '微积分',
        colorValue: 123,
        classroom: 'A201',
        semesterStartsOn: first,
        semesterEndsOn: last,
      ),
    );
    ruleId = await courses.saveScheduleRule(
      CourseScheduleRuleDraft(
        courseId: courseId,
        weekday: first.weekday,
        weekRuleType: CourseWeekRuleType.everyWeek,
        startsAtMinute: 540,
        endsAtMinute: 585,
      ),
    );
  });
  tearDown(() => db.close());

  test(
    'uploaded changes restore on another device with the same course and week rules',
    () async {
      final lessons = await service.lessons(courseId, first, last);
      await service.apply(courseId, [
        lessons.first,
        lessons.last,
      ], const CourseAdjustment(shiftDays: 1));
      final remote = _MemoryRemote();
      final upload = await SyncUploadExecutor(
        database: db,
        queue: SyncQueueService(db),
        remote: remote,
        currentUserId: () => 'test',
      ).flush();
      expect(upload.failed, 0);
      expect(remote.rows['daily_item_overrides'], hasLength(4));
      final other = AppDatabase.forTesting(NativeDatabase.memory());
      addTearDown(other.close);
      final download = await SyncDownloadExecutor(
        database: other,
        remote: remote,
        applyScope: SyncApplyScope(),
        currentUserId: () => 'test',
      ).reconcile();
      expect(download.succeeded, isTrue, reason: download.failure?.table);
      final sync = SyncQueueService(other);
      final copied = CourseAdjustmentService(
        other,
        CourseRepository(database: other, syncQueue: sync, userId: 'test'),
        SemesterRepository(database: other, syncQueue: sync, userId: 'test'),
        DayScheduleRepository(database: other, syncQueue: sync, userId: 'test'),
      );
      final restored = await copied.lessons(courseId, first, last);
      expect(restored.map((c) => c.date.weekday), [2, 1, 2]);
      expect(restored.every((c) => c.courseRule?.id == ruleId), isTrue);
    },
  );

  test(
    'selected lessons move across dates as synced exceptions while other weeks remain unchanged',
    () async {
      final sessions = await service.lessons(courseId, first, last);
      expect(sessions, hasLength(3));
      final selected = [sessions.first, sessions.last];
      await schedule.replaceReminderConfiguration(
        ownerType: DayItemType.course,
        ownerId: ruleId,
        localDate: first,
        advanceEnabled: true,
        advanceMinutes: 15,
        atTimeEnabled: true,
      );
      await service.apply(
        courseId,
        selected,
        const CourseAdjustment(
          shiftDays: 1,
          classroom: 'B302',
          start: 600,
          end: 645,
        ),
      );
      final effective = await service.lessons(courseId, first, last);
      final reminders = await schedule.loadReminderRules();
      expect(reminders, hasLength(2));
      expect(
        reminders.every((rule) => rule.localDate == effective.first.date),
        isTrue,
      );
      expect(effective, hasLength(3));
      expect(effective.map((e) => e.date.weekday), [2, 1, 2]);
      expect(effective.map((e) => e.classroom), ['B302', 'A201', 'B302']);
      expect(effective.map((e) => e.startMinute), [600, 540, 600]);
      expect(effective.every((e) => e.courseRule?.id == ruleId), isTrue);
      expect(
        (await courses.loadCourses()).single.rules.single.startsAtMinute,
        540,
      );
      final rows = await db.select(db.dailyItemOverrideRecords).get();
      expect(rows, hasLength(4));
      final operations = await db.select(db.syncOperations).get();
      expect(
        operations
            .where((op) => op.entityType == 'daily_item_overrides')
            .map((op) => op.entityId)
            .toSet(),
        rows.map((r) => r.id).toSet(),
      );

      await service.apply(courseId, [
        effective.first,
      ], const CourseAdjustment(classroom: '图书馆'));
      expect(
        (await service.lessons(courseId, first, last)).first.classroom,
        '图书馆',
      );
      await service.apply(courseId, [
        effective.last,
      ], const CourseAdjustment(cancel: true));
      expect(await service.lessons(courseId, first, last), hasLength(2));
    },
  );

  test(
    'shifting successive weeks and moving them back yields each lesson once',
    () async {
      final original = await service.lessons(courseId, first, last);
      final later = DateTime(last.year, last.month, last.day + 7);
      await service.apply(
        courseId,
        original,
        const CourseAdjustment(shiftDays: 7),
      );
      final shifted = await service.lessons(courseId, first, later);
      expect(
        shifted.map((l) => l.date),
        original.map(
          (l) => DateTime(l.date.year, l.date.month, l.date.day + 7),
        ),
      );
      await service.apply(
        courseId,
        shifted,
        const CourseAdjustment(shiftDays: -7),
      );
      final back = await service.lessons(courseId, first, later);
      expect(back.map((l) => l.date), original.map((l) => l.date));
    },
  );

  test(
    'second stale lesson rolls back first write and queued upload',
    () async {
      final sessions = await service.lessons(courseId, first, last);
      await schedule.saveDailyOverride(
        DailyItemOverrideDraft(
          itemType: DayItemType.course,
          itemId: ruleId,
          localDate: sessions.last.date,
          action: DayOverrideAction.courseChange,
          temporaryClassroom: '新教室',
        ),
      );
      final before = await db.select(db.syncOperations).get();
      await expectLater(
        service.apply(courseId, sessions, const CourseAdjustment(cancel: true)),
        throwsFormatException,
      );
      expect(
        await db.select(db.syncOperations).get(),
        hasLength(before.length),
      );
      expect(await db.select(db.dailyItemOverrideRecords).get(), hasLength(1));
      expect(await service.lessons(courseId, first, last), hasLength(3));
    },
  );

  test(
    'legacy course-level makeup coexists with the recurring class on the same day',
    () async {
      await schedule.saveDailyOverride(
        DailyItemOverrideDraft(
          itemType: DayItemType.course,
          itemId: courseId,
          localDate: first,
          action: DayOverrideAction.extraCourse,
          plannedStartMinute: 720,
          plannedEndMinute: 800,
          temporaryClassroom: '补课教室',
        ),
      );
      final normal = await service.lessons(courseId, first, first);
      expect(normal.single.startMinute, 540);
      await service.apply(
        courseId,
        normal,
        const CourseAdjustment(classroom: '新教室'),
      );
      expect(
        (await service.lessons(courseId, first, first)).single.startMinute,
        540,
      );
    },
  );
}
