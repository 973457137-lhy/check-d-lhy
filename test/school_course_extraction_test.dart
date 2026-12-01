import 'package:check_d/core/database/app_database.dart';
import 'package:check_d/features/agent/application/school_course_extraction.dart';
import 'package:check_d/features/agent/data/agent_gateway.dart';
import 'package:check_d/features/agent/data/agent_repository.dart';
import 'package:check_d/features/agent/domain/agent_models.dart';
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';

const course = AgentOperation(
  action: 'create_course',
  data: {
    'name': '程序设计',
    'semesterStartsOn': '2026-11-23',
    'semesterEndsOn': '2026-12-20',
    'classroom': 'A101',
    'rules': [
      {
        'weekday': 1,
        'startsAtMinute': 1080,
        'endsAtMinute': 1140,
        'weekRuleType': 'everyWeek',
      },
    ],
  },
);
const source = AgentAttachment(
  name: '教务课表（school.example）',
  kind: '教务课表',
  text: '程序设计 每周一 18:00–19:00',
);

class _Gateway implements AgentGateway {
  List<AgentOperation> operations = [course];
  List<String> questions = [];
  AgentContext? received;
  late List<AgentAttachment> sentFiles;
  late List<AgentChatMessage> sentHistory;
  String requestText = '';
  void Function()? onRequest;

  @override
  Future<AgentProposal> propose({
    required String request,
    required AgentContext context,
    required List<AgentChatMessage> history,
    List<AgentAttachment> attachments = const [],
  }) async {
    received = context;
    sentHistory = history;
    sentFiles = attachments;
    requestText = request;
    onRequest?.call();
    return AgentProposal(
      id: 'test-import',
      reply: '课程识别结果',
      contextRevision: context.revision,
      operations: operations,
      questions: questions,
    );
  }

  @override
  Future<String> diagnose() async => 'ok';
}

void main() {
  late AppDatabase db;
  late _Gateway gateway;
  late AgentRepository repository;
  late SchoolCourseExtraction extraction;
  var current = true;
  final now = DateTime(2026, 11, 23, 8);
  setUp(() async {
    current = true;
    db = AppDatabase.forTesting(NativeDatabase.memory());
    repository = AgentRepository(
      database: db,
      userId: 'student',
      clock: () => now,
      isCurrentOwner: () => current,
    );
    await repository.saveProfile({
      'confirmedFrom': '2026-11-23',
      'confirmedThrough': '2026-11-29',
      'autoApply': true,
    });
    gateway = _Gateway();
    extraction = SchoolCourseExtraction(
      repository: repository,
      gateway: gateway,
      isCurrent: () => current,
    );
  });
  tearDown(() => db.close());

  test(
    'scoped extraction excludes chat and private context, then confirms once',
    () async {
      await repository.appendTurn(
        AgentChatMessage(role: 'user', text: '私人聊天', createdAt: now),
        AgentChatMessage(role: 'assistant', text: '私人回复', createdAt: now),
      );
      final proposal = await extraction.recognize(
        source,
        clarification: '学期从11月23日开始',
      );
      expect(gateway.requestText, contains('学期从11月23日开始'));
      expect(gateway.sentHistory, isEmpty);
      expect(gateway.sentFiles.single.text, source.text);
      expect(gateway.sentFiles.single.name, isNot(contains('school.example')));
      expect(
        gateway.received!.toJson().keys,
        unorderedEquals(['semesters', 'templates', 'courses', 'revision']),
      );
      expect((await repository.loadWorkspace()).messages, hasLength(2));
      expect(await db.select(db.courseRecords).get(), isEmpty);
      expect((await extraction.confirm(proposal)).changedCount, 1);
      expect((await extraction.confirm(proposal)).alreadyApplied, isTrue);
      expect((await db.select(db.courseRecords).get()).single.name, '程序设计');
    },
  );

  test(
    'AI extraction keeps overlapping managed task at its original time',
    () async {
      await repository.applyProposal(
        AgentProposal(
          id: 'managed-task',
          reply: '安排阅读',
          contextRevision: (await repository.buildContext()).revision,
          operations: [
            const AgentOperation(
              action: 'create_task',
              data: {
                'name': '阅读',
                'kind': 'oneTime',
                'executionMode': 'timed',
                'durationMinutes': 30,
                'scheduledAt': '2026-11-23T18:00:00',
                'standard': '完成阅读',
              },
            ),
          ],
        ),
      );
      Future<Object?> taskSlot() async =>
          ((await repository.buildContext()).data['tasks'] as List)
              .single['scheduledAt'];
      final original = await taskSlot();
      expect(original, isNotNull);
      final proposal = await extraction.recognize(source);
      expect(proposal.operations.map((op) => op.action), ['create_course']);
      expect(proposal.warnings.join(), contains('重叠'));
      await extraction.confirm(proposal);
      expect(await taskSlot(), original);
    },
  );

  test(
    'missing times or unanswered questions keep every course pending',
    () async {
      gateway.operations = [
        course,
        const AgentOperation(
          action: 'create_course',
          data: {'name': '体育', 'rules': []},
        ),
      ];
      final incomplete = await extraction.recognize(source);
      expect(incomplete.questions.join(), contains('体育'));
      expect(incomplete.operations, isEmpty);
      await expectLater(
        extraction.confirm(incomplete),
        throwsA(isA<AgentException>()),
      );
      gateway.operations = [course];
      gateway.questions = ['这门课从第几周开始？'];
      final unresolved = await extraction.recognize(source);
      expect(unresolved.questions, hasLength(1));
      expect(unresolved.operations, isEmpty);
      expect(await db.select(db.courseRecords).get(), isEmpty);
    },
  );

  test(
    'a mixed result cannot modify any data, even with explicit confirmation',
    () async {
      gateway.operations = [
        course,
        const AgentOperation(action: 'archive_course', entityId: 'existing'),
      ];
      await expectLater(
        extraction.recognize(source),
        throwsA(isA<AgentException>()),
      );
      await expectLater(
        extraction.confirm(
          AgentProposal(
            id: 'mixed-result',
            reply: 'mixed',
            contextRevision: (await repository.buildContext()).revision,
            operations: gateway.operations,
          ),
        ),
        throwsA(isA<AgentException>()),
      );
      expect(await db.select(db.courseRecords).get(), isEmpty);
    },
  );

  test(
    'switching account discards a delayed reply and prevents a late confirmation',
    () async {
      final proposal = await extraction.recognize(source);
      gateway.onRequest = () => current = false;
      await expectLater(
        extraction.recognize(source),
        throwsA(
          isA<AgentException>().having(
            (e) => e.code,
            'code',
            'account_changed',
          ),
        ),
      );
      await expectLater(
        extraction.confirm(proposal),
        throwsA(isA<AgentException>()),
      );
      expect(await db.select(db.courseRecords).get(), isEmpty);
    },
  );
}
