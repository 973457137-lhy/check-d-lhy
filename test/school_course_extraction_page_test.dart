import 'package:check_d/core/database/app_database.dart';
import 'package:check_d/features/agent/application/agent_providers.dart';
import 'package:check_d/features/agent/data/agent_gateway.dart';
import 'package:check_d/features/agent/data/agent_repository.dart';
import 'package:check_d/features/agent/domain/agent_models.dart';
import 'package:check_d/features/agent/presentation/agent_school_page.dart';
import 'package:drift/native.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

const _owner = 'school-test-user';
const _source = '大学物理，A203，每周一 09:00–10:00。学期 2026-11-23 至 2026-12-27。';
const _course = AgentOperation(
  action: 'create_course',
  data: {
    'name': '大学物理',
    'classroom': 'A203',
    'semesterStartsOn': '2026-11-23',
    'semesterEndsOn': '2026-12-27',
    'rules': [
      {
        'weekday': 1,
        'weekRuleType': 'everyWeek',
        'startsAtMinute': 540,
        'endsAtMinute': 600,
      },
    ],
  },
);

class _RecordingGateway implements AgentGateway {
  final requests = <String>[];
  final sources = <List<AgentAttachment>>[];
  final histories = <List<AgentChatMessage>>[];
  bool fail = false;
  List<String> questions = const [];
  List<AgentOperation> operations = const [_course];

  @override
  Future<String> diagnose() async => '在线';

  @override
  Future<AgentProposal> propose({
    required String request,
    required AgentContext context,
    required List<AgentChatMessage> history,
    List<AgentAttachment> attachments = const [],
  }) async {
    requests.add(request);
    sources.add(List.of(attachments));
    histories.add(List.of(history));
    if (fail) throw const AgentException('识别服务暂时不可用');
    return AgentProposal(
      id: 'school-proposal-${requests.length}',
      contextRevision: context.revision,
      reply: '已读取课表。',
      questions: questions,
      operations: operations,
    );
  }
}

void main() {
  late AppDatabase db;
  late AgentRepository repository;
  late _RecordingGateway gateway;
  late ProviderContainer container;

  setUp(() async {
    db = AppDatabase.forTesting(NativeDatabase.memory());
    repository = AgentRepository(
      database: db,
      userId: _owner,
      clock: () => DateTime(2026, 11, 23, 8),
    );
    gateway = _RecordingGateway();
    container = ProviderContainer(
      overrides: [
        agentOwnerProvider.overrideWithValue(_owner),
        agentOwnerGuardProvider.overrideWithValue((owner) => owner == _owner),
        agentGatewayProvider.overrideWithValue(gateway),
        agentRepositoryProvider.overrideWithValue(repository),
      ],
    );
    await repository.saveProfile({'autoApply': true});
  });

  tearDown(() async {
    container.dispose();
    await db.close();
  });

  Future<void> openAndEnter(
    WidgetTester tester,
    double width,
    String source,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = Size(width, 844);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(home: AgentSchoolPage()),
      ),
    );
    await tester.pumpAndSettle();
    final input = find.byKey(const ValueKey('school-preview'));
    await tester.ensureVisible(input);
    await tester.enterText(input, source);
    await tester.pumpAndSettle();
    expect(gateway.requests, isEmpty);
    final extract = find.byKey(const ValueKey('school-ai-extract'));
    await tester.ensureVisible(extract);
    await tester.tap(extract);
    await tester.pumpAndSettle();
  }

  for (final width in [390.0, 1280.0]) {
    testWidgets(
      'AI extraction at $width previews only the reviewed source before writing',
      (tester) async {
        const unrelated = AgentAttachment(
          name: '私人笔记',
          kind: 'text',
          text: '与导入无关的草稿',
        );
        final chat = container.read(agentInteractionProvider.notifier);
        chat.addAttachments([unrelated]);
        await chat.preview(const [
          AgentOperation(
            action: 'create_task',
            data: {'name': '暂存的事项', 'kind': 'oneTime'},
          ),
        ], '先保留的聊天提案');
        final previous = container.read(agentInteractionProvider).pending;
        expect(previous, isNotNull);

        await openAndEnter(tester, width, _source);
        expect(gateway.requests, hasLength(1));
        expect(gateway.sources.single.single.text, _source);
        expect(gateway.sources.single.single.kind, '教务课表');
        expect(await db.select(db.courseRecords).get(), isEmpty);
        expect(await db.select(db.courseScheduleRuleRecords).get(), isEmpty);

        final confirm = find.text('确认导入日历');
        await tester.ensureVisible(confirm);
        await tester.tap(confirm);
        await tester.pumpAndSettle();
        final course = await db.select(db.courseRecords).getSingle();
        expect(
          [course.name, course.classroom, course.userId],
          ['大学物理', 'A203', _owner],
        );
        final rule = await db.select(db.courseScheduleRuleRecords).getSingle();
        expect(
          [rule.weekday, rule.startsAtMinute, rule.endsAtMinute],
          [1, 540, 600],
        );
        expect(gateway.requests, hasLength(1));
        final preserved = container.read(agentInteractionProvider);
        expect(preserved.attachments, [unrelated]);
        expect(preserved.pending?.id, previous!.id);
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
      },
    );
  }

  testWidgets(
    'mixed non-course operations cannot enter the calendar confirmation',
    (tester) async {
      gateway.operations = [
        _course,
        const AgentOperation(
          action: 'create_task',
          data: {'name': '不应创建的待办', 'kind': 'oneTime'},
        ),
      ];
      await openAndEnter(tester, 390, _source);
      expect(find.text('确认导入日历'), findsNothing);
      expect(gateway.requests, hasLength(1));
      expect(await db.select(db.courseRecords).get(), isEmpty);
      expect(await db.select(db.localTasks).get(), isEmpty);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'failed extraction retries and submits clarification with the same source',
    (tester) async {
      const incomplete = '大学物理，周一 9:00–10:00，A203。';
      gateway.fail = true;
      await openAndEnter(tester, 390, incomplete);
      expect(gateway.requests, hasLength(1));
      expect(await db.select(db.courseRecords).get(), isEmpty);
      gateway.fail = false;
      gateway.operations = [];
      gateway.questions = ['请补充学期起止日期。'];
      final retry = find.text('重新提取');
      await tester.ensureVisible(retry);
      await tester.tap(retry);
      await tester.pumpAndSettle();
      expect(gateway.requests, hasLength(2));
      expect(find.text('确认导入日历'), findsNothing);
      expect(await db.select(db.courseRecords).get(), isEmpty);

      final clarification = find.byKey(
        const ValueKey('school-ai-clarification'),
      );
      const term = '2026-11-23 至 2026-12-27';
      await tester.ensureVisible(clarification);
      await tester.enterText(clarification, term);
      await tester.pump();
      gateway.operations = [_course];
      gateway.questions = [];
      final again = find.text('补充后重新提取');
      await tester.ensureVisible(again);
      await tester.tap(again);
      await tester.pumpAndSettle();
      expect(gateway.requests, hasLength(3));
      expect(
        [
          ...gateway.requests,
          ...gateway.histories.last.map((m) => m.text),
        ].join('\n'),
        contains(term),
      );
      expect(
        gateway.sources.map((batch) => batch.single.text),
        everyElement(incomplete),
      );
      expect(find.text('确认导入日历'), findsOneWidget);
      expect(await db.select(db.courseRecords).get(), isEmpty);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );
}
