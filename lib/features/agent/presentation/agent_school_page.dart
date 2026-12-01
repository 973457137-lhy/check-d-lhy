import 'dart:typed_data';
import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../../core/theme/app_theme.dart';
import '../../../shared/widgets/check_d_design.dart';
import '../../courses/presentation/course_schedule_import_page.dart';
import '../data/agent_attachment_service.dart';
import '../data/school_timetable_text.dart';
import '../domain/agent_models.dart';
import 'school/agent_school_browser.dart';
import 'school_course_extraction_page.dart';

/// The school site and preview stay local until the user requests recognition.
class AgentSchoolPage extends StatefulWidget {
  const AgentSchoolPage({super.key, this.initialUrl, this.browserFactory});

  final String? initialUrl;
  final AgentSchoolBrowserFactory? browserFactory;

  @override
  State<AgentSchoolPage> createState() => _AgentSchoolPageState();
}

class _AgentSchoolPageState extends State<AgentSchoolPage> {
  final _form = GlobalKey<FormState>();
  late final TextEditingController _url;
  final _preview = TextEditingController();
  late final AgentSchoolBrowser _browser;
  bool _busy = false;
  bool _opened = false;
  bool _truncated = false;
  String? _schoolHost;
  String? _error;
  AgentAttachment? _screenshot;
  Uint8List? _thumbnail;
  String? _filePreview;

  bool get _isHtml => RegExp(
    r'<(?:!doctype|/?[a-z][\w:-]*)(?:[\s/>])',
    caseSensitive: false,
  ).hasMatch(_preview.text);

  @override
  void initState() {
    super.initState();
    _url = TextEditingController(text: widget.initialUrl ?? '');
    _browser = (widget.browserFactory ?? createAgentSchoolBrowser)();
  }

  @override
  void dispose() {
    _browser.dispose();
    _url.dispose();
    _preview.dispose();
    super.dispose();
  }

  Future<void> _open() async {
    if (!_form.currentState!.validate()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final uri = validateSchoolUrl(_url.text);
      await _browser.open(uri);
      if (!mounted) return;
      setState(() {
        _opened = true;
        _schoolHost = uri.host;
      });
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = error is FormatException
              ? error.message.toString()
              : '教务网页暂时无法打开，请使用粘贴文本或导入截图/文件。',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _extract() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final extraction = decodeSchoolExtraction(await _browser.extract());
      if (!mounted) return;
      setState(() {
        _preview.text = extraction.text;
        _filePreview = null;
        _screenshot = null;
        _thumbnail = null;
        _truncated = extraction.truncated;
      });
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = error is FormatException
              ? error.message.toString()
              : '未能提取课表。请确认已进入课表页，或使用截图/导出文件。',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openExternal() async {
    if (!_form.currentState!.validate()) return;
    final uri = validateSchoolUrl(_url.text);
    try {
      if (await launchUrl(uri, mode: LaunchMode.externalApplication)) return;
    } catch (_) {
      // The URL remains available to copy when the platform has no handler.
    }
    if (mounted) setState(() => _error = '系统浏览器未能打开，请复制学校地址到浏览器后登录。');
  }

  Future<void> _pickSchoolFile() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final picked = await FilePicker.platform.pickFiles(
        type: FileType.custom,
        allowedExtensions: ['png', 'jpg', 'jpeg', 'webp', 'html', 'htm'],
        withData: true,
      );
      if (picked == null || !mounted) return;
      final file = picked.files.single;
      final bytes = file.bytes;
      if (bytes == null || bytes.length > AgentAttachmentService.maxFileBytes) {
        throw const FormatException('请选择不超过 20 MB 的课表文件。');
      }
      if (const [
        'html',
        'htm',
      ].contains(file.name.split('.').last.toLowerCase())) {
        final source = utf8.decode(bytes, allowMalformed: true);
        final parsed = timetableFromHtml(source);
        if (parsed.text.isEmpty || parsed.text.contains('\uFFFD')) {
          throw const FormatException('没有识别到可读的课表列。请从学校网页复制课表文字，或发送裁剪好的截图。');
        }
        setState(() {
          _preview.text = parsed.text;
          _filePreview = parsed.text;
          _screenshot = null;
          _thumbnail = null;
          _truncated = parsed.truncated;
        });
        return;
      }
      final attachment = await AgentAttachmentService().read(file.name, bytes);
      if (!mounted) return;
      final thumbnail = Uri.parse(
        attachment.images.single,
      ).data!.contentAsBytes();
      setState(() {
        if (_filePreview != null && _preview.text == _filePreview) {
          _preview.clear();
          _truncated = false;
        }
        _filePreview = null;
        _screenshot = attachment;
        _thumbnail = thumbnail;
      });
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = error is FormatException
              ? error.message.toString()
              : '图片无法读取，请重新选择。',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  bool get _hasSource => _preview.text.trim().isNotEmpty || _screenshot != null;

  AgentAttachment get _reviewedSource => AgentAttachment(
    name: '教务课表${_schoolHost == null ? '' : '（$_schoolHost）'}.txt',
    kind: '教务课表',
    text: _preview.text.trim(),
    images: _screenshot?.images ?? const [],
    note:
        '用户已核对导入内容。课表的有效起止日期、周次和作息仍需确认。${_truncated ? '原课表超过提取上限，请分批补充。' : ''}',
  );

  Future<void> _recognize() async {
    if (_busy || _isHtml || !_hasSource) return;
    FocusScope.of(context).unfocus();
    final source = _reviewedSource;
    setState(() => _busy = true);
    final imported = await Navigator.of(context).push<bool>(
      checkDPageRoute<bool>(
        builder: (_) => SchoolCourseExtractionPage(source: source),
      ),
    );
    if (!mounted) return;
    setState(() => _busy = false);
    if (imported == true) Navigator.pop(context);
  }

  void _finish() {
    if (_isHtml) {
      final preview = timetableFromHtml(_preview.text.trim());
      setState(() {
        _preview.text = preview.text;
        _truncated = preview.truncated;
        _error = preview.text.isEmpty ? '没有识别到课表列。请复制课表文字，或选择截图或导出文件。' : null;
      });
      return;
    }
    if (_hasSource) Navigator.pop<AgentAttachment>(context, _reviewedSource);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: AppColors.background,
      appBar: AppBar(title: const Text('导入教务课表')),
      bottomNavigationBar: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 10),
          child: Center(
            heightFactor: 1,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 520),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    _isHtml
                        ? '请先整理 HTML，核对提取出的课表。'
                        : _hasSource
                        ? '点击后将这份课表发给小羊，核对结果后再导入。'
                        : '先粘贴课表文字，或选择课表截图、HTML 文件。',
                    textAlign: TextAlign.center,
                    style: theme.textTheme.bodySmall,
                  ),
                  const SizedBox(height: 6),
                  FilledButton.icon(
                    key: const ValueKey('school-ai-extract'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size.fromHeight(46),
                    ),
                    onPressed: _busy || !_hasSource || _isHtml
                        ? null
                        : _recognize,
                    icon: const Icon(Icons.auto_awesome_outlined, size: 19),
                    label: const Text('AI 提取课程'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
      body: SafeArea(
        child: LayoutBuilder(
          builder: (context, constraints) {
            final compact = constraints.maxWidth < 600;
            return SingleChildScrollView(
              padding: EdgeInsets.all(compact ? 16 : 24),
              child: Align(
                alignment: Alignment.topCenter,
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 1050),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _panel(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                Icon(
                                  Icons.school_outlined,
                                  color: AppColors.primaryStrong,
                                ),
                                const SizedBox(width: 12),
                                Expanded(
                                  child: Text(
                                    '从学校教务平台导入',
                                    style: theme.textTheme.titleMedium,
                                  ),
                                ),
                              ],
                            ),
                            const SizedBox(height: 12),
                            const Text(
                              '从学校官网复制教务入口地址，核对域名后，在学校的 HTTPS 登录页输入账号和密码。CheckD 的聊天框不需要这些信息。',
                            ),
                            const SizedBox(height: 8),
                            const Text(
                              '登录后打开「我的课表」，选好学期，复制课表或裁剪截图。点「AI 提取课程」，小羊会识别课名、周次、时间和教室。',
                            ),
                            const SizedBox(height: 12),
                            Text(
                              _browser.capabilityNote,
                              style: theme.textTheme.bodyMedium?.copyWith(
                                color: AppColors.muted,
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 16),
                      _panel(
                        child: Form(
                          key: _form,
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              TextFormField(
                                controller: _url,
                                keyboardType: TextInputType.url,
                                autocorrect: false,
                                enableSuggestions: false,
                                decoration: const InputDecoration(
                                  labelText: '学校教务网站地址',
                                  hintText: 'https://jw.example.edu.cn',
                                  prefixIcon: Icon(Icons.link),
                                ),
                                validator: (value) {
                                  try {
                                    validateSchoolUrl(value ?? '');
                                    return null;
                                  } on FormatException catch (error) {
                                    return error.message.toString();
                                  }
                                },
                                onFieldSubmitted: (_) {
                                  if (!_busy) _open();
                                },
                              ),
                              const SizedBox(height: 16),
                              Wrap(
                                spacing: 12,
                                runSpacing: 12,
                                children: [
                                  FilledButton.tonalIcon(
                                    onPressed: _busy ? null : _open,
                                    icon: const Icon(Icons.open_in_browser),
                                    label: Text(
                                      _browser.canExtract
                                          ? '打开并自行登录'
                                          : '在浏览器打开',
                                    ),
                                  ),
                                  if (_browser.canExtract)
                                    OutlinedButton.icon(
                                      onPressed: _busy || !_opened
                                          ? null
                                          : _extract,
                                      icon: const Icon(
                                        Icons.table_view_outlined,
                                      ),
                                      label: const Text('提取当前课表'),
                                    ),
                                  if (_browser.canExtract)
                                    TextButton(
                                      onPressed: _busy ? null : _openExternal,
                                      child: const Text('在系统浏览器登录'),
                                    ),
                                  TextButton.icon(
                                    onPressed: _busy
                                        ? null
                                        : () => Navigator.of(context).push(
                                            MaterialPageRoute<void>(
                                              builder: (_) =>
                                                  const CourseScheduleImportPage(),
                                            ),
                                          ),
                                    icon: const Icon(
                                      Icons.file_open_outlined,
                                      size: 18,
                                    ),
                                    label: const Text('其他导入方式'),
                                  ),
                                ],
                              ),
                              if (_busy)
                                const Padding(
                                  padding: EdgeInsets.only(top: 16),
                                  child: LinearProgressIndicator(),
                                ),
                              if (_error != null)
                                Padding(
                                  padding: const EdgeInsets.only(top: 12),
                                  child: Semantics(
                                    liveRegion: true,
                                    child: Text(
                                      _error!,
                                      style: TextStyle(
                                        color: theme.colorScheme.error,
                                      ),
                                    ),
                                  ),
                                ),
                              if (_opened && _browser.canExtract)
                                Padding(
                                  padding: const EdgeInsets.only(top: 16),
                                  child: ClipRRect(
                                    borderRadius: BorderRadius.circular(16),
                                    child: SizedBox(
                                      height: compact ? 400 : 480,
                                      child: _browser.buildView(),
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 16),
                      _panel(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Text('检查课表内容', style: theme.textTheme.titleMedium),
                            const SizedBox(height: 8),
                            const Text(
                              '粘贴课表文字或 HTML，也可以选择裁剪好的课表截图。请先移除姓名、学号等个人信息。',
                            ),
                            if (_truncated)
                              Padding(
                                padding: const EdgeInsets.only(top: 12),
                                child: Text(
                                  '课表超过提取上限，当前预览只保留部分内容。请拆分并补充其余课表。',
                                  style: TextStyle(color: AppColors.orange),
                                ),
                              ),
                            const SizedBox(height: 16),
                            if (_thumbnail != null)
                              Image.memory(
                                _thumbnail!,
                                height: 180,
                                fit: BoxFit.contain,
                                semanticLabel: '将随本次课表发送的截图',
                              ),
                            Wrap(
                              children: [
                                TextButton.icon(
                                  onPressed: _busy ? null : _pickSchoolFile,
                                  icon: const Icon(Icons.image_outlined),
                                  label: Text(
                                    _thumbnail == null
                                        ? '选择课表截图或 HTML 文件'
                                        : '更换课表文件',
                                  ),
                                ),
                                if (_thumbnail != null)
                                  IconButton(
                                    tooltip: '移除截图',
                                    onPressed: () => setState(() {
                                      _screenshot = null;
                                      _thumbnail = null;
                                    }),
                                    icon: const Icon(Icons.close),
                                  ),
                              ],
                            ),
                            TextField(
                              key: const ValueKey('school-preview'),
                              controller: _preview,
                              minLines: 6,
                              maxLines: 16,
                              maxLength:
                                  AgentAttachmentService.maxTextCharacters,
                              decoration: const InputDecoration(
                                labelText: '课表预览（可修改）',
                                alignLabelWithHint: true,
                                hintText: '粘贴或提取课表后在这里检查',
                              ),
                              onChanged: (_) => setState(() {}),
                            ),
                            const SizedBox(height: 12),
                            Align(
                              alignment: Alignment.centerRight,
                              child: TextButton.icon(
                                onPressed:
                                    _busy ||
                                        (_preview.text.trim().isEmpty &&
                                            _screenshot == null)
                                    ? null
                                    : _finish,
                                icon: Icon(
                                  _isHtml
                                      ? Icons.cleaning_services_outlined
                                      : Icons.attach_file,
                                ),
                                label: Text(_isHtml ? '整理HTML并预览' : '添加到本次对话'),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            );
          },
        ),
      ),
    );
  }

  Widget _panel({required Widget child}) => Container(
    padding: const EdgeInsets.all(20),
    decoration: BoxDecoration(
      color: AppColors.glassStrong,
      border: Border.all(color: AppColors.border),
      borderRadius: BorderRadius.circular(24),
    ),
    child: child,
  );
}
