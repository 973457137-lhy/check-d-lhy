import '../data/agent_gateway.dart';
import '../data/agent_repository.dart';
import '../domain/agent_models.dart';

/// AI timetable imports have their own request and preview. A course import
/// never consumes chat history, pending attachments or the auto-apply setting.
class SchoolCourseExtraction {
  SchoolCourseExtraction({
    required this.repository,
    required this.gateway,
    this.isCurrent,
  });

  final AgentRepository repository;
  final AgentGateway gateway;
  final bool Function()? isCurrent;

  void _checkOwner() {
    if (isCurrent?.call() == false) {
      throw const AgentException(
        '课表导入已关闭或账号已切换，请重新打开。',
        code: 'account_changed',
      );
    }
  }

  Future<AgentProposal> recognize(
    AgentAttachment source, {
    String clarification = '',
  }) async {
    _checkOwner();
    if (source.kind != '教务课表' ||
        (source.text.trim().isEmpty && source.images.isEmpty)) {
      throw const AgentException('请先粘贴课表文字或选择课表图片。');
    }
    final context = await repository.buildContext();
    _checkOwner();
    final bounded = context.toJson();
    final courses = (bounded['courses'] as List? ?? const []).whereType<Map>();
    final modelContext = AgentContext(
      ownerId: context.ownerId,
      revision: context.revision,
      data: {
        'semesters': bounded['semesters'] ?? const [],
        'templates': bounded['templates'] ?? const [],
        'courses': [
          for (final course in courses)
            {
              for (final key in const [
                'name',
                'semesterId',
                'semester',
                'semesterStartsOn',
                'semesterEndsOn',
                'classroom',
                'teacher',
              ])
                if (course[key] != null) key: course[key],
              'rules': [
                for (final rule
                    in (course['rules'] as List? ?? const []).whereType<Map>())
                  if (rule['deletedAt'] == null)
                    {
                      for (final key in const [
                        'weekday',
                        'startsAtMinute',
                        'endsAtMinute',
                        'startWeek',
                        'endWeek',
                        'weekRuleType',
                        'weekNumbersJson',
                        'intervalWeeks',
                        'classroomOverride',
                      ])
                        if (rule[key] != null) key: rule[key],
                    },
              ],
            },
        ],
      },
    );
    final answers = clarification.trim();
    final reply = await gateway.propose(
      request:
          '识别本次教务课表的全部课程。列出课名、星期、周次、起止时间、教室和已知教师，生成新增课程的确认清单。'
          '只用 create_course，每门课合并所有上课规则，略过完全相同的已有课程。保留单双周、分段周次。'
          '需按学期限定实际生效范围。学期起止日期、周次或节次实际钟点不明时，先列出看清的内容，在 questions 中问我，operations 返回空数组。'
          '教室、教师缺失时留空即可。面向学生的回复、问题和提醒请用日常中文。'
          '界面会列出所有可导入的课程，回复简短说明结果即可。请用学期、上课时间等称呼，省略技术字段名和内部编号。'
          '${answers.isEmpty ? '' : '\n我对这份课表补充的信息：\n$answers'}',
      context: modelContext,
      history: const [],
      attachments: [
        AgentAttachment(
          name: '教务课表',
          kind: source.kind,
          text: source.text,
          images: source.images,
        ),
      ],
    );
    _checkOwner();
    if (reply.operations.any((op) => op.action != 'create_course')) {
      throw const AgentException('这次识别包含课表导入以外的操作，请重新提取。');
    }
    final questions = {...reply.questions};
    for (final op in reply.operations) {
      final course = op.data;
      final name = course['name'];
      if (name is! String || name.trim().isEmpty) {
        questions.add('请补充没有识别到名称的课程。');
      }
      final label = name is String && name.trim().isNotEmpty
          ? '「$name」'
          : '这门课';
      final termId = course['semesterId'];
      final knownTerm =
          termId is String &&
          (context.data['semesters'] as List? ?? const []).whereType<Map>().any(
            (term) => term['id'] == termId,
          );
      final start = DateTime.tryParse(
        course['semesterStartsOn']?.toString() ?? '',
      );
      final end = DateTime.tryParse(course['semesterEndsOn']?.toString() ?? '');
      if (termId != null && !knownTerm) {
        questions.add('请确认$label属于哪个学期，或提供学期的起止日期。');
      } else if (!knownTerm &&
          (start == null || end == null || end.isBefore(start))) {
        questions.add('请补充$label的学期起止日期。');
      }
      final rules = course['rules'];
      if (rules is! List ||
          rules.isEmpty ||
          rules.any((rule) {
            if (rule is! Map) return true;
            final day = rule['weekday'],
                from = rule['startsAtMinute'],
                through = rule['endsAtMinute'];
            return day is! int ||
                day < 1 ||
                day > 7 ||
                from is! int ||
                from < 0 ||
                through is! int ||
                through > 1440 ||
                through <= from;
          })) {
        questions.add('请补充$label的上课星期、周次及实际起止时间。');
      }
    }
    if (questions.isNotEmpty) {
      return AgentProposal(
        id: reply.id,
        contextRevision: reply.contextRevision,
        reply: reply.reply,
        questions: questions.toList(),
        warnings: reply.warnings,
      );
    }
    final prepared = await repository.prepareSchoolCourseImport(reply);
    _checkOwner();
    return prepared;
  }

  Future<AgentApplyResult> confirm(AgentProposal proposal) async {
    _checkOwner();
    if (!proposal.hasChanges || proposal.questions.isNotEmpty) {
      throw const AgentException('请先补齐课程信息并提取可确认的课程。');
    }
    final result = await repository.applySchoolCourseImport(proposal);
    _checkOwner();
    return result;
  }
}
