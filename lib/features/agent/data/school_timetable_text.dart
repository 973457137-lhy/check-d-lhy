import 'package:html/dom.dart' as dom;
import 'package:html/parser.dart' as html;

// Both the embedded browser and pasted HTML use the same course-column filter.
// The browser sends bounded cell text only. HTML attributes never become text.
const schoolTableLimit = 20;
const schoolRowLimit = 400;
const schoolColumnLimit = 32;
const schoolTextLimit = 60000;

final _dayHeading = RegExp(
  r'^(?:星期|周|礼拜)[一二三四五六日天]|^(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)$',
  caseSensitive: false,
);
final _nameHeading = RegExp(
  r'^(课程名称|课程名|课程|科目|course(?: name)?|subject)$',
  caseSensitive: false,
);
final _timeHeading = RegExp(
  r'^(?:上课)?(?:星期|周几|日期|周次|教学周|周数|节次|节数|时间|开始时间|结束时间)|^(?:day|weekday|week|weeks|period|time|start|end)$',
  caseSensitive: false,
);
final _extraHeading = RegExp(
  r'^(?:上课)?(?:教室|地点|校区)|^(任课教师|授课教师|教师|老师|教员|学期|room|location|teacher|instructor|semester)$',
  caseSensitive: false,
);
final _periodLabel = RegExp(
  r'^(?:第?[\d一二三四五六七八九十]+(?:[-~至、，,][\d一二三四五六七八九十]+)*节?|上午|下午|晚上|早晨|中午|\d{1,2}[:：]\d{2}.*)$',
);

typedef SchoolTextPreview = ({String text, bool truncated});

SchoolTextPreview timetableFromTables(List tables, {bool truncated = false}) {
  final out = StringBuffer();
  truncated |= tables.length > schoolTableLimit;
  for (final table in tables.take(schoolTableLimit).whereType<List>()) {
    truncated |= table.length > schoolRowLimit;
    List<int>? columns;
    var grid = false;
    var newSection = true;
    final pending = <int, ({String text, int remaining})>{};
    for (final cells in table.take(schoolRowLimit).whereType<List>()) {
      truncated |= cells.length > schoolColumnLimit;
      final row = <String>[];
      void extendPreviousRows() {
        while (row.length < schoolColumnLimit &&
            pending.containsKey(row.length)) {
          final index = row.length;
          final carry = pending.remove(index)!;
          row.add(carry.text);
          if (carry.remaining > 1) {
            pending[index] = (text: carry.text, remaining: carry.remaining - 1);
          }
        }
      }

      for (final cell in cells.take(schoolColumnLimit)) {
        extendPreviousRows();
        final value = (cell is Map ? cell['text'] : cell);
        final text = value is String ? value.trim() : '';
        final colspan = cell is Map
            ? _span(cell['colspan'], schoolColumnLimit)
            : 1;
        final rowspan = cell is Map
            ? _span(cell['rowspan'], schoolRowLimit)
            : 1;
        for (var n = 0; n < colspan && row.length < schoolColumnLimit; n++) {
          if (rowspan > 1) {
            pending[row.length] = (text: text, remaining: rowspan - 1);
          }
          row.add(text);
        }
      }
      extendPreviousRows();
      final dayColumns = <int>[];
      final scheduleColumns = <int>[];
      var hasCourse = false;
      var hasTime = false;
      for (var i = 0; i < row.length; i++) {
        final cell = row[i];
        if (_dayHeading.hasMatch(cell)) dayColumns.add(i);
        if (_timeHeading.hasMatch(cell)) hasTime = true;
        if (_nameHeading.hasMatch(cell)) hasCourse = true;
        if (_nameHeading.hasMatch(cell) ||
            _timeHeading.hasMatch(cell) ||
            _extraHeading.hasMatch(cell)) {
          scheduleColumns.add(i);
        }
      }
      if (dayColumns.length >= 2) {
        grid = true;
        columns = dayColumns;
      } else if (hasCourse && hasTime) {
        grid = false;
        columns = scheduleColumns;
      }
      if (columns == null || row.isEmpty) continue;
      // A merged section title/footer spans every day. It is not a lesson.
      if (grid &&
          columns.length > 1 &&
          cells.length == 1 &&
          cells.first is Map &&
          _span((cells.first as Map)['colspan'], schoolColumnLimit) >=
              columns.length) {
        continue;
      }
      final values = [
        for (final i in columns)
          if (i < row.length) row[i] else '',
      ];
      if (!values.any((v) => v.isNotEmpty)) continue;
      if (grid && columns.first > 0) {
        values.insert(
          0,
          row.take(columns.first).where(_periodLabel.hasMatch).join(' '),
        );
      }
      if (newSection && out.isNotEmpty) out.writeln();
      newSection = false;
      out.writeln(values.join('\t'));
      if (out.length > schoolTextLimit) {
        return (
          text: out.toString().substring(0, schoolTextLimit),
          truncated: true,
        );
      }
    }
  }
  return (text: out.toString().trim(), truncated: truncated);
}

SchoolTextPreview timetableFromHtml(String source) {
  final document = html.parse(source);
  const excluded =
      'form,input,textarea,select,button,script,style,noscript,iframe,object,embed,[contenteditable],[hidden],[aria-hidden="true"]';
  for (final element in document.querySelectorAll(excluded)) {
    element.remove();
  }
  for (final element in document.querySelectorAll('[style]')) {
    if (RegExp(
      r'(display\s*:\s*none|visibility\s*:\s*hidden)',
      caseSensitive: false,
    ).hasMatch(element.attributes['style']!)) {
      element.remove();
    }
  }
  final result = <List<List<Object>>>[];
  final tables = document.querySelectorAll(
    'table,[role="table"],[role="grid"]',
  );
  var truncated = tables.length > schoolTableLimit;
  for (final table in tables.take(schoolTableLimit)) {
    final rows = table.querySelectorAll('tr,[role="row"]');
    truncated |= rows.length > schoolRowLimit;
    final values = <List<Object>>[];
    for (final row in rows.take(schoolRowLimit)) {
      final cells = row.children.where(
        (e) =>
            const {'td', 'th'}.contains(e.localName) ||
            const {
              'cell',
              'gridcell',
              'columnheader',
              'rowheader',
            }.contains(e.attributes['role']),
      );
      truncated |= cells.length > schoolColumnLimit;
      values.add([
        for (final cell in cells.take(schoolColumnLimit))
          {
            'text': _cellText(cell),
            'colspan': int.tryParse(cell.attributes['colspan'] ?? ''),
            'rowspan': int.tryParse(cell.attributes['rowspan'] ?? ''),
          },
      ]);
    }
    result.add(values);
  }
  return timetableFromTables(result, truncated: truncated);
}

int _span(Object? value, int limit) =>
    value is int ? value.clamp(1, limit).toInt() : 1;

String _cellText(dom.Element cell) {
  for (final br in cell.querySelectorAll('br')) {
    br.replaceWith(dom.Text(' '));
  }
  return cell.text.replaceAll(RegExp(r'\s+'), ' ').trim();
}
