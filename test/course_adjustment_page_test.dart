import 'package:check_d/features/calendar/domain/calendar_models.dart';
import 'package:check_d/features/courses/application/course_adjustment_service.dart';
import 'package:check_d/features/courses/application/course_providers.dart';
import 'package:check_d/features/courses/domain/course_models.dart';
import 'package:check_d/features/courses/presentation/course_adjustment_page.dart';
import 'package:check_d/features/courses/presentation/course_list_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

class _PreviewService extends Fake implements CourseAdjustmentService {
  _PreviewService(this.items);
  final List<CalendarOccurrence> items;
  final saved = <CalendarOccurrence>[];
  @override
  Future<List<CalendarOccurrence>> lessons(
    String courseId,
    DateTime from,
    DateTime through,
  ) async => items;
  @override
  Future<void> apply(
    String courseId,
    List<CalendarOccurrence> selected,
    CourseAdjustment change,
  ) async {
    expect(change.cancel, isTrue);
    saved.addAll(selected);
  }
}

void main() {
  for (final width in [390.0, 1280.0]) {
    testWidgets(
      'course management previews checked dates before applying at $width',
      (tester) async {
        tester.view.physicalSize = Size(width, 844);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final today = DateTime.now();
        final rule = CourseScheduleRule(
          id: 'r',
          courseId: 'c',
          weekday: 1,
          weekRuleType: CourseWeekRuleType.everyWeek,
          startsAtMinute: 540,
          endsAtMinute: 600,
          createdAt: today,
          updatedAt: today,
        );
        final course = CourseDetails(
          id: 'c',
          name: '微积分',
          colorValue: 0xff123456,
          status: CourseStatus.active,
          createdAt: today,
          updatedAt: today,
          rules: [rule],
        );
        final service = _PreviewService([
          for (final offset in [7, 14])
            CalendarOccurrence(
              id: 'lesson-$offset',
              type: CalendarOccurrenceType.course,
              title: course.name,
              date: DateTime(today.year, today.month, today.day + offset),
              colorValue: course.colorValue,
              startMinute: 540,
              endMinute: 600,
              course: course,
              courseRule: rule,
            ),
        ]);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              coursesProvider.overrideWith((_) => Stream.value([course])),
              courseAdjustmentProvider.overrideWithValue(service),
            ],
            child: const MaterialApp(home: CourseListPage()),
          ),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.text('临时 / 批量调课'));
        await tester.pumpAndSettle();
        // The first row is the range-wide selector; choose just the last lesson.
        await tester.tap(find.byType(CheckboxListTile).last);
        await tester.pumpAndSettle();
        await tester.tap(find.text('所选课次停课'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('预览修改（1节）'));
        await tester.pumpAndSettle();
        expect(find.text('确认调整 1 节课？'), findsOneWidget);
        expect(service.saved, isEmpty);
        await tester.tap(find.text('确认保存'));
        await tester.pumpAndSettle();
        expect(service.saved.single.id, service.items.last.id);
        expect(tester.takeException(), isNull);
      },
    );
  }
}
