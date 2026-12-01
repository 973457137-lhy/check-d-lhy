#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""契约 v2 「线路形状」测试 —— 输入严格按 M1 读取层实际输出（snake_case）构造。

与 test_adapter.py 的分工
    test_adapter.py   ：库形状（camelCase + `<table>_id` 之外的 `id`）与业务规则
    本文件            ：契约 v2 线路形状（snake_case + `rule_id`/`course_id`/`start_minute`）
                        以及「两套拼写并存」的幂等归一

这是 M2 对「按契约真实输出喂进来会怎样」的回归口径：不打这个补丁，每一行规则都会
抛 UNKNOWN_WEEK_RULE —— 不是 M1 转错，是本层钉在库形状上。
"""

import datetime as _dt
import unittest

import adapter


MON = _dt.date(2026, 9, 7)          # 第 1 周周一（学期锚点）


# ---------------------------------------------------------------- 线路形状素材
def wire_course(cid="c-1", name="线性代数", *, semester_id="s-1", status="active",
                deleted_at=None, rules=None):
    row = {"course_id": cid, "name": name, "status": status,
           "semester_id": semester_id, "deleted_at": deleted_at}
    if rules is not None:
        row["rules"] = rules
    return row


def wire_rule(rid="r-1", cid="c-1", *, weekday=1, week_rule_type="every_week",
              start_week=1, end_week=None, interval_weeks=None, week_numbers=None,
              start_minute=480, end_minute=580, deleted_at=None):
    return {"rule_id": rid, "course_id": cid, "weekday": weekday,
            "week_rule_type": week_rule_type, "start_week": start_week,
            "end_week": end_week, "interval_weeks": interval_weeks,
            "week_numbers": week_numbers or [], "start_minute": start_minute,
            "end_minute": end_minute, "deleted_at": deleted_at}


def wire_semester(sid="s-1", first_monday="2026-09-07"):
    return {"semester_id": sid, "first_week_start_date": first_monday}


WIN = (MON, _dt.date(2026, 10, 31))


class T01_WireShapeAccepted(unittest.TestCase):
    """① 线路形状（snake_case + rule_id/start_minute）必须被接受。"""

    def test_snake_case_rule_expands(self):
        ev, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule()], [wire_semester()], window=WIN)
        self.assertEqual(bl, [])
        self.assertEqual(len(ev), 8)                       # 第 1–8 周共 8 个周一
        self.assertEqual(ev[0]["date"], "2026-09-07")
        self.assertEqual(ev[0]["start_minute"], 480)
        self.assertEqual(ev[0]["end_minute"], 580)
        self.assertEqual(ev[0]["start"], "2026-09-07T08:00:00+08:00")

    def test_camelcase_legacy_still_accepted(self):
        """② 库形状（camelCase + starts_at_minute + id）不回归。"""
        legacy_course = {"id": "c-1", "name": "线性代数", "status": "active",
                         "semester": "2026-2027-1", "deleted_at": None}
        legacy_rule = {"id": "r-1", "course_id": "c-1", "weekday": 1,
                       "week_rule_type": "everyWeek", "start_week": 1, "end_week": None,
                       "interval_weeks": None, "week_numbers": [],
                       "starts_at_minute": 480, "ends_at_minute": 580, "deleted_at": None}
        ev, bl = adapter.expand_course_rules(
            [legacy_course], [legacy_rule], window=WIN, semester_start=MON)
        self.assertEqual(bl, [])
        self.assertEqual(len(ev), 8)

    def test_two_spellings_same_result(self):
        """③ 两套拼写结果逐字节相同 —— 幂等归一的判据。"""
        a, _ = adapter.expand_course_rules([wire_course()], [wire_rule()],
                                          [wire_semester()], window=WIN)
        legacy_course = dict(wire_course())
        legacy_course.pop("course_id"); legacy_course["id"] = "c-1"
        legacy_rule = {"id": "r-1", "course_id": "c-1", "weekday": 1,
                       "week_rule_type": "everyWeek", "start_week": 1,
                       "starts_at_minute": 480, "ends_at_minute": 580}
        b, _ = adapter.expand_course_rules([legacy_course], [legacy_rule],
                                           window=WIN, semester_start=MON)
        self.assertEqual(a, b)


class T02_Anchor(unittest.TestCase):
    """④ 学期锚点：显式 > semesters 派生 > blocked。"""

    def test_anchor_from_semesters(self):
        ev, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule(end_week=2)], [wire_semester()], window=WIN)
        self.assertEqual(bl, [])
        self.assertEqual([e["date"] for e in ev], ["2026-09-07", "2026-09-14"])

    def test_explicit_anchor_wins(self):
        ev, _ = adapter.expand_course_rules(
            [wire_course()], [wire_rule(end_week=1)],
            [wire_semester(first_monday="2026-01-05")], window=WIN, semester_start=MON)
        self.assertEqual([e["date"] for e in ev], ["2026-09-07"])

    def test_missing_anchor_blocks_not_fabricates(self):
        ev, bl = adapter.expand_course_rules([wire_course()], [wire_rule()], window=WIN)
        self.assertEqual(ev, [])
        self.assertEqual([b["code"] for b in bl], ["MISSING_SEMESTER_ANCHOR"])

    def test_anchor_not_monday_rejected(self):
        """锚点非周一必须拒，不许猜。"""
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.expand_course_rules([wire_course()], [wire_rule()],
                                        window=WIN,
                                        semester_start=_dt.date(2026, 9, 8))
        self.assertEqual(ctx.exception.code, "SEMESTER_ANCHOR_NOT_MONDAY")


class T03_WeekRuleTypes(unittest.TestCase):
    """⑤ 五种周次类型（snake_case 全拼）。"""

    def _dates(self, **kw):
        ev, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule(**kw)], [wire_semester()], window=WIN)
        self.assertEqual(bl, [])
        return [e["date"] for e in ev]

    def test_every_week(self):
        self.assertEqual(len(self._dates(end_week=4)), 4)

    def test_odd_weeks(self):
        self.assertEqual(self._dates(week_rule_type="odd_weeks", end_week=4),
                         ["2026-09-07", "2026-09-21"])

    def test_even_weeks(self):
        self.assertEqual(self._dates(week_rule_type="even_weeks", start_week=2, end_week=4),
                         ["2026-09-14", "2026-09-28"])

    def test_every_n_weeks(self):
        self.assertEqual(self._dates(week_rule_type="every_n_weeks", interval_weeks=2,
                                     end_week=8),
                         ["2026-09-07", "2026-09-21", "2026-10-05", "2026-10-19"])

    def test_custom(self):
        self.assertEqual(self._dates(week_rule_type="custom", week_numbers=[2, 5],
                                     end_week=8),
                         ["2026-09-14", "2026-10-05"])

    def test_unknown_type_rejected(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            self._dates(week_rule_type="everyOtherWeek")
        self.assertEqual(ctx.exception.code, "UNKNOWN_WEEK_RULE")


class T04_SourceReconcile(unittest.TestCase):
    """⑥ 内嵌 rules 与显式 rules 两源：一致才走，不一致即 fail。"""

    def test_embedded_rules_used(self):
        ev, bl = adapter.expand_course_rules(
            [wire_course(rules=[wire_rule(end_week=1)])], None, [wire_semester()],
            window=WIN)
        self.assertEqual(bl, [])
        self.assertEqual(len(ev), 1)

    def test_same_content_both_sources_ok(self):
        c = wire_course(rules=[wire_rule(end_week=1)])
        ev, _ = adapter.expand_course_rules(c and [c], [wire_rule(end_week=1)],
                                            [wire_semester()], window=WIN)
        self.assertEqual(len(ev), 1)

    def test_conflict_raises(self):
        c = wire_course(rules=[wire_rule(end_week=1)])
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.expand_course_rules([c], [wire_rule(end_week=3)],
                                        [wire_semester()], window=WIN)
        self.assertEqual(ctx.exception.code, "RULES_SOURCE_CONFLICT")


class T05_Overrides(unittest.TestCase):
    """⑦ 单日例外在这一层就作用，M1 不必再自己拼。"""

    def test_skip_removes_instance(self):
        ov = {"override_id": "o-1", "item_type": "course", "item_id": "c-1",
              "local_date": "2026-09-21", "action": "skip", "deleted_at": None}
        ev, _ = adapter.expand_course_rules(
            [wire_course()], [wire_rule()], [wire_semester()], overrides=[ov], window=WIN)
        self.assertNotIn("2026-09-21", [e["date"] for e in ev])
        self.assertEqual(len(ev), 7)

    def test_override_no_target_reported(self):
        ov = {"override_id": "o-9", "item_type": "course", "item_id": "c-404",
              "local_date": "2026-09-21", "action": "skip", "deleted_at": None}
        _, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule()], [wire_semester()], overrides=[ov], window=WIN)
        self.assertIn("OVERRIDE_NO_TARGET", [b["code"] for b in bl])


class T06_FailClosed(unittest.TestCase):
    """⑧ 缺窗口 / 模板 / 孤立规则：全部要有 blocked 出口，不静默丢弃。"""

    def test_missing_window(self):
        ev, bl = adapter.expand_course_rules([wire_course()], [wire_rule()],
                                             [wire_semester()])
        self.assertEqual(ev, [])
        self.assertEqual([b["code"] for b in bl], ["MISSING_WINDOW"])

    def test_templates_reported_unsupported(self):
        ev, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule(end_week=1)], [wire_semester()],
            templates=[{"template_id": "t-1"}], window=WIN)
        self.assertEqual(len(ev), 1)                       # 已能展开的部分照样给
        self.assertIn("TEMPLATES_UNSUPPORTED", [b["code"] for b in bl])

    def test_orphan_rule(self):
        ev, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule(cid="c-404")], [wire_semester()], window=WIN)
        self.assertEqual(ev, [])
        self.assertEqual([b["code"] for b in bl], ["ORPHAN_RULE"])

    def test_missing_minute_field(self):
        bad = wire_rule()
        bad.pop("start_minute")
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.expand_course_rules([wire_course()], [bad], [wire_semester()],
                                        window=WIN)
        self.assertEqual(ctx.exception.code, "MISSING_MINUTE")


class T07_PastAndSort(unittest.TestCase):
    """⑨ 过去窗口不产生实例；输出严格按 (date, start_minute, event_id) 排序。"""

    def test_past_window_yields_nothing(self):
        ev, bl = adapter.expand_course_rules(
            [wire_course()], [wire_rule()], [wire_semester()],
            window=(_dt.date(2026, 1, 1), _dt.date(2026, 2, 28)))
        self.assertEqual(ev, [])
        self.assertEqual(bl, [])

    def test_sorted(self):
        ev, _ = adapter.expand_course_rules(
            [wire_course()], [wire_rule(weekday=3), wire_rule(rid="r-2", weekday=1)],
            [wire_semester()], window=(MON, _dt.date(2026, 9, 13)))
        self.assertEqual([e["date"] for e in ev], ["2026-09-07", "2026-09-09"])


if __name__ == "__main__":
    unittest.main()
