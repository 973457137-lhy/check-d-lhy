import 'dart:ui' as ui;

import 'package:check_d/core/theme/app_skin.dart';
import 'package:check_d/core/theme/app_theme.dart';
import 'package:check_d/features/agent/application/agent_providers.dart';
import 'package:check_d/features/agent/domain/agent_models.dart';
import 'package:check_d/features/agent/presentation/agent_page.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

const _boundaryKey = ValueKey('agent-entry-render');

void main() {
  for (final skin in [AppSkin.lamb, AppSkin.slate, AppSkin.neutral]) {
    testWidgets(
      '${skin.id.name} entry clips hover and press to its rounded surface',
      (tester) async {
        await _showEntry(tester, skin);
        final idle = await _samplePixels(tester);
        final pointer = await tester.createGesture(
          kind: PointerDeviceKind.mouse,
        );
        await pointer.addPointer(location: Offset.zero);
        final center = tester.getCenter(find.byType(AgentEntryCard));
        await pointer.moveTo(center);
        await tester.pumpAndSettle();
        final hovered = await _samplePixels(tester);
        _expectTint(idle, hovered, skin.primaryStrong, .05);

        await pointer.down(center);
        await tester.pumpAndSettle();
        final pressed = await _samplePixels(tester);
        _expectTint(hovered, pressed, skin.primaryStrong, .10);
        await pointer.up();
        await tester.pumpAndSettle();
        expect(find.byType(AgentPage), findsOneWidget);
        await pointer.removePointer();
      },
    );
  }

  testWidgets('keyboard focus highlights the card and Enter opens the agent', (
    tester,
  ) async {
    await _showEntry(tester, AppSkin.lamb);
    final idle = await _samplePixels(tester);
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    await tester.pumpAndSettle();
    _expectTint(
      idle,
      await _samplePixels(tester),
      AppSkin.lamb.primaryStrong,
      .15,
    );
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pumpAndSettle();
    expect(find.byType(AgentPage), findsOneWidget);
  });
}

Future<void> _showEntry(WidgetTester tester, AppSkin skin) async {
  final previous = AppSkinHost.current;
  AppSkinHost.apply(skin);
  addTearDown(() => AppSkinHost.apply(previous));
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        agentOwnerProvider.overrideWithValue('test-user'),
        agentWorkspaceProvider.overrideWith(
          (_) => Stream.value(const AgentWorkspace()),
        ),
      ],
      child: MaterialApp(
        theme: AppTheme.build(skin),
        home: Scaffold(
          body: Center(
            child: RepaintBoundary(
              key: _boundaryKey,
              child: ColoredBox(
                color: skin.background,
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: SizedBox(
                    width: 360,
                    child: AgentEntryCard(compact: skin == AppSkin.lamb),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

// Sample the blank parts of the actual ink layer, away from text and artwork.
// The four corners include the card's antialiased cutout and its outer shadow.
Future<List<Color>> _samplePixels(WidgetTester tester) async {
  final finder = find.byKey(_boundaryKey);
  final boundary = tester.renderObject<RenderRepaintBoundary>(finder);
  final card = tester
      .getRect(find.byType(AgentEntryCard))
      .shift(-tester.getTopLeft(finder));
  final points = [
    card.topLeft + const Offset(2, 2),
    card.topRight + const Offset(-3, 2),
    card.bottomLeft + const Offset(2, -3),
    card.bottomRight + const Offset(-3, -3),
    card.centerLeft + const Offset(5, 0),
    card.centerRight + const Offset(-5, 0),
    card.bottomCenter + const Offset(0, -4),
  ];
  return (await tester.runAsync(() async {
    final image = await boundary.toImage();
    try {
      final data = (await image.toByteData(
        format: ui.ImageByteFormat.rawRgba,
      ))!;
      return points.map((point) {
        final offset = (point.dy.floor() * image.width + point.dx.floor()) * 4;
        return Color.fromARGB(
          255,
          data.getUint8(offset),
          data.getUint8(offset + 1),
          data.getUint8(offset + 2),
        );
      }).toList();
    } finally {
      image.dispose();
    }
  }))!;
}

void _expectTint(
  List<Color> before,
  List<Color> after,
  Color accent,
  double opacity,
) {
  expect(
    after.take(4),
    orderedEquals(before.take(4)),
    reason: 'Ink escaped a rounded corner.',
  );
  for (var i = 4; i < before.length; i++) {
    final expected = Color.alphaBlend(
      accent.withValues(alpha: opacity),
      before[i],
    );
    final actual = after[i];
    expect(
      actual,
      isNot(before[i]),
      reason: 'The surface did not react at sample $i.',
    );
    for (final (rendered, reference) in [
      (actual.r, expected.r),
      (actual.g, expected.g),
      (actual.b, expected.b),
    ]) {
      expect(
        rendered,
        closeTo(reference, 3 / 255),
        reason: 'Incorrect feedback color at sample $i.',
      );
    }
  }
}
