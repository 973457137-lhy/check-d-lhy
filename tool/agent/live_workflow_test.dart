// Explicit opt-in: flutter test --no-pub tool/agent/live_workflow_test.dart
// The local bridge must already be running. All business data is in-memory.
import 'dart:convert';
import 'dart:io';

import 'package:check_d/core/database/app_database.dart';
import 'package:check_d/core/sync/sync_queue_service.dart';
import 'package:check_d/features/calendar/domain/calendar_occurrence_builder.dart';
import 'package:check_d/features/courses/data/course_repository.dart';
import 'package:check_d/features/agent/data/agent_gateway.dart';
import 'package:check_d/features/agent/application/school_course_extraction.dart';
import 'package:check_d/features/agent/data/agent_repository.dart';
import 'package:check_d/features/agent/domain/agent_models.dart';
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';

Future<LocalAgentGateway> _liveGateway() async {
  final runtime =
      jsonDecode(
            await File(
              Platform.environment['CHECKD_TEST_RUNTIME_FILE'] ??
                  '${Platform.environment['USERPROFILE'] ?? Platform.environment['HOME']}/.codex/tmp/checkd-agent-runtime.json',
            ).readAsString(),
          )
          as Map;
  return LocalAgentGateway(
    endpoint: Uri.parse(runtime['endpoint'] as String),
    token: runtime['token'] as String,
  );
}

void main() {
  test(
    'reviewed timetable from the model appears in the calendar only after confirmation',
    () async {
      final gateway = await _liveGateway();
      final db = AppDatabase.forTesting(NativeDatabase.memory());
      addTearDown(db.close);
      const owner = 'timetable-test';
      final agent = AgentRepository(database: db, userId: owner);
      final term = mondayOfWeek(DateTime.now()).add(const Duration(days: 7));
      String day(DateTime t) => t.toIso8601String().split('T').first;
      final extraction = SchoolCourseExtraction(
        repository: agent,
        gateway: gateway,
      );
      final proposal = await extraction.recognize(
        AgentAttachment(
          name: '教务课表',
          kind: '教务课表',
          text:
              '学期自 ${day(term)} 至 ${day(term.add(const Duration(days: 27)))}，首日为第一周周一。课程：大学物理；每周星期一，09:00–10:00，教室 A203，所有四周均上课。',
        ),
      );
      expect(proposal.operations.map((op) => op.action), ['create_course']);
      expect(await db.select(db.courseRecords).get(), isEmpty);
      await extraction.confirm(proposal);
      final courses = await CourseRepository(
        database: db,
        syncQueue: SyncQueueService(db),
        userId: owner,
      ).loadCourses();
      final occurrence = buildCalendarOccurrencesForDate(
        date: term,
        courses: courses,
        tasks: [],
        overrides: [],
      ).single;
      expect(occurrence.title, '大学物理');
      expect(occurrence.startMinute, 540);
      expect(occurrence.endMinute, 600);
    },
    timeout: const Timeout(Duration(minutes: 2)),
  );

  test(
    'live model proposal → preview → confirm → update → archive → safe undo',
    () async {
      final gateway = await _liveGateway();
      final database = AppDatabase.forTesting(NativeDatabase.memory());
      addTearDown(database.close);
      final agent = AgentRepository(
        database: database,
        userId: 'live-test-owner',
      );

      Future<AgentProposal> propose(String text) async {
        final context = await agent.buildContext();
        final result = await gateway.propose(
          request: text,
          context: context,
          history: (await agent.loadWorkspace()).messages,
        );
        return agent.prepareProposal(result);
      }

      final created = await propose(
        '添加一个不安排时间的单次事项“联调资料整理”，非计时，备注“先列目录”。只添加这一个事项，不要创建档案或改作息。',
      );
      expect(created.operations.map((o) => o.action), ['create_task']);
      expect(
        await database.select(database.localTasks).get(),
        isEmpty,
        reason: 'model and preview never write business data',
      );
      await agent.applyProposal(created);
      final task = (await database.select(database.localTasks).get()).single;
      expect(task.name, '联调资料整理');
      expect(
        await database.select(database.timerSessionRecords).get(),
        isEmpty,
      );
      expect(
        await database.select(database.taskCompletionRecords).get(),
        isEmpty,
      );

      final renamed = await propose('仅把“联调资料整理”改名为“联调资料归类”，不要改时间、类型或其他资料。');
      expect(renamed.operations.single.entityId, task.id);
      await agent.applyProposal(renamed);
      expect(
        (await database.select(database.localTasks).get()).single.name,
        '联调资料归类',
      );

      final archived = await propose('删除“联调资料归类”，保留历史。不要修改其他数据。');
      expect(archived.operations.single.action, 'archive_task');
      await agent.applyProposal(archived);
      expect(
        (await database.select(database.localTasks).get()).single.status ==
            'archived',
        true,
      );
      await agent.undoLast();
      final restored =
          (await database.select(database.localTasks).get()).single;
      expect(restored.id, task.id);
      expect(restored.status == 'archived', false);
      expect(restored.name, '联调资料归类');
      expect(
        await database.select(database.timerSessionRecords).get(),
        isEmpty,
      );
      expect(
        await database.select(database.taskCompletionRecords).get(),
        isEmpty,
      );

      final query = await propose('我现在有哪些事项？仅查询。');
      expect(query.operations, isEmpty);
      expect(query.reply, contains('联调资料归类'));
    },
    timeout: const Timeout(Duration(minutes: 3)),
  );
}
