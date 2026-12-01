import 'dart:ui' as ui;

import 'package:check_d/app/app_providers.dart';
import 'package:check_d/core/config/app_config.dart';
import 'package:check_d/core/database/app_database.dart';
import 'package:check_d/core/theme/app_skin.dart';
import 'package:check_d/core/theme/app_theme.dart';
import 'package:check_d/features/agent/presentation/agent_school_page.dart';
import 'package:check_d/features/calendar/presentation/calendar_page.dart';
import 'package:check_d/features/courses/presentation/course_list_page.dart';
import 'package:check_d/features/profile/presentation/my_page.dart';
import 'package:check_d/features/shell/presentation/app_shell.dart';
import 'package:check_d/features/statistics/presentation/statistics_page.dart';
import 'package:check_d/features/today/presentation/today_page.dart';
import 'package:drift/native.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/date_symbol_data_local.dart';

const _boundary = ValueKey('navigation-render');

void main() {
  setUpAll(() => initializeDateFormatting('zh_CN'));

  for (final width in [390.0, 1280.0]) {
    testWidgets(
      'create menu opens course management and school import at $width',
      (tester) async {
        await _showShell(tester, width: width);
        final create = width >= 1024 ? find.text('新建') : _tab('添加');
        await tester.tap(create);
        await _finishAnimation(tester);
        expect(find.text('创建什么？'), findsOneWidget);
        await tester.tap(find.text('课程管理'));
        await _finishAnimation(tester);
        expect(find.byType(CourseListPage), findsOneWidget);
        await tester.pageBack();
        await _finishAnimation(tester);
        expect(find.byType(TodayPage), findsOneWidget);
        await tester.tap(create);
        await _finishAnimation(tester);
        await tester.tap(find.text('一键导入'));
        await _finishAnimation(tester);
        await _finishAnimation(tester);
        expect(find.byType(AgentSchoolPage), findsOneWidget);
        expect(find.text('学校教务网站地址'), findsOneWidget);
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump(const Duration(milliseconds: 1));
      },
    );
  }

  testWidgets('mobile tabs keep hover and press inside the rounded selection', (
    tester,
  ) async {
    await _showShell(tester);
    final pointer = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await pointer.addPointer(location: Offset.zero);

    for (final (label, page) in [
      ('日历', CalendarPage),
      ('日历', CalendarPage), // Press again while the selection pill is visible.
      ('统计', StatisticsPage),
      ('我的', MyPage),
      ('今天', TodayPage),
    ]) {
      await pointer.moveTo(Offset.zero);
      await _finishAnimation(tester);
      final tab = _tab(label);
      final idle = await _pixels(tester, tab);
      final center = tester.getCenter(tab);

      await pointer.moveTo(center);
      await _finishAnimation(tester);
      final hover = await _pixels(tester, tab);
      _expectRoundedFeedback(idle, hover, .055, '$label hover');
      await pointer.down(center);
      await _finishAnimation(tester);
      final press = await _pixels(tester, tab);
      _expectRoundedFeedback(hover, press, .09, '$label press');
      await pointer.up();
      await _finishAnimation(tester);
      expect(tester.widget<Semantics>(tab).properties.selected, isTrue);
      expect(find.byType(page), findsOneWidget);
    }
    await pointer.removePointer();
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(milliseconds: 1));
  });

  testWidgets(
    'mobile navigation shows keyboard focus and activates with Enter',
    (tester) async {
      await _showShell(tester);
      final calendar = _tab('日历');
      final idle = await _pixels(tester, calendar);
      final focus = Focus.of(
        tester.element(
          find.descendant(of: calendar, matching: find.text('日历')),
        ),
      );
      final previous = FocusManager.instance.highlightStrategy;
      FocusManager.instance.highlightStrategy =
          FocusHighlightStrategy.alwaysTraditional;
      addTearDown(() => FocusManager.instance.highlightStrategy = previous);
      Focus.of(
        tester.element(
          find.descendant(of: _tab('今天'), matching: find.text('今天')),
        ),
      ).requestFocus();
      await tester.pump();
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await _finishAnimation(tester);
      expect(focus.hasPrimaryFocus, isTrue);
      _expectRoundedFeedback(
        idle,
        await _pixels(tester, calendar),
        .16,
        '日历 focus',
      );
      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await _finishAnimation(tester);
      expect(find.byType(CalendarPage), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 1));
    },
  );
}

Finder _tab(String label) => find.byWidgetPredicate(
  (widget) =>
      widget is Semantics &&
      widget.properties.button == true &&
      widget.properties.label == label,
);

Future<void> _showShell(WidgetTester tester, {double width = 390}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = Size(width, 844);
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final database = AppDatabase.forTesting(NativeDatabase.memory());
  addTearDown(database.close);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        appConfigProvider.overrideWithValue(
          const AppConfig(supabaseUrl: '', supabaseAnonKey: ''),
        ),
        appDatabaseProvider.overrideWithValue(database),
        supabaseClientProvider.overrideWithValue(null),
      ],
      child: MaterialApp(
        theme: AppTheme.build(AppSkin.lamb),
        home: const RepaintBoundary(key: _boundary, child: AppShell()),
      ),
    ),
  );
  await _finishAnimation(tester);
}

Future<void> _finishAnimation(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
}

// Compare pixels from the application's real glass bar with its own idle
// frame, so decorative shadows and the page underneath need no golden image.
typedef _TabPixels = ({List<int> corners, Color inside});

Future<_TabPixels> _pixels(WidgetTester tester, Finder tab) async {
  final boundary = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(_boundary),
  );
  final rect = tester.getRect(tab).deflate(3);
  return (await tester.runAsync(() async {
    final image = await boundary.toImage();
    try {
      final data = (await image.toByteData(
        format: ui.ImageByteFormat.rawRgba,
      ))!;
      int pixel(Offset p) =>
          data.getUint32(4 * (p.dy.floor() * image.width + p.dx.floor()));
      final rgba = pixel(rect.centerLeft + const Offset(15, 0));
      return (
        corners: [
          rect.topLeft,
          rect.topRight,
          rect.bottomLeft,
          rect.bottomRight,
        ].map(pixel).toList(),
        inside: Color.fromARGB(
          255,
          rgba >> 24,
          rgba >> 16 & 255,
          rgba >> 8 & 255,
        ),
      );
    } finally {
      image.dispose();
    }
  }))!;
}

void _expectRoundedFeedback(
  _TabPixels previous,
  _TabPixels active,
  double opacity,
  String state,
) {
  expect(
    active.corners,
    orderedEquals(previous.corners),
    reason: '$state painted into a slot corner.',
  );
  final expected = Color.alphaBlend(
    AppSkin.lamb.primaryStrong.withValues(alpha: opacity),
    previous.inside,
  );
  expect(
    active.inside,
    isNot(previous.inside),
    reason: '$state has no visible feedback.',
  );
  for (final (actual, target) in [
    (active.inside.r, expected.r),
    (active.inside.g, expected.g),
    (active.inside.b, expected.b),
  ]) {
    expect(
      actual,
      closeTo(target, 4 / 255),
      reason: '$state should use the skin accent.',
    );
  }
}
