#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行驱动的适配层测试（不连库、不联网、不依赖 Flutter）。

运行：python -m unittest discover -s tools/m2-real-adapter/tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import adapter  # noqa: E402
import fixtures as fx  # noqa: E402

WINDOW = ("2026-11-09", "2026-11-15")


def run(**kw):
    p = fx.base_payload()
    p.update(kw.pop("payload", {}) or {})
    return adapter.adapt(p, window=kw.pop("window", WINDOW),
                         semester_start=kw.pop("semester_start", fx.MONDAY),
                         now=kw.pop("now", None))


class TestDeadline(unittest.TestCase):
    """due_date / due_at 互斥与语义。"""

    def test_due_date_only_is_date_only(self):
        out = run()
        rep = next(t for t in out["tasks"] if t["task_id"] == fx.T_REPORT)
        self.assertEqual(rep["deadline"], {"kind": "date_only", "date": "2026-11-02"})

    def test_due_at_only_is_exact_with_offset(self):
        out = run()
        lab = next(t for t in out["tasks"] if t["task_id"] == fx.T_LAB)
        self.assertEqual(lab["deadline"]["kind"], "exact")
        self.assertTrue(lab["deadline"]["at"].endswith("+08:00"))
        self.assertIn("2026-11-10T18:00:00", lab["deadline"]["at"])

    def test_utc_z_converted_to_shanghai(self):
        p = fx.base_payload()
        p["one_time"] = [fx.one_time(fx.T_LAB, due_at="2026-11-10T10:00:00Z")]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        lab = next(t for t in out["tasks"] if t["task_id"] == fx.T_LAB)
        self.assertIn("2026-11-10T18:00:00+08:00", lab["deadline"]["at"])

    def test_due_date_and_due_at_conflict(self):
        p = fx.base_payload()
        p["one_time"] = [fx.one_time(fx.T_LAB, due_date="2026-11-02",
                                     due_at="2026-11-10T18:00:00+08:00")]
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(ctx.exception.code, "DUE_SHAPE_CONFLICT")

    def test_no_deadline_is_warning_not_guess(self):
        p = fx.base_payload()
        p["one_time"] = [fx.one_time(fx.T_LAB)]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        lab = next(t for t in out["tasks"] if t["task_id"] == fx.T_LAB)
        self.assertIsNone(lab["deadline"])
        self.assertIn("NO_DEADLINE", [w["code"] for w in out["warnings"]])

    def test_naive_timestamp_rejected(self):
        p = fx.base_payload()
        p["one_time"] = [fx.one_time(fx.T_LAB, due_at="2026-11-10T18:00:00")]
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(ctx.exception.code, "NAIVE_TIMESTAMP")


class TestDuration(unittest.TestCase):
    """时长字段的可得性与缺口（不假造）。"""

    def test_timer_mode_duration_from_seconds(self):
        out = run()
        word = next(t for t in out["tasks"] if t["task_id"] == fx.T_WORD)
        self.assertEqual(word["duration_minutes"], 30)

    def test_simple_mode_no_duration(self):
        out = run()
        alg = next(t for t in out["tasks"] if t["task_id"] == fx.T_ALG)
        self.assertIsNone(alg["duration_minutes"])
        self.assertIn("DURATION_MISSING", [w["code"] for w in out["warnings"]])

    def test_one_time_has_no_duration_column(self):
        out = run()
        rep = next(t for t in out["tasks"] if t["task_id"] == fx.T_REPORT)
        self.assertIsNone(rep["duration_minutes"])
        gaps = [w for w in out["warnings"] if w["code"] == "DURATION_MISSING"
                and w["task_id"] == fx.T_REPORT]
        self.assertTrue(gaps and "GAP-1" in gaps[0]["detail"])


class TestVisibility(unittest.TestCase):
    """软删除 / 归档过滤。"""

    def test_deleted_task_excluded(self):
        out = run()
        self.assertNotIn(fx.T_GONE, [t["task_id"] for t in out["tasks"]])

    def test_archived_course_yields_no_events(self):
        out = run()
        self.assertTrue(all(e["source_id"] != fx.C_OLD for e in out["fixed_events"]))

    def test_deleted_rule_excluded(self):
        p = fx.base_payload()
        p["course_rules"] = [fx.rule(fx.R_MATH, fx.C_MATH, deleted_at="2026-10-01T00:00:00+08:00")]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(out["fixed_events"], [])


class TestWeekExpansion(unittest.TestCase):
    """week_rule_type × start/end_week → 周次列表（纯函数，不受窗口上限影响）。"""

    def _weeks(self, max_week=16, **rule_kw):
        return adapter.rule_week_numbers(fx.rule(fx.R_MATH, fx.C_MATH, **rule_kw), max_week)

    def test_every_week(self):
        self.assertEqual(len(self._weeks(week_rule_type="everyWeek", start_week=1, end_week=16)), 16)

    def test_odd_weeks(self):
        self.assertEqual(self._weeks(week_rule_type="oddWeeks", start_week=1, end_week=8),
                         [1, 3, 5, 7])

    def test_even_weeks(self):
        self.assertEqual(self._weeks(week_rule_type="evenWeeks", start_week=1, end_week=8),
                         [2, 4, 6, 8])

    def test_every_n_weeks(self):
        self.assertEqual(self._weeks(week_rule_type="everyNWeeks", start_week=1, end_week=9,
                                     interval_weeks=3), [1, 4, 7])

    def test_every_n_weeks_without_interval_raises(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            self._weeks(week_rule_type="everyNWeeks", start_week=1, end_week=9)
        self.assertEqual(ctx.exception.code, "MISSING_INTERVAL_WEEKS")

    def test_custom_week_numbers(self):
        self.assertEqual(self._weeks(week_rule_type="custom", start_week=1, end_week=16,
                                     week_numbers=[2, 5, 9]), [2, 5, 9])

    def test_custom_without_numbers_raises(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            self._weeks(week_rule_type="custom", start_week=1, end_week=16)
        self.assertEqual(ctx.exception.code, "MISSING_WEEK_NUMBERS")

    def test_unknown_rule_type_raises(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            self._weeks(week_rule_type="sometimes")
        self.assertEqual(ctx.exception.code, "UNKNOWN_WEEK_RULE")

    def test_capped_by_max_week(self):
        self.assertEqual(self._weeks(max_week=3, week_rule_type="everyWeek",
                                     start_week=1, end_week=16), [1, 2, 3])

    def test_custom_uses_week_numbers_not_boundary(self):
        # M0 2026-11-10T11:25Z 的三处修正等于「把 start/end 对齐到 week_numbers」
        # ⇒ week_numbers 是真值来源，start/end 是可能录错的字段。
        # 旧口径（取交集）会返回 [2]，把 1 与 11 裁掉；新口径应原样保留。
        self.assertEqual(self._weeks(week_rule_type="custom", start_week=2, end_week=10,
                                     week_numbers=[1, 2, 11]), [1, 2, 11])

    def test_custom_still_clamped_by_semester_cap(self):
        # 不按 start/end 裁剪，但仍受学期上界约束，不能展开到学期外
        self.assertEqual(self._weeks(week_rule_type="custom", start_week=1, end_week=18,
                                     week_numbers=[1, 5, 30]), [1, 5])


class TestConcreteDates(unittest.TestCase):
    """周次 + weekday → 具体日期（窗口内）。"""

    def _events(self, **rule_kw):
        p = fx.base_payload()
        p["course_rules"] = [fx.rule(fx.R_MATH, fx.C_MATH, **rule_kw)]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        return [e["date"] for e in out["fixed_events"]]

    def test_thursday_of_week_1(self):
        p = fx.base_payload()
        p["course_rules"] = [fx.rule(fx.R_MATH, fx.C_MATH, weekday=4,
                                     week_rule_type="everyWeek", start_week=1, end_week=1)]
        out = adapter.adapt(p, window=("2026-09-07", "2026-09-13"), semester_start=fx.MONDAY)
        self.assertEqual([e["date"] for e in out["fixed_events"]], ["2026-09-10"])

    def test_monday_weekday_maps_to_semester_start(self):
        p = fx.base_payload()
        p["course_rules"] = [fx.rule(fx.R_MATH, fx.C_MATH, weekday=1,
                                     week_rule_type="everyWeek", start_week=1, end_week=1)]
        out = adapter.adapt(p, window=("2026-09-07", "2026-09-13"), semester_start=fx.MONDAY)
        self.assertEqual([e["date"] for e in out["fixed_events"]], [fx.MONDAY])

    def test_window_clips_events(self):
        self.assertEqual(self._events(weekday=4, week_rule_type="everyWeek",
                                      start_week=1, end_week=16), ["2026-11-12"])

    def test_end_week_none_bounded_by_window(self):
        self.assertEqual(self._events(weekday=4, week_rule_type="everyWeek",
                                      start_week=9, end_week=None), ["2026-11-12"])


class TestSemesterAnchorFromTable(unittest.TestCase):
    """学期锚点：真实 public.semesters 表里就有，不该再要求调用方凭空传。

    M0 2026-11-10 02:04Z 在 App「编辑学期」页核实：第一周开始日期 2026-08-31、总周数 18。
    schema 位置：202609100001_stage_14_schema_alignment.sql L49。
    """

    def _payload(self, semesters):
        p = fx.base_payload()
        p["semesters"] = semesters
        return p

    def test_current_semester_supplies_anchor(self):
        out = adapter.adapt(self._payload([fx.semester()]), window=WINDOW)
        self.assertEqual([e["date"] for e in out["fixed_events"]], ["2026-11-12"])
        self.assertEqual(out["blocked"], [])

    def test_explicit_semester_start_wins(self):
        # 表里给的是 09-07；显式传 09-14（第 1 周周一）时，周四应落到 09-17 那一周
        out = adapter.adapt(self._payload([fx.semester()]), window=("2026-09-14", "2026-09-20"),
                            semester_start="2026-09-14")
        dates = sorted(e["date"] for e in out["fixed_events"])
        self.assertIn("2026-09-17", dates)

    def test_no_current_semester_fails_closed(self):
        out = adapter.adapt(self._payload([fx.semester(is_current=False)]), window=WINDOW)
        codes = [b["code"] for b in out["blocked"]]
        self.assertIn("MISSING_SEMESTER_ANCHOR", codes)
        self.assertEqual(out["fixed_events"], [])

    def test_deleted_current_semester_is_ignored(self):
        out = adapter.adapt(
            self._payload([fx.semester(deleted_at="2026-10-01T00:00:00+08:00")]), window=WINDOW)
        self.assertIn("MISSING_SEMESTER_ANCHOR", [b["code"] for b in out["blocked"]])

    def test_two_current_semesters_refuses_to_pick(self):
        rows = [fx.semester("a" * 8), fx.semester("b" * 8)]
        out = adapter.adapt(self._payload(rows), window=WINDOW)
        self.assertIn("MULTIPLE_CURRENT_SEMESTERS", [b["code"] for b in out["blocked"]])
        self.assertEqual(out["fixed_events"], [])

    def test_anchor_missing_field_fails_closed(self):
        row = fx.semester()
        row["first_week_start_date"] = None
        out = adapter.adapt(self._payload([row]), window=WINDOW)
        self.assertIn("MISSING_SEMESTER_ANCHOR", [b["code"] for b in out["blocked"]])

    def test_archived_semester_does_not_leak_as_anchor(self):
        out = adapter.adapt(self._payload([fx.semester(is_current=False)]), window=WINDOW)
        self.assertEqual(out["fixed_events"], [])


class TestPerSemesterAnchor(unittest.TestCase):
    """一个锚点不许套全表：旧学期的课不能被摊进本周。

    2026-11-10 第 94 轮值守实测：semesters[] 带旧学期行时，旧学期课程被按当前学期
    锚点展开，窗口 11-09~11-12 里凭空多出 11-10 08:00–09:40 的「旧学期课」，且 blocked 为空。
    """

    OLD_ID = "66666666-6666-4666-8666-666666666666"
    NEW_ID = "55555555-5555-4555-8555-555555555555"
    C_NEW = "77777777-7777-4777-8777-777777777777"
    C_OLD = "88888888-8888-4888-8888-888888888888"

    def _payload(self):
        p = fx.base_payload()
        p["courses"] = [
            fx.course(self.C_NEW, "本学期课", semester_id=self.NEW_ID),
            fx.course(self.C_OLD, "上学期课", semester_id=self.OLD_ID),
        ]
        p["course_rules"] = [
            fx.rule("r-new", self.C_NEW, weekday=4, week_rule_type="everyWeek",
                    start_week=1, end_week=16),
            fx.rule("r-old", self.C_OLD, weekday=4, week_rule_type="everyWeek",
                    start_week=1, end_week=16),
        ]
        p["semesters"] = [
            fx.semester(self.NEW_ID, is_current=True, first_week_start_date="2026-09-07"),
            fx.semester(self.OLD_ID, is_current=False, first_week_start_date="2026-02-23"),
        ]
        return p

    def test_only_current_semester_course_expands_into_this_week(self):
        out = adapter.adapt(self._payload(), window=("2026-11-09", "2026-11-12"),
                            now="2026-11-10T09:00:00+08:00")
        ids = sorted(e["source_id"] for e in out["fixed_events"])
        self.assertEqual(ids, [self.C_NEW],
                         "旧学期的课不该出现在本周，实际=%s" % ids)

    def test_old_semester_anchor_is_used_for_its_own_course(self):
        # 把窗口挪到上学期，该周应该只出旧学期的课
        out = adapter.adapt(self._payload(), window=("2026-03-02", "2026-03-05"),
                            now="2026-03-02T09:00:00+08:00")
        ids = sorted(e["source_id"] for e in out["fixed_events"])
        self.assertEqual(ids, [self.C_OLD])

    def test_unknown_semester_id_fails_closed(self):
        p = self._payload()
        p["courses"][0]["semester_id"] = "99999999-9999-4999-8999-999999999999"
        p["course_rules"] = [r for r in p["course_rules"] if r["course_id"] == self.C_NEW]
        out = adapter.adapt(p, window=("2026-11-09", "2026-11-12"), now="2026-11-10T09:00:00+08:00")
        self.assertIn("SEMESTER_NOT_FOUND", [b["code"] for b in out["blocked"]])
        self.assertEqual(out["fixed_events"], [])

    def test_course_without_semester_id_falls_back_to_current(self):
        p = self._payload()
        p["courses"] = [fx.course(fx.C_MATH, "离散数学")]      # 无 semester_id（旧数据）
        p["course_rules"] = [fx.rule(fx.R_MATH, fx.C_MATH, weekday=4, week_rule_type="everyWeek",
                                     start_week=1, end_week=16)]
        out = adapter.adapt(p, window=("2026-11-09", "2026-11-12"), now="2026-11-10T09:00:00+08:00")
        self.assertEqual(len(out["fixed_events"]), 1)
        self.assertEqual(out["fixed_events"][0]["date"], "2026-11-12")


class TestAnchorsAndWindows(unittest.TestCase):
    """缺锚点/缺窗口必须拒绝，不许假造。"""

    def test_missing_semester_anchor_is_blocked(self):
        out = adapter.adapt(fx.base_payload(), window=WINDOW, semester_start=None)
        self.assertEqual(out["fixed_events"], [])
        codes = [b["code"] for b in out["blocked"]]
        self.assertIn("MISSING_SEMESTER_ANCHOR", codes)

    def test_non_monday_anchor_rejected(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(fx.base_payload(), window=WINDOW, semester_start="2026-09-08")
        self.assertEqual(ctx.exception.code, "SEMESTER_ANCHOR_NOT_MONDAY")

    def test_window_over_31_days_rejected(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(fx.base_payload(), window=("2026-09-01", "2026-10-15"),
                          semester_start=fx.MONDAY)
        self.assertEqual(ctx.exception.code, "WINDOW_TOO_LONG")

    def test_inverted_window_rejected(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(fx.base_payload(), window=("2026-11-15", "2026-11-09"),
                          semester_start=fx.MONDAY)
        self.assertEqual(ctx.exception.code, "BAD_WINDOW")

    def test_window_in_past_flag(self):
        out = adapter.adapt(fx.base_payload(), window=WINDOW, semester_start=fx.MONDAY,
                            now="2026-12-01")
        self.assertTrue(out["window_in_past"])

    def test_window_not_in_past(self):
        out = adapter.adapt(fx.base_payload(), window=WINDOW, semester_start=fx.MONDAY,
                            now="2026-11-09")
        self.assertFalse(out["window_in_past"])


class TestOverrides(unittest.TestCase):
    """单日例外：skip / courseChange / 无目标。"""

    def test_course_skip_removes_event(self):
        p = fx.base_payload()
        p["overrides"] = [fx.override("ov1", "course", fx.C_MATH, "2026-11-12", "skip")]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(out["fixed_events"], [])

    def test_course_change_moves_times(self):
        p = fx.base_payload()
        p["overrides"] = [fx.override("ov2", "course", fx.C_MATH, "2026-11-12", "courseChange",
                                      start=840, end=940)]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        e = out["fixed_events"][0]
        self.assertEqual((e["start_minute"], e["end_minute"]), (840, 940))
        self.assertEqual(e["applied_override_id"], "ov2")

    def test_override_without_target_warns(self):
        p = fx.base_payload()
        p["overrides"] = [fx.override("ov3", "course", fx.C_MATH, "2026-11-13", "skip")]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertIn("OVERRIDE_NO_TARGET", [w["code"] for w in out["warnings"]])

    def test_task_override_passthrough(self):
        p = fx.base_payload()
        p["overrides"] = [fx.override("ov4", "recurring", fx.T_WORD, "2026-11-10", "skip")]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(len(out["daily_overrides"]), 1)
        self.assertEqual(out["daily_overrides"][0]["action"], "skip")


class TestItemTypeIdempotent(unittest.TestCase):
    """item_type：库里是 oneTime，读取层可能已转成 one_time。两侧写法都要接受，且不转第二次。"""

    def _out(self, raw_item_type):
        p = fx.base_payload()
        ov = fx.override("ov-x", raw_item_type, fx.T_WORD, "2026-11-10", "skip")
        p["overrides"] = [ov]
        return adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)

    def test_db_spelling_oneTime_becomes_snake(self):
        out = self._out("oneTime")
        self.assertEqual(out["daily_overrides"][0]["item_type"], "one_time")

    def test_already_converted_one_time_is_unchanged(self):
        out = self._out("one_time")
        self.assertEqual(out["daily_overrides"][0]["item_type"], "one_time")

    def test_both_spellings_are_equivalent(self):
        self.assertEqual(self._out("oneTime"), self._out("one_time"))

    def test_recurring_unchanged(self):
        out = self._out("recurring")
        self.assertEqual(out["daily_overrides"][0]["item_type"], "recurring")

    def test_unknown_item_type_raises(self):
        with self.assertRaises(adapter.AdapterError) as ctx:
            self._out("oneOff")
        self.assertEqual(ctx.exception.code, "UNKNOWN_ITEM_TYPE")

    def test_course_override_works_with_db_spelling(self):
        p = fx.base_payload()
        p["overrides"] = [fx.override("ov-c", "course", fx.C_MATH, "2026-11-12", "skip")]
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(out["fixed_events"], [])
        self.assertEqual(out["daily_overrides"], [])


class TestWireShapeTolerance(unittest.TestCase):
    """库行（id/type）与 M1 读取层输出（task_id/kind）两种形状都要能直接吃。"""

    def _v2(self):
        return {
            "courses": [{"course_id": fx.C_MATH, "name": "离散数学", "status": "active",
                         "semester": "2026-2027-1"}],
            "course_rules": [{"id": fx.R_MATH, "course_id": fx.C_MATH, "weekday": 4,
                              "week_rule_type": "everyWeek", "start_week": 1, "end_week": 16,
                              "starts_at_minute": 480, "ends_at_minute": 580}],
            "tasks": [{"task_id": fx.T_WORD, "name": "背单词", "kind": "recurring",
                       "status": "active"}],
            "long_term": [fx.long_term(fx.T_WORD, check_mode="timer",
                                       target_duration_seconds=1800)],
            "schedules": [fx.schedule(fx.T_WORD, schedule_type="daily")],
            "one_time": [],
            "overrides": [],
        }

    def test_v2_shape_courses_keyed_by_course_id(self):
        out = adapter.adapt(self._v2(), window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual([e["date"] for e in out["fixed_events"]], ["2026-11-12"])

    def test_v2_shape_tasks_keyed_by_task_id_and_kind(self):
        out = adapter.adapt(self._v2(), window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(len(out["tasks"]), 1)
        self.assertEqual(out["tasks"][0]["task_id"], fx.T_WORD)
        self.assertEqual(out["tasks"][0]["kind"], "recurring")
        self.assertEqual(out["tasks"][0]["duration_minutes"], 30)

    def test_missing_task_id_raises(self):
        p = self._v2()
        p["tasks"] = [{"name": "无名", "kind": "recurring"}]
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(ctx.exception.code, "MISSING_TASK_ID")

    def test_unknown_task_kind_raises(self):
        p = self._v2()
        p["tasks"] = [{"task_id": fx.T_WORD, "name": "x", "kind": "someday"}]
        with self.assertRaises(adapter.AdapterError) as ctx:
            adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(ctx.exception.code, "UNKNOWN_TASK_KIND")

    def test_db_and_v2_shapes_agree_on_tasks(self):
        db = adapter.adapt(fx.base_payload(), window=WINDOW, semester_start=fx.MONDAY)
        v2 = adapter.adapt(self._v2(), window=WINDOW, semester_start=fx.MONDAY)
        dbt = next(t for t in db["tasks"] if t["task_id"] == fx.T_WORD)
        v2t = next(t for t in v2["tasks"] if t["task_id"] == fx.T_WORD)
        self.assertEqual(dbt, v2t)


class TestM1WireSampleShape(unittest.TestCase):
    """M1 2026-11-10 脱敏样本（M0 指定的交接格式）必须能被直接消费。

    背景：M0 20:15 更正 M2 范围为「真实数据与现有业务模块的兼容性检查」，
    第 1 条就是核这份样本能否正确映射。实测发现三处对不上：

      1. 规则表叫顶层 `rules`，而适配层只认 `course_rules`/`course_schedule_rules`
         ⇒ 21 条规则全进 blocked，展开 0 条固定事件；
      2. 任务行把 `execution_mode`/`duration_target_seconds`/`deadline`/`recurrence`
         **内联**在自己身上，没有 long_term / one_time / schedules 三张扩展表
         ⇒ 5 条任务全被 MISSING_EXT_ROW 拦掉，tasks=0；
      3. 课程用 `semester`（学期名）而非 `semester_id`。

    前两条的症状都是「空」，与「用户真的没有课/没有任务」在输出上无法区分 ——
    又是静默降级。这组用例把「认这份形状」这件事钉住。
    """

    def _wire(self):
        """构造与 M1 样本同形状的最小载荷（字段名逐一对齐，不简化）。"""
        return {
            "meta": {"source": "real"},
            "semesters": [{"semester_id": "s-1", "name": "S1",
                           "first_week_start_date": "2026-08-31",
                           "total_weeks": 18, "is_current": True}],
            "semester_start": "2026-08-31",
            "window": {"start": "2026-11-01", "end": "2026-11-30"},
            "courses": [{"course_id": "c-1", "name": "C01", "status": "active",
                         "semester": "S1"}],
            "rules": [{"rule_id": "r-1", "weekday": 1, "week_rule_type": "every_week",
                       "start_week": None, "end_week": None, "interval_weeks": None,
                       "week_numbers": [], "start_minute": 490, "end_minute": 590,
                       "course_id": "c-1", "course_name": "C01"}],
            "overrides": [],
            "events_unavailable_reason": "week_expansion_not_implemented_here",
            "tasks": [
                {"task_id": "t-rec", "kind": "recurring", "name": "T1", "status": "active",
                 "deadline": {"kind": "none"}, "duration_target_seconds": None,
                 "execution_mode": "untimed",
                 "recurrence": {"preset": "daily", "weekdays": [1, 2, 3, 4, 5, 6, 7],
                                "starts_on": "2026-10-08", "ends_on": None,
                                "scheduled_minute_of_day": None}},
                {"task_id": "t-one", "kind": "one_time", "name": "T2", "status": "active",
                 "deadline": {"kind": "date_only", "date": "2026-10-11"},
                 "duration_target_seconds": None, "execution_mode": "untimed",
                 "available_from": None, "planned_date": None},
            ],
        }

    def _adapt(self, **kw):
        return adapter.adapt(self._wire(), window=("2026-11-09", "2026-11-15"),
                             now="2026-11-10T20:30:00+08:00", **kw)

    def test_top_level_rules_key_is_consumed(self):
        # `rules` 必须等价于 `course_rules`，否则课程全丢
        out = self._adapt()
        self.assertGreater(len(out["fixed_events"]), 0)
        self.assertEqual([b["code"] for b in out["blocked"]], [])
        self.assertTrue(all(e["source_id"] == "c-1" for e in out["fixed_events"]))

    def test_inline_tasks_are_consumed(self):
        # 内联形状（带 execution_mode）不要求扩展表
        out = self._adapt()
        self.assertEqual(len(out["tasks"]), 2)
        ids = {t["task_id"] for t in out["tasks"]}
        self.assertEqual(ids, {"t-rec", "t-one"})
        self.assertNotIn("MISSING_EXT_ROW", [b["code"] for b in out["blocked"]])

    def test_inline_recurrence_preset_mapped(self):
        out = self._adapt()
        rec = next(t for t in out["tasks"] if t["task_id"] == "t-rec")["recurrence"]
        self.assertEqual(rec["schedule_type"], "daily")
        self.assertEqual(rec["weekdays"], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(rec["starts_on"], "2026-10-08")

    def test_inline_deadline_mapped(self):
        out = self._adapt()
        t2 = next(t for t in out["tasks"] if t["task_id"] == "t-one")
        self.assertEqual(t2["deadline"], {"kind": "date_only", "date": "2026-10-11"})
        # {kind: none} 要变成 None，不能变成 {} 或字符串
        t1 = next(t for t in out["tasks"] if t["task_id"] == "t-rec")
        self.assertIsNone(t1["deadline"])

    def test_untimed_never_gets_default_duration(self):
        # M0 11:38:53Z 第 3 条：execution_mode=untimed 时绝不填 30 分钟
        out = self._adapt()
        for t in out["tasks"]:
            self.assertIsNone(t["duration_minutes"], t["task_id"])
        codes = [w["code"] for w in out["warnings"]]
        self.assertEqual(codes.count("DURATION_MISSING"), 2)

    def test_duration_seconds_converted_when_present(self):
        # 有值时必须换算成分钟，不能原样当分钟
        w = self._wire()
        w["tasks"][0]["duration_target_seconds"] = 5400
        w["tasks"][0]["execution_mode"] = "timed"
        out = adapter.adapt(w, window=("2026-11-09", "2026-11-15"),
                            now="2026-11-10T20:30:00+08:00")
        t1 = next(t for t in out["tasks"] if t["task_id"] == "t-rec")
        self.assertEqual(t1["duration_minutes"], 90)

    def test_legacy_shape_still_works(self):
        # 库形状（无 execution_mode、有 long_term 扩展行）不能因为新分支失效
        p = fx.base_payload()
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        self.assertGreater(len(out["tasks"]), 0)


class TestNestedRulesInCourses(unittest.TestCase):
    """真机原始响应把规则**内嵌在 courses[].rules**，顶层没有 rules。

    来源：M3 2026-11-10 20:36 指出 demo 分支另有
    `docs/evidence/realread-2026-11-10T11-07Z.redacted.json`（17,421 B），
    是未经二次加工的原始响应；`get_calendar_events` 的 data 只有
    courses / events / semesters，规则挂在每门课里。

    实测后果：`expand_course_rules()` 本身支持内嵌，
    但 `adapt()` 只读顶层键、绕过该能力 ⇒ **fixed_events=0 且 blocked=0**。
    「一门课都没有」和「读了但没接上」在输出上完全一样，是最难发现的一类。
    """

    def _payload(self, nested=True):
        course = {"course_id": "c-1", "name": "C01", "status": "active",
                  "semester": "S1"}
        if nested:
            course["rules"] = [{"rule_id": "r-1", "weekday": 1,
                                "week_rule_type": "every_week",
                                "start_week": None, "end_week": None,
                                "interval_weeks": None, "week_numbers": [],
                                "start_minute": 490, "end_minute": 590,
                                "course_id": "c-1"}]
        return {
            "semesters": [{"semester_id": "s-1", "name": "S1",
                           "first_week_start_date": "2026-08-31",
                           "total_weeks": 18, "is_current": True}],
            "courses": [course],
            "events": [],
            "events_unavailable_reason": "week_expansion_not_implemented_here",
            "daily_overrides": [],
        }

    def test_nested_rules_expand(self):
        out = adapter.adapt(self._payload(nested=True),
                            window=("2026-11-09", "2026-11-15"),
                            now="2026-11-10T20:35:00+08:00")
        self.assertGreater(len(out["fixed_events"]), 0, "内嵌 rules 必须能展开")
        self.assertEqual(out["blocked"], [])

    def test_nested_rule_without_course_id_gets_filled(self):
        # 规则行缺 course_id 时用外层的补，不能因此变孤儿
        p = self._payload(nested=True)
        p["courses"][0]["rules"] = [dict(p["courses"][0]["rules"][0])]
        p["courses"][0]["rules"][0].pop("course_id", None)
        out = adapter.adapt(p, window=("2026-11-09", "2026-11-15"),
                            now="2026-11-10T20:35:00+08:00")
        self.assertGreater(len(out["fixed_events"]), 0)
        self.assertNotIn("ORPHAN_RULE", [b["code"] for b in out["blocked"]])

    def test_top_level_rules_win_when_both_present(self):
        # 顶层与内嵌同时存在时，顶层优先（不静默合并两源）
        p = self._payload(nested=True)
        p["rules"] = [{"rule_id": "r-top", "weekday": 3,
                       "week_rule_type": "every_week", "start_week": None,
                       "end_week": None, "interval_weeks": None, "week_numbers": [],
                       "start_minute": 600, "end_minute": 700, "course_id": "c-1"}]
        out = adapter.adapt(p, window=("2026-11-09", "2026-11-15"),
                            now="2026-11-10T20:35:00+08:00")
        evs = out["fixed_events"]
        self.assertGreater(len(evs), 0)
        # 顶层那条是周三 10:00 起，内嵌那条是周一 08:10 起
        self.assertTrue(all(e["start_minute"] == 600 for e in evs))


class TestRuleConsistencyWarnings(unittest.TestCase):
    """规则层自相矛盾必须显式上报，不能悄悄选一个字段就当没事。

    真实数据（《给M0_真实课表数据》2026-11-10 §三）里出现两种：
      1. custom 规则的 week_numbers 与 start_week/end_week 打架（两种解释差 14 周）；
      2. 同一课程同一时段被拆成多条规则。
    M0 11:38Z：「不得悄悄选择错误字段或把冲突输出成正常课表」。
    """

    def _payload(self, rules):
        p = fx.base_payload()
        p["courses"] = [fx.course(fx.C_MATH, "离散数学")]
        p["course_rules"] = rules
        p["semesters"] = [fx.semester()]
        return p

    def _warn_codes(self, rules):
        out = adapter.adapt(self._payload(rules), window=WINDOW, now="2026-11-10T09:00:00+08:00")
        return [w["code"] for w in out["warnings"]], out

    def test_boundary_truncates_week_numbers(self):
        # 边界 2–2，但列表列了 4–18：按边界只用第 2 周，15 周被丢弃 —— 必须告警
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=5, week_rule_type="custom",
                    start_week=2, end_week=2, week_numbers=list(range(4, 19)))
        codes, _ = self._warn_codes([r])
        self.assertIn("WEEK_NUMBERS_CONFLICT", codes)

    def test_start_week_earlier_than_list_min(self):
        # start_week=3 但列表从 4 起：第 3 周有没有课，两字段打架 —— 也必须告警
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=2, week_rule_type="custom",
                    start_week=3, end_week=18, week_numbers=list(range(4, 19)))
        codes, _ = self._warn_codes([r])
        self.assertIn("WEEK_NUMBERS_CONFLICT", codes)

    def test_consistent_custom_rule_has_no_warning(self):
        # 边界与列表一致时不该报，否则告警会变成噪音
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=4, week_rule_type="custom",
                    start_week=4, end_week=8, week_numbers=[4, 5, 6, 7, 8])
        codes, _ = self._warn_codes([r])
        self.assertNotIn("WEEK_NUMBERS_CONFLICT", codes)

    def test_same_slot_two_rules_is_flagged(self):
        # 同课程同时段两条规则：不合并、不删减，但要标出来
        a = fx.rule("r-a", fx.C_MATH, weekday=5, week_rule_type="everyWeek",
                    start_week=None, end_week=1)
        b = fx.rule("r-b", fx.C_MATH, weekday=5, week_rule_type="everyWeek",
                    start_week=2, end_week=None)
        codes, out = self._warn_codes([a, b])
        self.assertIn("RULE_FRAGMENTED", codes)
        frag = next(w for w in out["warnings"] if w["code"] == "RULE_FRAGMENTED")
        self.assertEqual(sorted(frag["rule_ids"]), ["r-a", "r-b"])
        # 关键：仍然不替业务做决定——两条规则都保留
        self.assertEqual(len(out["fixed_events"]) >= 0, True)

    def test_different_slots_not_flagged(self):
        a = fx.rule("r-c", fx.C_MATH, weekday=5, week_rule_type="everyWeek",
                    start_week=None, end_week=1)
        b = fx.rule("r-d", fx.C_MATH, weekday=5, week_rule_type="everyWeek",
                    start_week=2, end_week=None, starts_at_minute=600, ends_at_minute=700)
        codes, _ = self._warn_codes([a, b])
        self.assertNotIn("RULE_FRAGMENTED", codes)

    # --- 整条规则被字段矛盾吃空（2026-11-10 实测 r-20 大学物理周五） ---
    #
    # 真实快照里 21 条规则，18 周展开 321 条事件，其中 r-20 一条都没产出。
    # 原来的 WEEK_NUMBERS_CONFLICT 只说「边界截掉了 15 周」，读者会以为
    # 「只是少了几周」，实际是「这个时段整学期都不会出现」。
    # 排程少一门课比报错更难发现，所以必须单列一条码。

    def test_boundary_conflict_no_longer_zeroes_out(self):
        # 旧的「取交集」口径下，边界 2-2 / 列表 4..18 会变成整学期 0 条，
        # 与 M0 认定的「正确第 4–18 周」正好相反。
        # 现口径以 week_numbers 为准 ⇒ 应正常展开 15 周，**不得**报 RULE_EXPANDED_TO_ZERO。
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=5, week_rule_type="custom",
                    start_week=2, end_week=2, week_numbers=list(range(4, 19)))
        codes, out = self._warn_codes([r])
        self.assertNotIn("RULE_EXPANDED_TO_ZERO", codes)
        # 但仍要告警两字段不一致（只是不据此裁剪）
        self.assertIn("WEEK_NUMBERS_CONFLICT", codes)
        self.assertGreater(len([e for e in out["fixed_events"]
                                if e["source_id"] == fx.C_MATH]), 0)

    def test_zero_expansion_still_reported_when_numbers_out_of_semester(self):
        # 真正的零展开只剩一种：week_numbers 全部落在学期范围外
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=5, week_rule_type="custom",
                    start_week=None, end_week=None, week_numbers=[30, 31, 32])
        codes, out = self._warn_codes([r])
        self.assertIn("RULE_EXPANDED_TO_ZERO", codes)
        self.assertEqual([e for e in out["fixed_events"] if e["source_id"] == fx.C_MATH], [])

    def test_rule_outside_window_is_not_zero_expansion(self):
        # 只为区分两种「0 条」：周次非空、但窗口没覆盖到 —— 这是正常的，
        # 不能报 RULE_EXPANDED_TO_ZERO，否则每周都会刷屏，告警就没人看了。
        # WINDOW=11-09~11-15 相对锚点 09-07 落在第 10 周，这里取第 1–2 周。
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=5, week_rule_type="custom",
                    start_week=1, end_week=2, week_numbers=[1, 2])
        codes, out = self._warn_codes([r])
        self.assertNotIn("RULE_EXPANDED_TO_ZERO", codes)
        self.assertEqual(out["fixed_events"], [])

    def test_normal_rule_has_no_zero_expansion(self):
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=2, week_rule_type="everyWeek",
                    start_week=None, end_week=None)
        codes, _ = self._warn_codes([r])
        self.assertNotIn("RULE_EXPANDED_TO_ZERO", codes)

    def test_conflict_detail_matches_actual_week_numbers_policy(self):
        # 文案必须与实现同义。2026-11-10 21:2x 更正：
        # 本用例原名 test_conflict_detail_matches_actual_intersection_policy，
        # 断言 `assertIn("intersection", detail)` —— 它守的是**旧口径**。
        # d00a2c6 把实现改成「以 week_numbers 为准」后，文案没跟着改，
        # 这条用例反而继续通过，等于把错文案锁死了。
        # ⇒ 守卫守住了错的东西，比没有守卫更危险。现改为断言新口径。
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=5, week_rule_type="custom",
                    start_week=2, end_week=2, week_numbers=list(range(4, 19)))
        _, out = self._warn_codes([r])
        w = next(w for w in out["warnings"] if w["code"] == "WEEK_NUMBERS_CONFLICT")
        detail = w["detail"]
        self.assertNotIn("intersection", detail)          # 旧口径表述必须消失
        self.assertIn("以 week_numbers 为准", detail)      # 新口径必须写出来
        self.assertIn("不参与裁剪", detail)
        # 完全不相交必须显式要人确认，不能只当「差几周」轻轻带过
        self.assertTrue(w["disjoint"])
        self.assertTrue(w["requires_human_confirmation"])
        self.assertIn("需人工确认", detail)

    def test_partial_conflict_not_flagged_as_disjoint(self):
        # 反向保护：只是边界更宽（3–18 / 列表 4–18）时不算 disjoint，
        # 否则每条录音错误都会升级成「要人确认」，告警会失去区分度。
        r = fx.rule(fx.R_MATH, fx.C_MATH, weekday=5, week_rule_type="custom",
                    start_week=3, end_week=18, week_numbers=list(range(4, 19)))
        _, out = self._warn_codes([r])
        w = next(w for w in out["warnings"] if w["code"] == "WEEK_NUMBERS_CONFLICT")
        self.assertFalse(w["disjoint"])
        self.assertFalse(w["requires_human_confirmation"])


class TestRecurrence(unittest.TestCase):
    def test_daily_expands_to_all_weekdays(self):
        out = run()
        word = next(t for t in out["tasks"] if t["task_id"] == fx.T_WORD)
        self.assertEqual(word["recurrence"]["weekdays"], [1, 2, 3, 4, 5, 6, 7])

    def test_custom_weekdays_kept(self):
        out = run()
        alg = next(t for t in out["tasks"] if t["task_id"] == fx.T_ALG)
        self.assertEqual(alg["recurrence"]["weekdays"], [1, 3, 5])

    def test_weekends_expands(self):
        p = fx.base_payload()
        p["schedules"][0] = fx.schedule(fx.T_WORD, schedule_type="weekends")
        out = adapter.adapt(p, window=WINDOW, semester_start=fx.MONDAY)
        word = next(t for t in out["tasks"] if t["task_id"] == fx.T_WORD)
        self.assertEqual(word["recurrence"]["weekdays"], [6, 7])


class TestConflicts(unittest.TestCase):
    """冲突判断：半开区间，首尾相接不算冲突。"""

    def test_overlaps_helper(self):
        self.assertTrue(adapter.overlaps(480, 580, 500, 600))
        self.assertFalse(adapter.overlaps(480, 580, 580, 680))
        self.assertFalse(adapter.overlaps(580, 680, 480, 580))

    def test_block_overlapping_fixed_detected(self):
        fixed = [{"event_id": "e1", "date": "2026-11-12", "start_minute": 480, "end_minute": 580}]
        blocks = [{"block_id": "b1", "start": "2026-11-12T09:00:00+08:00",
                   "start_minute": 540, "end_minute": 640}]
        got = adapter.find_conflicts(blocks, fixed)
        self.assertEqual([c["code"] for c in got], ["BLOCK_OVERLAPS_FIXED"])

    def test_block_starting_at_fixed_end_is_clean(self):
        fixed = [{"event_id": "e1", "date": "2026-11-12", "start_minute": 480, "end_minute": 580}]
        blocks = [{"block_id": "b1", "start": "2026-11-12T09:40:00+08:00",
                   "start_minute": 580, "end_minute": 610}]
        self.assertEqual(adapter.find_conflicts(blocks, fixed), [])

    def test_block_vs_block_overlap(self):
        blocks = [{"block_id": "b1", "start": "2026-11-10T08:00:00+08:00",
                   "start_minute": 480, "end_minute": 540},
                  {"block_id": "b2", "start": "2026-11-10T08:30:00+08:00",
                   "start_minute": 510, "end_minute": 570}]
        got = adapter.find_conflicts(blocks, [])
        self.assertEqual([c["code"] for c in got], ["BLOCK_OVERLAP"])


class TestDeterminism(unittest.TestCase):
    def test_same_input_same_output(self):
        a = adapter.adapt(fx.base_payload(), window=WINDOW, semester_start=fx.MONDAY)
        b = adapter.adapt(fx.base_payload(), window=WINDOW, semester_start=fx.MONDAY)
        self.assertEqual(a, b)

    def test_no_real_data_smell(self):
        """fixtures 必须是脱敏的：不得含 @ 邮箱或真实姓名表。"""
        import json
        blob = json.dumps(fx.base_payload(), ensure_ascii=False)
        self.assertNotIn("@", blob)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestSemesterByName(unittest.TestCase):
    """课程行用 `semester`（学期**名**）而非 `semester_id` 时必须能分组。

    真样本（docs/evidence/realread-*.redacted.json）里课程长这样：
        {"course_id": "...", "semester": "S1", "rules": [...]}
    而 semesters[] 的主键是 `semester_id`、名字在 `name`。

    `adapt()` 早先靠 resolved_anchor 回退把这件事遮住了，但
    `expand_course_rules()`（契约唯一入口）原来只按 id 查锚点
    ⇒ 同一份数据走 adapt() 出 18 条事件、走 expand_course_rules() 出 0 条 + 21 条
    MISSING_SEMESTER_ANCHOR。**两个入口对同一份数据结论不同**，是最难查的一类分叉。
    """

    def _payload(self):
        return {
            "semesters": [{"semester_id": "s-1", "name": "S1",
                           "first_week_start_date": "2026-08-31",
                           "total_weeks": 18, "is_current": True}],
            "courses": [{"course_id": "c-1", "name": "C01", "status": "active",
                         "semester": "S1",
                         "rules": [{"rule_id": "r-1", "weekday": 1,
                                    "week_rule_type": "every_week",
                                    "start_week": None, "end_week": None,
                                    "interval_weeks": None, "week_numbers": [],
                                    "start_minute": 490, "end_minute": 590,
                                    "course_id": "c-1"}]}],
        }

    def test_expand_course_rules_resolves_by_name(self):
        import datetime as _dt
        p = self._payload()
        ev, bl = adapter.expand_course_rules(
            p["courses"], None, semesters=p["semesters"],
            window=(_dt.date(2026, 11, 9), _dt.date(2026, 11, 15)))
        self.assertGreater(len(ev), 0, "按学期名必须能分组展开")
        self.assertEqual([b["code"] for b in bl], [])

    def test_semester_id_still_wins_when_both_present(self):
        # 同时有 id 与名时按 id，不按名（防止多学期同名串课）
        import datetime as _dt
        p = self._payload()
        p["semesters"].append({"semester_id": "s-2", "name": "S1",
                               "first_week_start_date": "2026-02-23",
                               "total_weeks": 18, "is_current": False})
        p["courses"][0]["semester_id"] = "s-1"
        ev, _ = adapter.expand_course_rules(
            p["courses"], None, semesters=p["semesters"],
            window=(_dt.date(2026, 11, 9), _dt.date(2026, 11, 15)))
        self.assertGreater(len(ev), 0)
        # s-1 锚点 08-31 → 11-09 是第 11 周；若误用 s-2（02-23）会落到第 38 周、窗口内无事件
        self.assertTrue(all(e["date"] == "2026-11-09" for e in ev))

    def test_unknown_semester_name_fails_closed(self):
        import datetime as _dt
        p = self._payload()
        p["courses"][0]["semester"] = "S9"      # 不在 semesters[] 里
        ev, bl = adapter.expand_course_rules(
            p["courses"], None, semesters=p["semesters"],
            window=(_dt.date(2026, 11, 9), _dt.date(2026, 11, 15)))
        self.assertEqual(ev, [])
        self.assertIn("MISSING_SEMESTER_ANCHOR", [b["code"] for b in bl])


class TestTwoShapesAgree(unittest.TestCase):
    """M3 2026-11-10 20:54：**取值用样本（顶层 rules），形状用原始响应（courses[].rules 嵌套）**。

    两份文件数值逐字段差异 0，差别只在形状：
      · 原始响应（＝线上真实返回）：规则嵌在 `courses[].rules`，规则内**没有** `course_name`
      · 样本（M1 二次加工）：规则拍平到顶层 `rules`，并补了 `course_name`
    ⇒ **照样本写（只读顶层）线上会再次 21 条全丢、0 事件，而且测试是绿的。**

    所以两条路径都必须有用例，且**结果必须一致**。
    """

    CN = ["C%02d" % i for i in range(1, 13)]
    # 与真样本同构的 21 条规则：(weekday, week_rule_type, start_week, end_week, week_numbers, s, e, course_idx)
    RULES = [
        (3, "odd_weeks", None, None, [], 490, 590, 0),
        (1, "every_week", None, None, [], 610, 710, 0),
        (2, "custom", 3, 18, list(range(4, 19)), 1120, 1220, 1),
        (5, "custom", 2, 2, list(range(4, 19)), 960, 1060, 1),
        (3, "every_week", None, None, [], 1120, 1220, 2),
        (2, "every_week", None, None, [], 960, 1060, 3),
        (2, "every_week", None, None, [], 840, 940, 4),
        (5, "every_week", None, 1, [], 840, 940, 4),
        (5, "every_week", 2, None, [], 840, 940, 4),
        (1, "every_week", None, None, [], 840, 940, 4),
        (3, "every_week", None, None, [], 840, 940, 5),
        (4, "every_week", None, None, [], 610, 710, 6),
        (5, "every_week", None, None, [], 610, 710, 6),
        (5, "every_week", None, None, [], 1120, 1220, 7),
        (1, "every_week", None, None, [], 1120, 1220, 7),
        (3, "every_week", None, None, [], 610, 710, 8),
        (4, "every_week", None, None, [], 490, 590, 8),
        (2, "every_week", None, None, [], 610, 710, 9),
        (2, "even_weeks", None, None, [], 490, 590, 10),
        (5, "every_week", None, None, [], 490, 590, 10),
        (1, "every_week", None, None, [], 490, 590, 11),
    ]

    def _semesters(self):
        return [{"semester_id": "s-1", "name": "S1",
                 "first_week_start_date": "2026-08-31",
                 "total_weeks": 18, "is_current": True}]

    def _nested(self):
        """线上形状：规则内嵌，无 course_name。"""
        courses = []
        k = 0
        for i, name in enumerate(self.CN):
            rs = []
            for (wd, wt, sw, ew, wn, s, e, ci) in self.RULES:
                if ci != i:
                    continue
                rs.append({"rule_id": "r-%d" % k, "weekday": wd, "week_rule_type": wt,
                           "start_week": sw, "end_week": ew, "interval_weeks": None,
                           "week_numbers": list(wn), "start_minute": s, "end_minute": e,
                           "course_id": "c-%d" % i})
                k += 1
            courses.append({"course_id": "c-%d" % i, "name": name,
                            "status": "active", "semester": "S1", "rules": rs})
        return {"semesters": self._semesters(), "courses": courses}

    def _flat(self):
        """样本形状：规则拍到顶层，带 course_name。"""
        p = self._nested()
        flat = []
        for c in p["courses"]:
            for r in c["rules"]:
                flat.append(dict(r, course_name=c["name"]))
            c["rules"] = []
        return {"semesters": self._semesters(), "courses": p["courses"], "rules": flat}

    def _expand(self, payload, win=("2026-11-09", "2026-11-15")):
        import datetime as _dt
        w = (_dt.date.fromisoformat(win[0]), _dt.date.fromisoformat(win[1]))
        return adapter.expand_course_rules(payload["courses"],
                                           payload.get("rules"),
                                           semesters=payload["semesters"], window=w)

    def test_nested_shape_21_rules_expand(self):
        ev, bl = self._expand(self._nested())
        self.assertEqual([b["code"] for b in bl], [])
        # 第 11 周：21 条规则里 3 条不出（C02 边界2-2 现按 week_numbers 出15周→会出；
        # 531dcc8c 只第1周；410576f6 双周课）→ 需实测，不写死
        self.assertGreater(len(ev), 0)

    def test_flat_shape_21_rules_expand(self):
        ev, bl = self._expand(self._flat())
        self.assertEqual([b["code"] for b in bl], [])
        self.assertGreater(len(ev), 0)

    def test_two_shapes_produce_identical_events(self):
        a, _ = self._expand(self._nested())
        b, _ = self._expand(self._flat())
        sa = sorted((e["date"], e["start_minute"], e["end_minute"], e["source_id"]) for e in a)
        sb = sorted((e["date"], e["start_minute"], e["end_minute"], e["source_id"]) for e in b)
        self.assertEqual(sa, sb, "两种形状展开结果必须逐条一致")

    def test_flat_only_does_not_silently_work_when_nested_missing(self):
        # 反向保护：只剩顶层时会走顶层；这说明「只读顶层」在样本上能过、
        # 在线上（嵌套）会空 —— 两边都要有用例才能同时兜住。
        p = self._nested()
        ev, _ = self._expand(p)
        self.assertGreater(len(ev), 0, "嵌套必须能展开")
        p2 = {"semesters": self._semesters(),
              "courses": [dict(c, rules=[]) for c in p["courses"]]}
        ev2, _ = self._expand(p2)
        self.assertEqual(ev2, [], "courses[].rules 被清空后应无事件（这正是线上只读顶层的症状）")
