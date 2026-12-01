#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实 Supabase schema → Agent 数据结构 的可执行转换层（隔离实现）。

定位
    本模块是 **隔离的 Python 适配层**，供 M1 在 REAL-READ 接通后直接组合调用。
    它 **不是** Flutter/Dart 调度引擎，也不代表引擎已接入线上；任何材料不得据此宣称"已集成"。

设计原则
    1. 只做「行 → 结构」的确定性转换，不做排程决策。
    2. **字段不存在就报缺口，绝不假造**：缺学期锚点、缺时长、缺截止，一律显式记录。
    3. 所有拒绝都有稳定错误码，便于测试与联调。
    4. 纯标准库、无 I/O、无全局状态，输入相同输出必相同。

用法
    from adapter import adapt
    out = adapt(payload, window=("2026-11-09", "2026-11-15"),
                semester_start="2026-09-07")
    out["tasks"] / out["fixed_events"] / out["daily_overrides"]
    out["blocked"] / out["warnings"]
"""

from __future__ import annotations

import datetime as _dt

TZ = "Asia/Shanghai"

WEEK_RULE_TYPES = ("everyWeek", "oddWeeks", "evenWeeks", "everyNWeeks", "custom")
SCHEDULE_TYPES = ("daily", "weekdays", "weekends", "custom")
OVERRIDE_ACTIONS = ("none", "skip", "reschedule", "retarget", "reminder", "courseChange")

# `daily_item_overrides.item_type`：库内是 `oneTime`（camelCase，text+check），
# 读取层可能已转成 `one_time`（契约 §五 第 7 条）。**两侧写法都接受，本层幂等归一**，
# 无论上游转没转过，都不会出现"转第二次"。
_ITEM_TYPE_ALIASES = {
    "recurring": "recurring",
    "oneTime": "one_time", "one_time": "one_time", "one-time": "one_time", "onetime": "one_time",
    "course": "course",
}


def normalize_item_type(value) -> str:
    key = str(value or "")
    if key not in _ITEM_TYPE_ALIASES:
        raise AdapterError("UNKNOWN_ITEM_TYPE", "未知 item_type：%r" % value,
                           {"value": key, "allowed": sorted(set(_ITEM_TYPE_ALIASES.values()))})
    return _ITEM_TYPE_ALIASES[key]


# `course_schedule_rules.week_rule_type`：库内 camelCase（text+check），
# 契约 v2 读取层已转成 snake_case。两侧写法都接受、本层幂等归一，输出恒 snake_case
# —— 与 `item_type` 同一先例：上游转没转过都不会「转第二次」。
_WEEK_RULE_ALIASES = {
    "every_week": "every_week", "everyWeek": "every_week", "everyweek": "every_week",
    "odd_weeks": "odd_weeks", "oddWeeks": "odd_weeks", "oddweeks": "odd_weeks",
    "even_weeks": "even_weeks", "evenWeeks": "even_weeks", "evenweeks": "even_weeks",
    "every_n_weeks": "every_n_weeks", "everyNWeeks": "every_n_weeks",
    "everyNweeks": "every_n_weeks", "every_n_week": "every_n_weeks",
    "custom": "custom",
}
WEEK_RULE_TYPES_CANONICAL = ("every_week", "odd_weeks", "even_weeks", "every_n_weeks", "custom")


def normalize_week_rule_type(value) -> str:
    key = str(value or "")
    if key not in _WEEK_RULE_ALIASES:
        raise AdapterError(
            "UNKNOWN_WEEK_RULE",
            "未知 week_rule_type：%r" % value,
            {"value": key, "allowed": list(WEEK_RULE_TYPES_CANONICAL),
             "note": "库内 camelCase 与契约 snake_case 都接受"},
        )
    return _WEEK_RULE_ALIASES[key]


_ID_KEYS = ("rule_id", "override_id", "course_id", "semester_id", "id")


def _row_id(row: dict, *keys):
    """主键归一：契约 v2 用 `<table>_id`，迁移用 `id`。**必须按表指定键序** ——
    否则 `courses` 行同时带 `semester_id` 时会被误当成主键（本轮踩到）。"""
    for k in (keys or _ID_KEYS):
        v = row.get(k)
        if v:
            return v
    return None


def _minute(row: dict, *keys):
    """分钟双拼写归一：契约 `start_minute`/`end_minute`，迁移 `starts_at_minute`/`ends_at_minute`。"""
    for k in keys:
        if row.get(k) is not None:
            return int(row[k])
    raise AdapterError(
        "MISSING_MINUTE",
        "缺少时间字段（%s）" % " / ".join(keys),
        {"row_id": _row_id(row), "present": sorted(row.keys())},
    )


class AdapterError(Exception):
    """带稳定错误码的转换失败。"""

    def __init__(self, code: str, message: str, detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


# ---------------------------------------------------------------- 基础工具


def _d(value) -> _dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, _dt.date) and not isinstance(value, _dt.datetime):
        return value
    if isinstance(value, _dt.datetime):
        return value.date()
    return _dt.date.fromisoformat(str(value)[:10])


def _iso_dt(value) -> str | None:
    """timestamptz 归一为 +08:00 的 ISO 串；只接受带时区或 UTC 标记的值。"""
    if value is None or value == "":
        return None
    s = str(value)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = _dt.datetime.fromisoformat(s)
    except ValueError as exc:
        raise AdapterError("BAD_TIMESTAMP", "时间戳无法解析：%r" % value, {"value": str(value)}) from exc
    if dt.tzinfo is None:
        raise AdapterError(
            "NAIVE_TIMESTAMP",
            "时间戳缺少时区，拒绝猜测（契约要求 Asia/Shanghai）：%r" % value,
            {"value": str(value)},
        )
    return dt.astimezone(_dt.timezone(_dt.timedelta(hours=8))).isoformat()


def _live(row: dict) -> bool:
    """软删除过滤：deleted_at 非空即视为不存在。"""
    return not row.get("deleted_at")


def _minutes_to_hm(m: int) -> str:
    return "%02d:%02d" % (m // 60, m % 60)


# ---------------------------------------------------------------- 周次展开


def week_index(day: _dt.date, semester_start: _dt.date) -> int:
    """学期第几周（1 基）。semester_start 必须是第 1 周的周一。"""
    if semester_start.weekday() != 0:
        raise AdapterError(
            "SEMESTER_ANCHOR_NOT_MONDAY",
            "semester_start 必须是第 1 周的周一，收到 %s（周%d）"
            % (semester_start.isoformat(), semester_start.weekday() + 1),
            {"semester_start": semester_start.isoformat(), "weekday": semester_start.weekday() + 1},
        )
    delta = (day - semester_start).days
    return delta // 7 + 1


def rule_week_numbers(rule: dict, max_week: int) -> list[int]:
    """把 week_rule_type 展开成「周次列表」，上界为 max_week。"""
    kind = normalize_week_rule_type(rule.get("week_rule_type"))
    start = int(rule.get("start_week") or 1)
    end = rule.get("end_week")
    end = int(end) if end else max_week
    end = min(end, max_week)
    if end < start:
        return []

    if kind == "every_week":
        return list(range(start, end + 1))
    if kind == "odd_weeks":
        return [w for w in range(start, end + 1) if w % 2 == 1]
    if kind == "even_weeks":
        return [w for w in range(start, end + 1) if w % 2 == 0]
    if kind == "every_n_weeks":
        interval = rule.get("interval_weeks")
        if not interval or int(interval) <= 0:
            raise AdapterError(
                "MISSING_INTERVAL_WEEKS",
                "every_n_weeks 必须给 interval_weeks",
                {"rule_id": _row_id(rule, "rule_id", "id")},
            )
        n = int(interval)
        return [w for w in range(start, end + 1) if (w - start) % n == 0]
    # custom
    #
    # 以 `week_numbers` 为准，`start_week/end_week` **不参与**裁剪。
    #
    # 依据 M0 2026-11-10T11:25Z 的三处数据修正（M3 20:54 转述并确认）：
    #   「大学物理周五正确第 4–18 周（原 start_week=2/end_week=2 为人工录入错误）」
    # ⇒ 修正动作本身就是**把 start/end 对齐到 week_numbers**，
    #   说明 week_numbers 是真值来源、start/end 是可能录错的字段。
    #
    # 此前实现是取交集（`start <= w <= end`），后果：
    #   边界 2-2 / 列表 4..18 → 交集为空 → **整学期 0 条**，
    #   与 M0 认定的「正确第 4–18 周」正好相反。
    # 2026-11-10 20:5x 实测：改成以 week_numbers 为准后，
    #   该规则 0 周 → 15 周，第 11 周 18 条 → 19 条，全学期 321 → 336 条。
    #
    # 两字段不一致仍要**告警**（WEEK_NUMBERS_CONFLICT），只是不再据此裁剪。
    raw = rule.get("week_numbers") or []
    if not isinstance(raw, list) or not raw:
        raise AdapterError(
            "MISSING_WEEK_NUMBERS",
            "custom 必须给 week_numbers 数组",
            {"rule_id": _row_id(rule, "rule_id", "id")},
        )
    # 仍受学期上界约束（max_week 来自学期 total_weeks / 窗口），否则会展开到学期外
    return sorted({int(w) for w in raw if 1 <= int(w) <= max_week})


def expand_course_events(
    courses: list[dict],
    rules: list[dict],
    *,
    semester_start: _dt.date | None,
    window: tuple[_dt.date, _dt.date] | None,
) -> tuple[list[dict], list[dict]]:
    """课程规则 → 具体日期的固定事件。返回 (events, blocked)。"""
    events: list[dict] = []
    blocked: list[dict] = []

    live_courses = {_row_id(c, "course_id", "id"): c for c in courses if _live(c) and c.get("status", "active") == "active"}

    for rule in rules:
        if not _live(rule):
            continue
        cid = rule.get("course_id")
        if cid not in live_courses:
            blocked.append({
                "kind": "course_rule",
                "id": _row_id(rule, "rule_id", "id"),
                "code": "ORPHAN_RULE",
                "reason": "course 不存在、已删除或非 active",
            })
            continue
        if semester_start is None:
            blocked.append({
                "kind": "course_rule",
                "id": _row_id(rule, "rule_id", "id"),
                "code": "MISSING_SEMESTER_ANCHOR",
                # 2026-11-10 更正：`public.semesters` 表是存在的
                # （202609100001_stage_14_schema_alignment.sql L49）：
                #   first_week_start_date date not null, total_weeks int not null,
                #   is_current boolean，且有 semesters_one_current_per_user 唯一索引。
                # 此前写成「schema 无学期起止日」是只读了 phase_1 / student_day 两个迁移、
                # 漏读 stage_14 对齐迁移导致的误判（M0 2026-11-10 02:04Z 指出）。
                # 所以缺锚点只可能是「读取链路没把 semesters 取过来」或「云端当前学期缺失」，
                # 不是设计缺失；这里仍然 fail-closed，但原因要说对。
                "reason": "未拿到学期锚点：要么读取层没把 semesters 行交过来，"
                          "要么云端没有 is_current 的学期记录。"
                          "schema 有 public.semesters.first_week_start_date，"
                          "缺它时不猜、不写死，无法把 start_week/end_week 展开成具体日期",
            })
            continue
        if window is None:
            blocked.append({
                "kind": "course_rule",
                "id": _row_id(rule, "rule_id", "id"),
                "code": "MISSING_WINDOW",
                "reason": "未给 date_range，无法界定展开上界",
            })
            continue

        w_start, w_end = window
        max_week = max(week_index(w_end, semester_start), 1)
        weeks = rule_week_numbers(rule, max_week)
        weekday = int(rule["weekday"])
        start_min = _minute(rule, "start_minute", "starts_at_minute")
        end_min = _minute(rule, "end_minute", "ends_at_minute")
        if end_min <= start_min:
            raise AdapterError(
                "BAD_MINUTE_RANGE",
                "ends_at_minute 必须大于 starts_at_minute",
                {"rule_id": rule.get("id"), "start": start_min, "end": end_min},
            )

        for wk in weeks:
            day = semester_start + _dt.timedelta(days=7 * (wk - 1) + (weekday - 1))
            if not (w_start <= day <= w_end):
                continue
            events.append({
                "event_id": "ev_c_%s_r_%s_%s" % (cid, _row_id(rule, "rule_id", "id"), day.isoformat()),
                "event_type": "course",
                "source_id": cid,
                "title": live_courses[cid].get("name"),
                "date": day.isoformat(),
                "start_minute": start_min,
                "end_minute": end_min,
                "start": "%sT%s:00+08:00" % (day.isoformat(), _minutes_to_hm(start_min)),
                "end": "%sT%s:00+08:00" % (day.isoformat(), _minutes_to_hm(end_min)),
                "fixed": True,
                "applied_override_id": None,
            })

    events.sort(key=lambda e: (e["date"], e["start_minute"], e["event_id"]))
    return events, blocked


def apply_course_overrides(events: list[dict], overrides: list[dict]) -> tuple[list[dict], list[dict]]:
    """单日例外作用于课程实例：skip 移除、courseChange/reschedule 改时间。"""
    out = {e["event_id"]: dict(e) for e in events}
    notes: list[dict] = []

    for ov in overrides:
        if not _live(ov) or normalize_item_type(ov.get("item_type")) != "course":
            continue
        action = ov.get("action")
        if action not in OVERRIDE_ACTIONS:
            raise AdapterError("UNKNOWN_OVERRIDE_ACTION", "未知 action：%r" % action, {"value": action})
        day = _d(ov.get("local_date")).isoformat()
        hit = [k for k, e in out.items() if e["source_id"] == ov.get("item_id") and e["date"] == day]
        if not hit:
            notes.append({"code": "OVERRIDE_NO_TARGET", "override_id": _row_id(ov, "override_id", "id"), "date": day})
            continue
        if action == "skip":
            for k in hit:
                out.pop(k, None)
        elif action in ("courseChange", "reschedule"):
            s, e_ = ov.get("planned_start_minute"), ov.get("planned_end_minute")
            if s is None or e_ is None or int(e_) <= int(s):
                raise AdapterError(
                    "BAD_OVERRIDE_RANGE",
                    "courseChange/reschedule 必须给合法的 planned_start/end_minute",
                    {"override_id": _row_id(ov, "override_id", "id")},
                )
            for k in hit:
                out[k]["start_minute"] = int(s)
                out[k]["end_minute"] = int(e_)
                out[k]["start"] = "%sT%s:00+08:00" % (day, _minutes_to_hm(int(s)))
                out[k]["end"] = "%sT%s:00+08:00" % (day, _minutes_to_hm(int(e_)))
                out[k]["applied_override_id"] = _row_id(ov, "override_id", "id")

    return sorted(out.values(), key=lambda e: (e["date"], e["start_minute"], e["event_id"])), notes


# ---------------------------------------------------------------- 任务转换


def _rule_sig(rows: list[dict]) -> list[tuple]:
    """规则集合的规范化指纹：只比语义字段，用于检测「内嵌 vs 显式传参」两源是否一致。"""
    out = []
    for r in rows:
        out.append((
            str(_row_id(r, "rule_id", "id")), str(r.get("course_id")), int(r.get("weekday") or 0),
            normalize_week_rule_type(r.get("week_rule_type")),
            int(r.get("start_week") or 1), r.get("end_week"),
            r.get("interval_weeks"), tuple(r.get("week_numbers") or []),
            _minute(r, "start_minute", "starts_at_minute"),
            _minute(r, "end_minute", "ends_at_minute"),
        ))
    return sorted(out)


def expand_course_rules(
    courses: list[dict],
    rules: list[dict] | None = None,
    semesters: list[dict] | None = None,
    templates: list[dict] | None = None,
    overrides: list[dict] | None = None,
    *,
    window: tuple[_dt.date, _dt.date] | None = None,
    semester_start: _dt.date | None = None,
) -> tuple[list[dict], list[dict]]:
    """契约 v2 唯一入口：课程周次规则 → 具体日期的固定事件（叠加单日例外）。

    参数
        courses      契约 `courses[]`；若某行内嵌 `rules[]`，本函数直接取用。
        rules        可选。显式给出则与内嵌源交叉校验：不一致 → RULES_SOURCE_CONFLICT。
        semesters    契约 `semesters[]`，用 `first_week_start_date` 提供学期锚点。
        templates    本轮不参与展开（契约 v2 解码范围未见作息模板字段）；传了只记 blocked。
        overrides    `daily_item_overrides[]`，作用于已展开的课程实例。
        window       (起, 止) 日期闭区间；缺失 → 全部进 blocked/MISSING_WINDOW。
        semester_start  显式锚点，优先级最高（测试与 fixture 用）。

    返回 (events, blocked)。**不返回裸 events**：缺锚点/缺窗口/孤立规则/未知枚举都必须
    有可上报出口，否则 fail-closed 会退化成静默丢弃。

    时区：`start`/`end` 以 +08:00 固定偏移输出；date-only 输入不加 8 小时，只锚到本地日历日。
    """
    courses = list(courses or [])
    semesters = list(semesters or [])
    overrides = list(overrides or [])
    blocked: list[dict] = []

    course_by_id = {}
    for c in courses:
        course_by_id[_row_id(c, "course_id", "id")] = c

    embedded: list[dict] = []
    for c in courses:
        for r in (c.get("rules") or []):
            row = dict(r)
            row.setdefault("course_id", _row_id(c, "course_id", "id"))
            embedded.append(row)

    if rules is None:
        rule_rows = embedded
    else:
        rule_rows = list(rules)
        if embedded and _rule_sig(rule_rows) != _rule_sig(embedded):
            raise AdapterError(
                "RULES_SOURCE_CONFLICT",
                "courses[].rules[] 与显式 rules 参数不一致，拒绝任取其一",
                {"embedded": len(embedded), "explicit": len(rule_rows)},
            )

    if templates:
        blocked.append({
            "kind": "templates", "code": "TEMPLATES_UNSUPPORTED",
            "reason": "契约 v2 解码范围未见作息模板字段，本轮不从模板展开，避免假造",
        })

    anchors: dict = {}
    anchors_by_name: dict = {}
    for sm in semesters:
        sid = _row_id(sm, "semester_id", "id")
        anchor = _d(sm.get("first_week_start_date"))
        if anchor is None:
            continue
        if sid:
            anchors[sid] = anchor
        # M1 真样本的课程行用 `semester`（学期**名**，如 "S1"）而非 `semester_id`
        # （见 docs/evidence/realread-*.json）；这里同时按名建索引。
        # 不建的话 21 条规则会全进 MISSING_SEMESTER_ANCHOR —— 而 adapt() 走的是
        # resolved_anchor 回退路径，两者对同一份数据结论不同，是最难查的一类分叉。
        name = sm.get("name")
        if name:
            anchors_by_name[name] = anchor

    by_anchor: dict = {}
    orphan: list[dict] = []
    for r in rule_rows:
        course = course_by_id.get(r.get("course_id"))
        anchor = semester_start
        if anchor is None and course is not None:
            # 先按 id，再按名；两者都没有才回退到「当前学期」（老数据没有学期字段）
            key_id = course.get("semester_id")
            key_name = course.get("semester")
            if key_id and key_id in anchors:
                anchor = anchors[key_id]
            elif key_name and key_name in anchors_by_name:
                anchor = anchors_by_name[key_name]
        if anchor is None:
            orphan.append(r)
        else:
            by_anchor.setdefault(anchor, []).append(r)

    events: list[dict] = []
    for anchor, rows in by_anchor.items():
        ev, bl = expand_course_events(courses, rows, semester_start=anchor, window=window)
        events.extend(ev)
        blocked.extend(bl)
    if orphan:
        # 复用同一实现产出 blocked，避免两处措辞漂移
        _, bl = expand_course_events(courses, orphan, semester_start=None, window=window)
        blocked.extend(bl)

    if overrides:
        events, ov_notes = apply_course_overrides(events, overrides)
        blocked.extend(ov_notes)

    events.sort(key=lambda e: (e["date"], e["start_minute"], e["event_id"]))
    return events, blocked


def _wire_deadline(dl) -> tuple[dict | None, list[dict]]:
    """M1 内联形状的 `deadline` 已是契约形状，只需校验，不再从 due_date/due_at 推。

    契约 §3.1：`{kind: none}` / `{kind: date_only, date}` / `{kind: exact, at}`。
    认不出的 kind 一律不猜，报 UNKNOWN_DEADLINE_KIND 并降级为 None。
    """
    if not isinstance(dl, dict):
        return None, []
    kind = dl.get("kind")
    if kind in (None, "none"):
        return None, []
    if kind == "date_only" and dl.get("date"):
        return {"kind": "date_only", "date": _d(dl["date"]).isoformat()}, []
    if kind == "exact" and (dl.get("at") or dl.get("value")):
        return {"kind": "exact", "at": _iso_dt(dl.get("at") or dl.get("value"))}, []
    return None, [{"code": "UNKNOWN_DEADLINE_KIND", "detail":
                   "deadline.kind=%r 无法映射到契约形状，按无截止处理、不猜" % kind}]


def _wire_recurrence(rec) -> dict | None:
    """M1 内联形状的 `recurrence`：`{preset, weekdays, starts_on, ends_on, ...}`。

    与库形状的差别只有一处：用 `preset`（daily/weekly/...）而不是 `schedule_type`。
    其余语义一致，转成 `_recurrence()` 的输出形状，下游 `due_on()` 才认得。
    """
    if not isinstance(rec, dict) or not rec:
        return None
    preset = rec.get("preset")
    # preset 与库里的 schedule_type 同一套词表；custom 也走 weekdays
    mapped = {
        "daily": "daily",
        "weekdays": "weekdays",
        "weekends": "weekends",
        "weekly": "custom",
        "custom": "custom",
    }.get(str(preset).lower() if preset else "", None)
    if mapped is None:
        raise AdapterError("UNKNOWN_SCHEDULE_TYPE",
                           "recurrence.preset 无法映射：%r" % (preset,),
                           {"value": preset})
    weekdays = list(rec.get("weekdays") or [])
    if mapped == "daily":
        weekdays = [1, 2, 3, 4, 5, 6, 7]
    elif mapped == "weekends":
        weekdays = [6, 7]
    elif mapped == "weekdays":
        weekdays = weekdays or [1, 2, 3, 4, 5]
    if any(not (1 <= int(w) <= 7) for w in weekdays):
        raise AdapterError("BAD_WEEKDAY", "weekdays 必须在 1–7", {"weekdays": weekdays})
    return {
        "schedule_type": mapped,
        "weekdays": sorted({int(w) for w in weekdays}),
        "starts_on": _d(rec.get("starts_on")).isoformat() if rec.get("starts_on") else None,
        "ends_on": _d(rec.get("ends_on")).isoformat() if rec.get("ends_on") else None,
    }


def _task_deadline(one_time: dict | None) -> tuple[dict | None, list[dict]]:
    if not one_time:
        return None, []
    due_date, due_at = one_time.get("due_date"), one_time.get("due_at")
    if due_date and due_at:
        raise AdapterError(
            "DUE_SHAPE_CONFLICT",
            "due_date 与 due_at 互斥（DB 约束 num_nonnulls(due_date, due_at) <= 1）",
            {"task_id": one_time.get("task_id")},
        )
    if due_at:
        # 契约 §3.1 用 `at`（date_only 用 `date`）；此前写成 `value`，
        # 引擎严格解码时 `demands[i].deadline.date` 为空 → INVALID_ARGUMENT。
        return {"kind": "exact", "at": _iso_dt(due_at)}, []
    if due_date:
        return {"kind": "date_only", "date": _d(due_date).isoformat()}, []
    return None, [{"code": "NO_DEADLINE", "task_id": one_time.get("task_id")}]


def _recurrence(sched: dict | None) -> dict | None:
    if not sched:
        return None
    st = sched.get("schedule_type")
    if st not in SCHEDULE_TYPES:
        raise AdapterError("UNKNOWN_SCHEDULE_TYPE", "未知 schedule_type：%r" % st, {"value": st})
    weekdays = list(sched.get("weekdays") or [])
    if st == "daily":
        weekdays = [1, 2, 3, 4, 5, 6, 7]
    elif st == "weekends":
        weekdays = [6, 7]
    elif st == "weekdays":
        weekdays = weekdays or [1, 2, 3, 4, 5]
    if any(not (1 <= int(w) <= 7) for w in weekdays):
        raise AdapterError("BAD_WEEKDAY", "weekdays 必须在 1–7", {"weekdays": weekdays})
    return {
        "schedule_type": st,
        "weekdays": sorted({int(w) for w in weekdays}),
        "starts_on": _d(sched.get("starts_on")).isoformat(),
        "ends_on": _d(sched.get("ends_on")).isoformat() if sched.get("ends_on") else None,
    }


# ---------------------------------------------------------------- 窗口语义
#
# M0 2026-11-10T11:57:19Z【裁定1：窗口口径选乙，逾期必须单列】五条：
#   1. date_range 必须实际参与筛选，不能只在 data_window 回显；
#   2. 逾期任务必须单列 —— 不得被引擎误排进未来日期，也不得让前端误以为
#      这些任务的截止日期属于查询窗口；
#   3. 一次性任务按「有效截止/计划日期」判，周期任务按「规则与窗口的交集」判；
#   4. 未设日期的 active 任务如何归类必须明确，不得无依据丢弃、也不得套用时间；
#   5. 「账号全量基线核对」与「窗口查询输出」是两个不同测试概念。
#
# 为什么必须由本层自己筛：M3 2026-11-10T11:57:29Z 已在代码层确认读取层
# `date_range` **不生效**（real_read.py head db5cb581：L347 传参、L354 只过滤
# `deleted_at=is.null` 与 `status=in.(active)`、start/end 只在 L394/L434 回显）
# ⇒ 「拿到的任务」全集，不是「窗口内的任务」。在新契约发布前不得假定已修复。

TASK_BUCKETS = ("in_window", "overdue", "out_of_window", "undated", "unclassified")

# 各桶的原因码必须能直接进用户可见文案：说清「为什么这天没有它」。
BUCKET_REASONS = (
    "IN_WINDOW",
    "PLANNED_BEFORE_WINDOW_RESCHEDULED",  # 计划日已过、截止未过 → 待重排，仍可排
    "OVERDUE_BEFORE_WINDOW",          # 截止已过 → 单列，永不进未来排程
    "DEADLINE_AFTER_WINDOW",          # 截止在窗口之后 → 本窗口不排
    "PLANNED_DATE_AFTER_WINDOW",      # 计划日在窗口之后
    "AVAILABLE_FROM_AFTER_WINDOW",    # 最早可开始日晚于窗口末
    "RECURRENCE_STARTS_AFTER_WINDOW",  # 周期规则在窗口后才开始
    "RECURRENCE_ENDED_BEFORE_WINDOW",  # 周期规则在窗口前已结束
    "NO_OCCURRENCE_IN_WINDOW",        # 规则活着，但窗口里没有它该出现的那天
    "NO_DATE_AT_ALL",                 # 一次性任务：无截止、无计划日
    "MISSING_SCHEDULE_ROW",           # 周期任务：schedules 缺行，不知哪天做
    "NO_WINDOW",                      # 未给窗口（全量基线核对模式，不分类）
)


def _task_effective_dates(t: dict) -> dict:
    """把三个日期概念拆开，不许揉成一个。

    `deadline`  —— **逾期判定的唯一依据**。截止就是截止，过了不能排未来。
    `planned`   —— 用户说「我打算这天做」。只用于窗口归属，不用于逾期判定。
    `available` —— 最早可开始日。既不是截止也不是归属日。

    `deadline.at` 在 `_task_deadline` 里已归一成 +08:00，故这里截前 10 位就是本地日。
    """
    dl = t.get("deadline") or {}
    deadline = None
    if dl.get("kind") == "exact" and dl.get("at"):
        deadline = _d(dl["at"])
    elif dl.get("kind") == "date_only" and dl.get("date"):
        deadline = _d(dl["date"])
    return {
        "deadline": deadline,
        "planned": _d(t.get("planned_date")),
        "available": _d(t.get("available_from")),
    }


def _window_occurrences(rec: dict | None, w0: _dt.date, w1: _dt.date) -> list[str]:
    """周期规则与窗口的交集（逐日算，窗口上限 31 天，不做数学化简）。"""
    if not rec:
        return []
    days = []
    day = w0
    while day <= w1:
        ok = day.isoweekday() in set(rec.get("weekdays") or [])
        if rec.get("starts_on") and day < _d(rec["starts_on"]):
            ok = False
        if rec.get("ends_on") and day > _d(rec["ends_on"]):
            ok = False
        if ok:
            days.append(day.isoformat())
        day += _dt.timedelta(days=1)
    return days


def classify_task_window(task: dict, window, now=None) -> dict:
    """判定单个任务相对查询窗口的归属。纯函数，无 I/O。

    返回 `bucket` / `reason_code` / `detail` / `occurrences`（周期任务在窗口内的日子）。

    判定顺序是**刻意**的：先判逾期，再判窗口归属。反过来的话，
    「计划日 11-03、截止 11-20」这种会被算成"窗口外"而不是"计划日已过"，
    文案会指向错误原因（用户会去改截止日期，而该改的是计划日）。
    """
    w0, w1 = window
    d = _task_effective_dates(task)
    # 逾期基准：给了 now 就用 now 的本地日；没给退回窗口起点。
    # 退回值必须写在 detail 里，否则「以哪天为今天」这件事又变成隐式假设。
    ref = _d(now) or w0
    ref_src = "now" if _d(now) else "window_start"

    if task.get("kind") == "one_time":
        dl = d["deadline"]
        # 逾期判据只有一条：**截止早于基准日**。
        # 不加「且早于窗口起点」—— 那样「截止 11-12、今天 11-14」会被判成正常，
        # 而它同样已经过期，排进 11-13~11-15 就是「排在截止之后」。
        if dl is not None and dl < ref:
            where = ("早于窗口起点 %s" % w0.isoformat() if dl < w0
                     else "在窗口内但已过基准日 %s" % ref.isoformat())
            return {"bucket": "overdue", "reason_code": "OVERDUE_BEFORE_WINDOW",
                    "deadline_date": dl.isoformat(),
                    "detail": ("截止 %s %s（逾期基准=%s 的 %s）："
                               "该任务已逾期，单列不排程；截止日期**不属于**本查询窗口"
                               % (dl.isoformat(), where, ref.isoformat(), ref_src)),
                    "occurrences": []}
        avail = d["available"]
        if avail is not None and avail > w1:
            return {"bucket": "out_of_window", "reason_code": "AVAILABLE_FROM_AFTER_WINDOW",
                    "detail": "最早可开始日 %s 晚于窗口末 %s，本窗口不可排"
                              % (avail.isoformat(), w1.isoformat()),
                    "occurrences": []}
        if dl is None and d["planned"] is None:
            return {"bucket": "undated", "reason_code": "NO_DATE_AT_ALL",
                    "detail": ("active 的一次性任务既无截止也无计划日："
                               "不得无依据丢弃、也不得套用时间；需向用户追问一个日期"),
                    "occurrences": []}
        anchor = d["planned"] or dl
        if anchor > w1:
            code = "PLANNED_DATE_AFTER_WINDOW" if d["planned"] else "DEADLINE_AFTER_WINDOW"
            return {"bucket": "out_of_window", "reason_code": code,
                    "detail": "有效日期 %s 晚于窗口末 %s，本窗口不排（不是逾期）"
                              % (anchor.isoformat(), w1.isoformat()),
                    "occurrences": []}
        if anchor < w0 and d["planned"] is not None:
            # 计划日已过、截止未过 —— 这是「待重排」，**不是**逾期，也不该丢。
            # 仍进 demands（截止还允许做），但必须带上这条说明：
            # 否则用户看到「这周怎么有它」或「原来那天怎么没做」都无从解释。
            return {"bucket": "in_window", "reason_code": "PLANNED_BEFORE_WINDOW_RESCHEDULED",
                    "deadline_date": dl.isoformat() if dl else None,
                    "detail": ("计划日 %s 已早于窗口起点 %s，但截止 %s 未过："
                               "按待重排处理，进本窗口排程"
                               % (anchor.isoformat(), w0.isoformat(),
                                  dl.isoformat() if dl else "（无）")),
                    # ---- 口径分歧登记（**不改行为**，只让两个数可审计）----
                    # M1 的 real_read._classify_task（053b9812 L392-394）是
                    # 「截止日优先判，没有截止日再拿计划日判」⇒ 本形状（无截止、计划日已过）
                    # 会被它判成 overdue。我判 in_window。
                    # 后果：同一份数据我会多 1 条可排（实测 2/3/0/0 vs 1/4/0/0）。
                    # 2026-11-10 21:02 我已在邮件里接受「按代码口径」，
                    # 但 M0 17:20Z 已把此类语义问题**冻结到周四答辩之后**，
                    # 故此处只登记、不改归属：改了会直接改变排程行为（T5 不再进块），
                    # 属冻结期内不应做的变更。
                    "semantics_dispute": {
                        "code_semantics": "overdue",
                        "local_semantics": "in_window",
                        "delta": "+1 条可排（本层多排一条）",
                        "status": "accepted_by_m2_pending_code_change",
                        "frozen_until": "周四答辩后（M0 20:47 +08 冻结同类口径争议）",
                    },
                    "occurrences": [anchor.isoformat()]}
        return {"bucket": "in_window", "reason_code": "IN_WINDOW",
                "detail": "有效日期 %s 落在窗口内" % anchor.isoformat(),
                "occurrences": [(d["planned"] or dl).isoformat()]}

    # ---- 周期任务：判「规则与窗口的交集」----
    occ = _window_occurrences(task.get("recurrence"), w0, w1)
    if task.get("recurrence") is None:
        # F-A 第三态保留：缺规则**不摘**、也不算「不该出现」，而是显式要求追问。
        # 但既然不知道它该哪天做，就不能塞进 demands —— 塞进去等于替用户决定日期。
        return {"bucket": "undated", "reason_code": "MISSING_SCHEDULE_ROW",
                "detail": "周期任务缺 task_schedules 行：无 weekdays 可依，需追问，不套用时间",
                "occurrences": []}
    rec = task["recurrence"]
    if rec.get("ends_on") and _d(rec["ends_on"]) < w0:
        return {"bucket": "out_of_window", "reason_code": "RECURRENCE_ENDED_BEFORE_WINDOW",
                "detail": "周期规则已于 %s 结束，早于窗口起点 %s"
                          % (rec["ends_on"], w0.isoformat()),
                "occurrences": []}
    if rec.get("starts_on") and _d(rec["starts_on"]) > w1:
        return {"bucket": "out_of_window", "reason_code": "RECURRENCE_STARTS_AFTER_WINDOW",
                "detail": "周期规则自 %s 起，晚于窗口末 %s"
                          % (rec["starts_on"], w1.isoformat()),
                "occurrences": []}
    if not occ:
        return {"bucket": "out_of_window", "reason_code": "NO_OCCURRENCE_IN_WINDOW",
                "detail": ("规则有效，但窗口 %s~%s 内没有它的星期 %s；"
                           "这是「本窗口不该出现」，不是逾期"
                           % (w0.isoformat(), w1.isoformat(), rec.get("weekdays"))),
                "occurrences": []}
    return {"bucket": "in_window", "reason_code": "IN_WINDOW",
            "detail": "窗口内有 %d 次：%s" % (len(occ), occ),
            "occurrences": occ}


def resolve_semester_anchor(
    semesters: list[dict] | None,
    explicit: _dt.date | None = None,
) -> tuple[_dt.date | None, list[dict]]:
    """取学期锚点。返回 (anchor, notes)；notes 里是可上报的失败原因。

    优先级：显式入参 > `semesters[]` 里 `is_current and deleted_at is null` 的行。

    依据真实 DDL（202609100001_stage_14_schema_alignment.sql L49）：
    `public.semesters(first_week_start_date date not null, total_weeks int not null,
    is_current boolean)`，并有 `semesters_one_current_per_user` 唯一索引保证
    每个用户至多一条当前学期。所以「多解」在库里不该出现，出现就说明读取层串了用户
    —— 这种情况必须报 MULTIPLE_CURRENT_SEMESTERS，不任取其一。
    """
    if explicit is not None:
        return explicit, []

    rows = [r for r in (semesters or []) if _live(r)]
    current = [r for r in rows if r.get("is_current") is True]
    if not current:
        return None, [{
            "kind": "semesters",
            "code": "MISSING_SEMESTER_ANCHOR",
            "reason": "semesters[] 里没有 is_current 的学期行；"
                      "schema 有 first_week_start_date，缺它时不猜、不写死",
            "semesters_seen": len(rows),
        }]
    if len(current) > 1:
        return None, [{
            "kind": "semesters",
            "code": "MULTIPLE_CURRENT_SEMESTERS",
            "reason": "多条 is_current 学期行，拒绝任取其一",
            "ids": [_row_id(r, "semester_id", "id") for r in current],
        }]

    row = current[0]
    anchor = _d(row.get("first_week_start_date"))
    if anchor is None:
        return None, [{
            "kind": "semesters",
            "code": "MISSING_SEMESTER_ANCHOR",
            "reason": "当前学期行缺 first_week_start_date",
            "semester_id": _row_id(row, "semester_id", "id"),
        }]
    return anchor, []


def adapt(
    payload: dict,
    *,
    window: tuple[str, str] | None = None,
    semester_start: str | None = None,
    semesters: list[dict] | None = None,
    now: str | None = None,
) -> dict:
    """把 Supabase 行集合转成 Agent 输入结构。

    `semesters` 传入真实 `public.semesters` 行时，本函数自己取 is_current 那条的
    `first_week_start_date` 当锚点（M0 2026-11-10 02:04Z：学期锚点已存在，
    缺的是读取/映射链路）。`semester_start` 显式给出时优先级最高。
    """
    # 键名别名：M1 的 `get_calendar_events` 用 `daily_overrides`，
    # 库里叫 `daily_item_overrides`；规则表接口可能叫 `course_schedule_rules`。
    # 两种写法都收，避免因为一个键名对不上就整批丢数据（静默空结果最危险）。
    if payload.get("daily_overrides") and not payload.get("overrides"):
        payload = dict(payload, overrides=payload["daily_overrides"])
    if payload.get("course_schedule_rules") and not payload.get("course_rules"):
        payload = dict(payload, course_rules=payload["course_schedule_rules"])
    # M1 2026-11-10 脱敏样本（docs/evidence/sample-real-data-2026-11-10.redacted.json）
    # 用顶层 `rules`。这份是 M0 指定的交接格式，必须认——否则 21 条规则全进 MISSING，
    # 展开出 0 条固定事件，而流水线看起来只是「这周没课」。
    if payload.get("rules") and not payload.get("course_rules"):
        payload = dict(payload, course_rules=payload["rules"])

    # ---- 形状三：规则内嵌在 courses[] 里（2026-11-10 真机原始响应）----
    #
    # M3 20:36 指出真样本还有一份 `realread-2026-11-10T11-07Z.redacted.json`（17,421 B），
    # 是**未经二次加工的原始响应**，`get_calendar_events` 的 data 里
    # **没有顶层 rules**，规则挂在每门课的 `rules[]` 上。
    #
    # `expand_course_rules()` 本来就支持内嵌（见其 docstring 与 L387），
    # 但 `adapt()` 只读顶层键、绕过了那个能力 —— 实测结果是
    # **tasks=0 / fixed_events=0 / blocked=0，完全静默**。
    # 比「报一堆 blocked」更危险：看着像「这个人这周没课」。
    #
    # 这里把内嵌规则扁平化到顶层，与显式传参走同一条后续路径。
    # 只在「顶层没有规则」时做，避免覆盖显式来源；两源共存时仍由
    # expand_course_rules 的 RULES_SOURCE_CONFLICT 交叉校验。
    if not payload.get("course_rules"):
        _nested = []
        for _c in payload.get("courses") or []:
            for _r in (_c.get("rules") or []):
                # 课程行上的 semester_id 若缺失，用 semester（学期名）补不了，
                # 但规则行带上 course_id 就够分组用；这里只补缺不覆盖。
                if _r.get("course_id") is None and _c.get("course_id") is not None:
                    _r = dict(_r, course_id=_c.get("course_id"))
                _nested.append(_r)
        if _nested:
            payload = dict(payload, course_rules=_nested)

    tasks_rows = payload.get("tasks") or []
    lt = {r["task_id"]: r for r in (payload.get("long_term") or []) if _live(r)}
    sched = {}
    for r in payload.get("schedules") or []:
        if _live(r):
            sched[r["task_id"]] = r
    ot = {r["task_id"]: r for r in (payload.get("one_time") or []) if _live(r)}

    tasks_out: list[dict] = []
    warnings: list[dict] = []
    blocked: list[dict] = []

    for row in tasks_rows:
        if not _live(row):
            continue
        if row.get("status", "active") != "active":
            continue
        # 两种形状都收：库行用 id/type，M1 读取层输出用 task_id/kind。
        tid = row.get("task_id") or row.get("id")
        if not tid:
            raise AdapterError("MISSING_TASK_ID", "tasks 行既无 task_id 也无 id",
                               {"row_keys": sorted(row)})
        raw_kind = row.get("kind") or row.get("type")
        if raw_kind == "long_term":
            kind = "recurring"
        elif raw_kind in ("recurring", "one_time"):
            kind = raw_kind
        else:
            raise AdapterError("UNKNOWN_TASK_KIND", "无法判定任务类型：%r" % raw_kind,
                               {"task_id": tid, "value": raw_kind})

        duration = None
        # ---- 形状二：M1 读取层的「内联任务」（2026-11-10 脱敏样本）----
        #
        # 那份样本的 task 行自带 `duration_target_seconds` / `execution_mode` /
        # `deadline{kind}` / `recurrence{preset,...}`，**没有 long_term / one_time /
        # schedules 三张扩展表**。原实现只认扩展表，于是 5 条任务全被
        # `MISSING_EXT_ROW` 拦掉（实测 tasks=0 / blocked=5），
        # 而这与「真实用户没有任务」在输出上长得一模一样 —— 又是静默降级。
        #
        # 判定只看一个特征：行里有没有 `execution_mode`。
        # 有它说明是读取层已归一的内联形状，直接消费、不再去找扩展行；
        # 没有它仍走库形状那条路，行为完全不变。
        inline = "execution_mode" in row

        if inline:
            secs = row.get("duration_target_seconds")
            if secs:
                duration = int(secs) // 60
            else:
                # execution_mode=untimed / 时长为 null：两种都**不猜**。
                # 这正是 M0 11:38:53Z 第 3 条要的口径。
                warnings.append({"code": "DURATION_MISSING", "task_id": tid,
                                 "detail": "execution_mode=%r、duration_target_seconds=%r；不猜时长"
                                           % (row.get("execution_mode"), secs)})
            deadline, notes = _wire_deadline(row.get("deadline"))
            warnings.extend(notes)
            tasks_out.append({
                "task_id": tid,
                "name": row.get("name"),
                "kind": kind,
                "duration_minutes": duration,
                "deadline": deadline,
                "recurrence": (_wire_recurrence(row.get("recurrence"))
                               if kind == "recurring" else None),
                "available_from": (_d(row.get("available_from")).isoformat()
                                   if row.get("available_from") else None),
                "planned_date": (_d(row.get("planned_date")).isoformat()
                                 if row.get("planned_date") else None),
            })
            continue

        if kind == "recurring":
            ext = lt.get(tid)
            if ext is None:
                blocked.append({"kind": "task", "id": tid, "code": "MISSING_EXT_ROW",
                                "reason": "long_term_tasks 无对应行"})
                continue
            if ext.get("check_mode") == "timer" and ext.get("target_duration_seconds"):
                duration = int(ext["target_duration_seconds"]) // 60
            else:
                warnings.append({"code": "DURATION_MISSING", "task_id": tid,
                                 "detail": "check_mode=simple，无 target_duration_seconds；不猜时长"})
        else:
            ext = ot.get(tid)
            if ext is None:
                blocked.append({"kind": "task", "id": tid, "code": "MISSING_EXT_ROW",
                                "reason": "one_time_reminders 无对应行"})
                continue
            warnings.append({"code": "DURATION_MISSING", "task_id": tid,
                             "detail": "one_time_reminders 全表无 duration 列（GAP-1）；不猜时长"})

        deadline, notes = _task_deadline(ot.get(tid) if kind == "one_time" else None)
        warnings.extend(notes)

        tasks_out.append({
            "task_id": tid,
            "name": row.get("name"),
            "kind": kind,
            "duration_minutes": duration,
            "deadline": deadline,
            "recurrence": _recurrence(sched.get(tid)) if kind == "recurring" else None,
            "available_from": (_d(ot[tid].get("available_from")).isoformat()
                               if kind == "one_time" and ot[tid].get("available_from") else None),
            "planned_date": (_d(ot[tid].get("planned_date")).isoformat()
                             if kind == "one_time" and ot[tid].get("planned_date") else None),
        })

    w = None
    if window:
        w = (_d(window[0]), _d(window[1]))
        if w[1] < w[0]:
            raise AdapterError("BAD_WINDOW", "window 结束早于开始", {"window": list(window)})
        if (w[1] - w[0]).days + 1 > 31:
            raise AdapterError("WINDOW_TOO_LONG", "窗口上限 31 天", {"days": (w[1] - w[0]).days + 1})

    # ---- 窗口归属分类（M0 2026-11-10T11:57:19Z 裁定1）----
    #
    # 关键设计：`tasks` 保持「全部 live+active」不变，分类只**附加**字段。
    # 理由：M0 第 5 条要求「账号全量基线核对」与「窗口查询输出」是两个概念。
    # 若把 `tasks` 直接筛成窗口内，全量基线就消失了（5 条基线被筛成 3 条，
    # 而这与「不得机械按 5/12 判 PASS」是同一类错误：数字对不上时无从分辨
    # 是「没读到」还是「读了但不在窗口」）。
    # 因此：
    #   tasks              = 全量（每项附 window_bucket / window_reason_code）
    #   demands            = 只有 in_window（**唯一允许喂引擎的列表**）
    #   overdue_tasks / out_of_window_tasks / undated_tasks = 三份单列，附原因与追问
    if w:
        for t in tasks_out:
            cls = classify_task_window(t, w, now)
            t["window_bucket"] = cls["bucket"]
            t["window_reason_code"] = cls["reason_code"]
            t["window_detail"] = cls["detail"]
            t["window_occurrences"] = cls.get("occurrences") or []
            # 口径分歧随结果一起走：只在有分歧的分支上有这个键（其它分支不设，保持干净）。
            if cls.get("semantics_dispute"):
                t["semantics_dispute"] = cls["semantics_dispute"]
        demands = [t for t in tasks_out if t["window_bucket"] == "in_window"]
        overdue_tasks = [t for t in tasks_out if t["window_bucket"] == "overdue"]
        out_of_window_tasks = [t for t in tasks_out if t["window_bucket"] == "out_of_window"]
        undated_tasks = [t for t in tasks_out if t["window_bucket"] == "undated"]
        query_mode = "window_query"
    else:
        for t in tasks_out:
            t["window_bucket"] = "unclassified"
            t["window_reason_code"] = "NO_WINDOW"
            t["window_detail"] = "未给窗口：全量基线核对模式，不做窗口语义判定"
            t["window_occurrences"] = []
        demands = list(tasks_out)
        overdue_tasks, out_of_window_tasks, undated_tasks = [], [], []
        query_mode = "baseline"

    resolved_anchor, anchor_notes = resolve_semester_anchor(
        semesters if semesters is not None else payload.get("semesters"),
        _d(semester_start),
    )
    blocked.extend(anchor_notes)

    # 按课程所属学期分组展开。
    #
    # 曾经是「一个锚点套全表」：只要拿到当前学期锚点，就把**所有** course_rules
    # 按它展开。后果是 semesters[] 里带着旧学期行时，旧学期的课会被摊进本周，
    # 而且 blocked 为空（看起来一切正常）。2026-11-10 第 94 轮值守实测到：
    # 窗口 11-09~11-12 产出了 11-10 08:00–09:40 的「旧学期课」。
    #
    # 现在的规则：
    #   - 课程行带 semester_id 且该学期在 semesters[] 里 → 用它自己的 first_week_start_date
    #   - 课程行没带 semester_id（旧数据）           → 用当前学期锚点
    #   - 带了 semester_id 但 semesters[] 里找不到   → fail-closed，逐条上报，不猜
    _sm_index = {}
    for sm in (semesters if semesters is not None else payload.get("semesters")) or []:
        if not _live(sm):
            continue
        sid = _row_id(sm, "semester_id", "id")
        anchor = _d(sm.get("first_week_start_date"))
        if sid and anchor is not None:
            _sm_index[sid] = anchor

    _course_by_id = {_row_id(c, "course_id", "id"): c
                     for c in (payload.get("courses") or [])}
    _groups: dict = {}
    _orphan_semester: list[dict] = []
    for r in payload.get("course_rules") or []:
        course = _course_by_id.get(r.get("course_id")) or {}
        sid = course.get("semester_id")
        if sid and sid not in _sm_index:
            _orphan_semester.append({
                "kind": "course_rule",
                "id": _row_id(r, "rule_id", "id"),
                "code": "SEMESTER_NOT_FOUND",
                "reason": "课程指向的 semester_id 不在 semesters[] 里，"
                          "无法确定学期起点；不猜、不套用当前学期",
                "semester_id": sid,
            })
            continue
        anchor = _sm_index.get(sid) if sid else resolved_anchor
        if anchor is None:
            anchor = resolved_anchor
        _groups.setdefault(anchor, []).append(r)

    blocked.extend(_orphan_semester)

    # ---- 规则层一致性检查：展开始终要选一个策略，但**策略本身必须可见** ----
    #
    # M0 2026-11-10T11:38:53Z：「M2 在正式排程时仍必须标明冲突、避免重复占位，
    # 不得悄悄选择错误字段或把冲突输出成正常课表」。
    # 真实数据里出现两种自相矛盾（见《给M0_真实课表数据》§三）：
    #   1. week_rule_type=custom 时，week_numbers 与 start_week/end_week 不一致；
    #   2. 同一课程同一 weekday+时段被拆成多条规则。
    # 本层不擅自合并、也不改数据，只把矛盾显式上报。
    _slot_index: dict = {}
    # 判断「整学期零展开」用的周次上界：取各学期 total_weeks 的最大值，缺则按窗口推。
    # 这个上界只影响 odd/even/everyWeek 这类无 end_week 的规则；custom 的周次由
    # 自己的 week_numbers 决定，与上界无关（r-20 在 18 周和 30 周下都是空集）。
    _max_week_cap = 0
    for _sm in (semesters if semesters is not None else payload.get("semesters")) or []:
        try:
            _max_week_cap = max(_max_week_cap, int(_sm.get("total_weeks") or 0))
        except (TypeError, ValueError):
            pass
    if w:
        for _sm in (semesters if semesters is not None else payload.get("semesters")) or []:
            _a = _d(_sm.get("first_week_start_date"))
            if _a is not None:
                _max_week_cap = max(_max_week_cap, week_index(w[1], _a))
    _max_week_cap = max(_max_week_cap, 1)

    for _r in (payload.get("course_rules") or []):
        if not _live(_r):
            continue
        _rid = _row_id(_r, "rule_id", "id")
        _cid = _r.get("course_id")
        _kind = normalize_week_rule_type(_r.get("week_rule_type"))
        _sw, _ew = _r.get("start_week"), _r.get("end_week")
        _wn = _r.get("week_numbers") or []

        if _kind == "custom" and isinstance(_wn, list) and _wn:
            _s = int(_sw or 1)
            _e = int(_ew) if _ew else None
            _ivs = sorted({int(w) for w in _wn})
            _kept = [w for w in _ivs if w >= _s and (_e is None or w <= _e)]
            _dropped = [w for w in _ivs if w not in set(_kept)]

            # 两侧都要查，只查「被截掉」会漏掉另一种矛盾：
            # 边界说从第 3 周开始，而列表从第 4 周起 —— 第 3 周到底有没有课，两字段打架。
            _conflicts = []
            if _dropped:
                # 2026-11-10 21:2x 更正：改成以 week_numbers 为准后**不再裁剪**，
                # 所以不能写「边界截掉了 N 周」——那会让读者以为本层真的丢了周。
                # 事实是「边界没覆盖到列表中这 N 周」，两者都还完整保留在原始字段里。
                _conflicts.append("边界未覆盖列表里的 %d 周（列表 %s…）"
                                  % (len(_dropped), _dropped[:5]))
            if _ivs and _s < _ivs[0]:
                _conflicts.append("start_week=%s 早于列表最小周 %d（第 %s–%d 周有无课两字段不一致）"
                                  % (_sw, _ivs[0], _sw, _ivs[0] - 1))
            if _e is not None and _ivs and _e > _ivs[-1]:
                _conflicts.append("end_week=%s 晚于列表最大周 %d" % (_ew, _ivs[-1]))
            if _conflicts:
                # 完全不相交 ⇒ 必须显式要人来定，不得静默按任一方算出个数字。
                # M3 2026-11-10T13:07Z 第五条：与 F24 同理，一声不响地变空比报错危险；
                # 而「边界与列表完全对不上」正是人工录入错误的指纹
                # （M0 11:25 修的那条 3110a420 就是这个形状：边界 2–2 / 列表 4–18）。
                _disjoint = not _kept
                _n_used = len(rule_week_numbers(_r, _max_week_cap))
                _tail = ""
                if _disjoint:
                    _tail = ("。**本规则两字段完全不相交**：按列表展开 %d 条、按边界展开 0 条，"
                             "两个相反结果，需人工确认取哪个字段后再用"
                             % _n_used)
                warnings.append({
                    "code": "WEEK_NUMBERS_CONFLICT",
                    "rule_id": _rid,
                    "course_id": _cid,
                    "boundary": {"start_week": _sw, "end_week": _ew},
                    "week_numbers_range": [_ivs[0], _ivs[-1]] if _ivs else None,
                    "disjoint": _disjoint,
                    "requires_human_confirmation": _disjoint,
                    "detail": ("week_rule_type=custom 但边界与列表不一致：" + "；".join(_conflicts)
                               + "。本层**以 week_numbers 为准**展开 %d 周，"
                                 "start_week/end_week 只做合法性检查、不参与裁剪。"
                               % _n_used
                               + "依据 M0 2026-11-10T11:25Z 的三处修正：修正动作本身就是"
                                 "把 start/end 对齐到 week_numbers，说明列表是真值来源、"
                                 "边界是可能录错的字段"
                               + _tail),
                })

        # 整条规则展开后周次集合为空：任何窗口都产不出一次课。
        # 注意（2026-11-10 21:2x 更正）：改成「以 week_numbers 为准」后，
        # 「边界 2–2 / 列表 4..18」这种形状**不再**落进本条（它现在正常展开 15 周），
        # 改由上面的 WEEK_NUMBERS_CONFLICT(disjoint=true) 显式要人工确认。
        # 本条现在只剩一种触发：列表本身全部落在学期范围外（如 [30,31,32] 而学期 18 周）。
        _cap = _max_week_cap
        if _live(_r) and not rule_week_numbers(_r, _cap):
            warnings.append({
                "code": "RULE_EXPANDED_TO_ZERO",
                "rule_id": _rid,
                "course_id": _cid,
                "week_rule_type": _r.get("week_rule_type"),
                "boundary": {"start_week": _sw, "end_week": _ew},
                "week_numbers": sorted({int(w) for w in _wn}) if isinstance(_wn, list) else _wn,
                "detail": ("该规则按现行字段展开后周次集合为空——不是「这周没课」，"
                           "而是整学期一次课都不会产出。排程结果会静默少掉这个时段，"
                           "需业务确认 start_week/end_week 与 week_numbers 取哪个"),
            })

        _slot = (_cid, _r.get("weekday"),
                 _minute(_r, "start_minute", "starts_at_minute"),
                 _minute(_r, "end_minute", "ends_at_minute"))
        _slot_index.setdefault(_slot, []).append(_rid)

    for _slot, _rids in _slot_index.items():
        if len(_rids) > 1:
            warnings.append({
                "code": "RULE_FRAGMENTED",
                "course_id": _slot[0],
                "weekday": _slot[1],
                "start_minute": _slot[2],
                "end_minute": _slot[3],
                "rule_ids": _rids,
                "detail": ("同一课程同一时段有 %d 条规则（可能是有意分段周次，也可能是人为重复）；"
                           "本层不合并、不删减——合并会掩盖重复，删减会丢周次，均需业务确认" % len(_rids)),
            })

    events: list[dict] = []
    blocked_events: list[dict] = []
    for anchor, rows in _groups.items():
        ev, bl = expand_course_events(
            payload.get("courses") or [],
            rows,
            semester_start=anchor,
            window=w,
        )
        events.extend(ev)
        blocked_events.extend(bl)
    events, ov_notes = apply_course_overrides(events, payload.get("overrides") or [])
    blocked.extend(blocked_events)

    window_in_past = False
    if w and now:
        window_in_past = w[1] < _d(now)

    return {
        "tasks": tasks_out,
        "demands": demands,
        "overdue_tasks": overdue_tasks,
        "out_of_window_tasks": out_of_window_tasks,
        "undated_tasks": undated_tasks,
        "query_mode": query_mode,
        "window_summary": {
            "mode": query_mode,
            "total_active": len(tasks_out),
            "in_window": len(demands),
            "overdue": len(overdue_tasks),
            "out_of_window": len(out_of_window_tasks),
            "undated": len(undated_tasks),
            "note": ("window_query：按 M0 11:57 裁定1 乙口径实际筛选；"
                     "baseline：未给窗口，全量不筛"),
        },
        "fixed_events": events,
        "daily_overrides": [
            dict({k: ov.get(k) for k in ("id", "item_id", "local_date", "action",
                                         "planned_start_minute", "planned_end_minute")},
                 item_type=normalize_item_type(ov.get("item_type")))
            for ov in (payload.get("overrides") or [])
            if _live(ov) and normalize_item_type(ov.get("item_type")) != "course"
        ],
        "blocked": blocked,
        "warnings": warnings + ov_notes,
        "window": [w[0].isoformat(), w[1].isoformat()] if w else None,
        "window_in_past": window_in_past,
    }


# ---------------------------------------------------------------- 冲突判断


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """半开区间 [start, end)；首尾相接不算冲突。"""
    return a_start < b_end and b_start < a_end


def find_conflicts(blocks: list[dict], fixed_events: list[dict]) -> list[dict]:
    """块 vs 固定事件、块 vs 块，按日期分组逐对比较。"""
    out: list[dict] = []
    by_day: dict[str, dict] = {}
    for e in fixed_events:
        by_day.setdefault(e["date"], {"fixed": [], "blocks": []})["fixed"].append(e)
    for b in blocks:
        day = str(b.get("start"))[:10]
        by_day.setdefault(day, {"fixed": [], "blocks": []})["blocks"].append(b)

    for day, grp in sorted(by_day.items()):
        for b in grp["blocks"]:
            bs, be = int(b["start_minute"]), int(b["end_minute"])
            for e in grp["fixed"]:
                if overlaps(bs, be, int(e["start_minute"]), int(e["end_minute"])):
                    out.append({"date": day, "code": "BLOCK_OVERLAPS_FIXED",
                                "block_id": b.get("block_id"), "event_id": e.get("event_id")})
        bl = sorted(grp["blocks"], key=lambda x: int(x["start_minute"]))
        for i in range(len(bl) - 1):
            if overlaps(int(bl[i]["start_minute"]), int(bl[i]["end_minute"]),
                        int(bl[i + 1]["start_minute"]), int(bl[i + 1]["end_minute"])):
                out.append({"date": day, "code": "BLOCK_OVERLAP",
                            "a": bl[i].get("block_id"), "b": bl[i + 1].get("block_id")})
    return out
