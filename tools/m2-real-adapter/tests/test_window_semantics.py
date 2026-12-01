#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""窗口语义与逾期单列（M0 2026-11-10T11:57:19Z 裁定1 乙口径）的回归测试。

运行：python -m unittest discover -s tools/m2-real-adapter/tests

为什么单列一套
--------------
M0 裁定五条，其中三条是「必须能分开表达」的语义题，不是字段映射：
  1. date_range 必须**实际参与筛选**（不能只在 data_window 回显）；
  2. 逾期任务**单列**，不得被引擎排进未来日期，也不得让前端误以为
     截止日属于查询窗口；
  3. 未设日期的 active 任务**不得无依据丢弃、也不得套用时间**；
  4. 「账号全量基线核对」与「窗口查询输出」是两个不同概念。

背景硬约束：M3 2026-11-10T11:57:29Z 已在代码层确认读取层 `date_range`
**不生效**（real_read.py head db5cb581：L347 传参、L354 只过滤
`deleted_at=is.null` + `status=in.(active)`、start/end 只在 L394/L434 回显），
所以「拿到的任务」是全集。本层必须自己再筛 —— 这套测试守的就是这个「再筛」。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import adapter  # noqa: E402
import fixtures as fx  # noqa: E402

WINDOW = ("2026-11-09", "2026-11-15")
NOW = "2026-11-10T20:00:00+08:00"


def payload(tasks, *, one_time_rows=(), schedule_rows=(), long_term_rows=()):
    """只给任务侧的最小 payload：课程侧留空，避免课程展开干扰断言。"""
    return {
        "tasks": list(tasks),
        "long_term": list(long_term_rows),
        "one_time": list(one_time_rows),
        "schedules": list(schedule_rows),
        "courses": [],
        "course_rules": [],
        "overrides": [],
    }


def by_id(items):
    return {t["task_id"]: t for t in items}


class TestOneTimeBuckets(unittest.TestCase):
    """一次性任务：截止/计划日 vs 窗口。"""

    def test_due_before_window_is_overdue_not_demand(self):
        p = payload(
            [fx.task("t1", "逾期报告", type_="one_time")],
            one_time_rows=[fx.one_time("t1", due_date="2026-11-02")],
        )
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual([t["task_id"] for t in out["demands"]], [])
        self.assertEqual(out["overdue_tasks"][0]["window_reason_code"],
                         "OVERDUE_BEFORE_WINDOW")
        # 全量基线里仍要看得到它 —— 逾期 ≠ 消失
        self.assertIn("t1", by_id(out["tasks"]))

    def test_overdue_detail_says_deadline_not_in_window(self):
        p = payload([fx.task("t1", "逾期报告", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-02")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        d = out["overdue_tasks"][0]["window_detail"]
        self.assertIn("不属于", d)
        self.assertIn("2026-11-02", d)

    def test_due_after_window_is_out_of_window_not_overdue(self):
        p = payload([fx.task("t1", "未来作业", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-20")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["overdue_tasks"], [])
        self.assertEqual(out["out_of_window_tasks"][0]["window_reason_code"],
                         "DEADLINE_AFTER_WINDOW")
        self.assertEqual(out["demands"], [])

    def test_due_inside_window_is_demand(self):
        p = payload([fx.task("t1", "本周要交", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-13")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual([t["task_id"] for t in out["demands"]], ["t1"])
        self.assertEqual(out["demands"][0]["window_reason_code"], "IN_WINDOW")

    def test_boundary_due_equals_window_start_and_end(self):
        # 边界必须 inclusively 落在窗口内：11-09 与 11-15 都是合法的一天。
        # 基准取窗口首日 07:00，此时两天都还没过。
        p = payload(
            [fx.task("t1", "首日", type_="one_time"), fx.task("t2", "末日", type_="one_time")],
            one_time_rows=[fx.one_time("t1", due_date="2026-11-09"),
                           fx.one_time("t2", due_date="2026-11-15")],
        )
        out = adapter.adapt(p, window=WINDOW, now="2026-11-09T07:00:00+08:00")
        self.assertEqual(sorted(t["task_id"] for t in out["demands"]), ["t1", "t2"])
        self.assertEqual(out["overdue_tasks"], [])

    def test_window_start_deadline_becomes_overdue_next_day(self):
        # 同一条 11-09 截止的任务，基准推到 11-10 就是逾期。
        # 这条钉住「窗口内 ≠ 可排」：窗口还包含 11-09，但那天已经过去了。
        p = payload([fx.task("t1", "首日", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-09")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["overdue_tasks"][0]["window_reason_code"],
                         "OVERDUE_BEFORE_WINDOW")

    def test_no_date_at_all_is_undated_not_silently_dropped(self):
        p = payload([fx.task("t1", "无日期杂事", type_="one_time")],
                    one_time_rows=[fx.one_time("t1")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["undated_tasks"][0]["window_reason_code"], "NO_DATE_AT_ALL")
        # 不得套用时间：deadline/planned 都保持 None
        t = by_id(out["undated_tasks"])["t1"]
        self.assertIsNone(t["deadline"])
        self.assertIsNone(t["planned_date"])

    def test_planned_date_past_but_deadline_future_is_not_overdue(self):
        # 计划日过了、截止没过 = 「待重排」，不是逾期。
        # 把这种判成逾期，用户会去改截止日期，而该改的是计划日。
        # 也不能丢：截止还允许做，应进本窗口但带 RESCHEDULED 原因码。
        p = payload([fx.task("t1", "待重排", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-20",
                                               planned_date="2026-11-05")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["overdue_tasks"], [])
        self.assertEqual([t["task_id"] for t in out["demands"]], ["t1"])
        self.assertEqual(out["demands"][0]["window_reason_code"],
                         "PLANNED_BEFORE_WINDOW_RESCHEDULED")
        self.assertIn("待重排", out["demands"][0]["window_detail"])

    def test_available_from_after_window_is_out_of_window(self):
        p = payload([fx.task("t1", "下周才可做", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-13",
                                               available_from="2026-11-18")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["out_of_window_tasks"][0]["window_reason_code"],
                         "AVAILABLE_FROM_AFTER_WINDOW")

    def test_rescheduled_branch_carries_semantics_dispute(self):
        # 「无截止、计划日已过」这一形状双方口径不同：
        # M1 的 real_read._classify_task（053b9812 L392-394）判 overdue，我判 in_window，
        # 同一份数据差 1 条可排。M0 20:47 +08 已把此类语义冻结到答辩后。
        # 冻结期内**不改归属**，但必须把分歧随结果一起带出来，
        # 否则别人拿到 2/3/0/0 只会认为我算错，无从知道这是两种口径。
        # 本用例同时钉住两件事：归属不变（不改行为）+ 分歧可审计。
        p = payload([fx.task("t1", "无截止但计划日已过", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date=None,
                                               planned_date="2026-09-24")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual([t["task_id"] for t in out["demands"]], ["t1"])  # 归属不变
        d = out["demands"][0]
        self.assertEqual(d["window_reason_code"], "PLANNED_BEFORE_WINDOW_RESCHEDULED")
        sd = d.get("semantics_dispute") or {}
        self.assertEqual(sd.get("code_semantics"), "overdue")
        self.assertEqual(sd.get("local_semantics"), "in_window")
        self.assertIn("frozen_until", sd)

    def test_normal_in_window_task_has_no_dispute_note(self):
        # 反向保护：普通窗口内任务不该背这面旗，否则每条都带一段说明等于噪音。
        p = payload([fx.task("t1", "正常任务", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-13",
                                               planned_date="2026-11-12")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertIsNone(out["demands"][0].get("semantics_dispute"))


class TestRecurringBuckets(unittest.TestCase):
    """周期任务：规则与窗口的交集。"""

    def test_weekday_in_window_is_demand(self):
        p = payload([fx.task("r1", "周三读书")],
                    long_term_rows=[fx.long_term("r1")],
                    schedule_rows=[fx.schedule("r1", schedule_type="custom", weekdays=[3])])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual([t["task_id"] for t in out["demands"]], ["r1"])
        # 11-09(一)~11-15(日) 只有一个周三 11-11
        self.assertEqual(out["demands"][0]["window_occurrences"], ["2026-11-11"])

    def test_missing_schedule_row_is_undated_and_asks(self):
        p = payload([fx.task("r1", "缺规则复习")],
                    long_term_rows=[fx.long_term("r1")],
                    schedule_rows=[])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["undated_tasks"][0]["window_reason_code"],
                         "MISSING_SCHEDULE_ROW")

    def test_recurrence_ended_before_window(self):
        p = payload([fx.task("r1", "已结束")],
                    long_term_rows=[fx.long_term("r1")],
                    schedule_rows=[fx.schedule("r1", schedule_type="daily",
                                               starts_on="2026-09-07",
                                               ends_on="2026-10-31")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["out_of_window_tasks"][0]["window_reason_code"],
                         "RECURRENCE_ENDED_BEFORE_WINDOW")
        self.assertEqual(out["overdue_tasks"], [])

    def test_recurrence_starts_after_window(self):
        p = payload([fx.task("r1", "以后才开始")],
                    long_term_rows=[fx.long_term("r1")],
                    schedule_rows=[fx.schedule("r1", schedule_type="daily",
                                               starts_on="2026-12-01")])
        out = adapter.adapt(p, window=WINDOW, now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["out_of_window_tasks"][0]["window_reason_code"],
                         "RECURRENCE_STARTS_AFTER_WINDOW")

    def test_narrow_window_without_its_weekday(self):
        # 窗口 11-09(一)~11-10(二)，任务只在周三 → 本窗口不该出现（不是逾期）
        p = payload([fx.task("r1", "周三读书")],
                    long_term_rows=[fx.long_term("r1")],
                    schedule_rows=[fx.schedule("r1", schedule_type="custom", weekdays=[3])])
        out = adapter.adapt(p, window=("2026-11-09", "2026-11-10"), now=NOW)
        self.assertEqual(out["demands"], [])
        self.assertEqual(out["out_of_window_tasks"][0]["window_reason_code"],
                         "NO_OCCURRENCE_IN_WINDOW")


class TestTwoConceptsStaySeparate(unittest.TestCase):
    """M0 第 5 条：全量基线核对 与 窗口查询输出 是两个概念，不能混。"""

    def _mixed(self):
        return payload(
            [fx.task("t1", "逾期", type_="one_time"),
             fx.task("t2", "本周", type_="one_time"),
             fx.task("t3", "无日期", type_="one_time")],
            one_time_rows=[fx.one_time("t1", due_date="2026-11-02"),
                           fx.one_time("t2", due_date="2026-11-13"),
                           fx.one_time("t3")],
        )

    def test_baseline_mode_without_window_does_not_filter(self):
        out = adapter.adapt(self._mixed(), window=None, now=NOW)
        self.assertEqual(out["query_mode"], "baseline")
        self.assertEqual(len(out["tasks"]), 3)
        self.assertEqual(len(out["demands"]), 3)      # 无窗口 ⇒ 不判归属
        self.assertEqual(out["overdue_tasks"], [])
        self.assertEqual({t["window_reason_code"] for t in out["tasks"]}, {"NO_WINDOW"})

    def test_window_mode_keeps_full_list_but_filters_demands(self):
        out = adapter.adapt(self._mixed(), window=WINDOW, now=NOW)
        self.assertEqual(out["query_mode"], "window_query")
        self.assertEqual(len(out["tasks"]), 3)         # 全量仍在
        self.assertEqual([t["task_id"] for t in out["demands"]], ["t2"])
        self.assertEqual(out["window_summary"]["total_active"], 3)
        self.assertEqual(out["window_summary"]["in_window"], 1)
        self.assertEqual(out["window_summary"]["overdue"], 1)
        self.assertEqual(out["window_summary"]["undated"], 1)

    def test_no_task_is_lost_across_buckets(self):
        # 分桶的硬要求：4 桶相加必须等于全量，不允许有任何任务凭空消失
        out = adapter.adapt(self._mixed(), window=WINDOW, now=NOW)
        total = (len(out["demands"]) + len(out["overdue_tasks"])
                 + len(out["out_of_window_tasks"]) + len(out["undated_tasks"]))
        self.assertEqual(total, len(out["tasks"]))

    def test_why_not_scheduled_is_answerable(self):
        # 每个非窗口内的任务都必须能回答「为什么这周没有它」
        out = adapter.adapt(self._mixed(), window=WINDOW, now=NOW)
        for t in (out["overdue_tasks"] + out["out_of_window_tasks"] + out["undated_tasks"]):
            self.assertTrue(t.get("window_detail"), t["task_id"])
            self.assertNotEqual(t.get("window_reason_code"), "IN_WINDOW")


class TestOverdueReferenceTime(unittest.TestCase):
    """逾期基准必须显式：给 now 用 now，没给就用窗口起点，且写明。"""

    def test_now_drives_overdue_judgement(self):
        # 截止 11-12，窗口 11-09~11-15：
        #   now=11-10 → 未逾期，进窗口
        #   now=11-14 → 已逾期（同一天窗口内也可能逾期）
        p = payload([fx.task("t1", "11-12 交", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-12")])
        early = adapter.adapt(p, window=WINDOW, now="2026-11-10T09:00:00+08:00")
        late = adapter.adapt(p, window=WINDOW, now="2026-11-14T09:00:00+08:00")
        self.assertEqual([t["task_id"] for t in early["demands"]], ["t1"])
        self.assertEqual([t["task_id"] for t in late["overdue_tasks"]], ["t1"])

    def test_without_now_falls_back_to_window_start_and_says_so(self):
        p = payload([fx.task("t1", "逾期", type_="one_time")],
                    one_time_rows=[fx.one_time("t1", due_date="2026-11-02")])
        out = adapter.adapt(p, window=WINDOW, now=None)
        self.assertEqual(len(out["overdue_tasks"]), 1)
        self.assertIn("window_start", out["overdue_tasks"][0]["window_detail"])


class TestClassificationIsPure(unittest.TestCase):
    """classify_task_window 是纯函数：同样的输入必须给同样的输出。"""

    def test_same_input_same_output(self):
        t = {"task_id": "x", "kind": "one_time",
             "deadline": {"kind": "date_only", "date": "2026-11-02"},
             "planned_date": None, "available_from": None}
        a = adapter.classify_task_window(t, (adapter._d("2026-11-09"),
                                             adapter._d("2026-11-15")), NOW)
        b = adapter.classify_task_window(t, (adapter._d("2026-11-09"),
                                             adapter._d("2026-11-15")), NOW)
        self.assertEqual(a, b)

    def test_unknown_kind_is_not_silently_in_window(self):
        # 保险丝：新增 kind 却忘了分类时，不能默认算「窗口内」被排进日历
        t = {"task_id": "x", "kind": "future_kind"}
        cls = adapter.classify_task_window(t, (adapter._d("2026-11-09"),
                                               adapter._d("2026-11-15")), NOW)
        self.assertNotEqual(cls["bucket"], "in_window")


class TestReasonCodeRegistry(unittest.TestCase):
    """所有实际吐出的原因码必须已在 BUCKET_REASONS 里登记。

    这条防的是「代码加了新分支、文档/常量没跟上」——上一轮的教训：
    文案与代码不同源时，读者会按文案算预期，再断言引擎有问题。
    """

    def _all_codes(self):
        cases = [
            payload([fx.task("a", "逾期", type_="one_time")],
                    one_time_rows=[fx.one_time("a", due_date="2026-11-02")]),
            payload([fx.task("b", "未来", type_="one_time")],
                    one_time_rows=[fx.one_time("b", due_date="2026-11-20")]),
            payload([fx.task("c", "无日期", type_="one_time")],
                    one_time_rows=[fx.one_time("c")]),
            payload([fx.task("d", "本周", type_="one_time")],
                    one_time_rows=[fx.one_time("d", due_date="2026-11-13")]),
            payload([fx.task("e", "待重排", type_="one_time")],
                    one_time_rows=[fx.one_time("e", due_date="2026-11-20",
                                               planned_date="2026-11-05")]),
            payload([fx.task("f", "下周可做", type_="one_time")],
                    one_time_rows=[fx.one_time("f", due_date="2026-11-13",
                                               available_from="2026-11-18")]),
            payload([fx.task("g", "缺规则")], long_term_rows=[fx.long_term("g")]),
            payload([fx.task("h", "已结束")], long_term_rows=[fx.long_term("h")],
                    schedule_rows=[fx.schedule("h", ends_on="2026-10-31")]),
            payload([fx.task("i", "以后")], long_term_rows=[fx.long_term("i")],
                    schedule_rows=[fx.schedule("i", starts_on="2026-12-01")]),
            payload([fx.task("j", "周三")], long_term_rows=[fx.long_term("j")],
                    schedule_rows=[fx.schedule("j", schedule_type="custom", weekdays=[3])]),
        ]
        codes = set()
        for p in cases:
            out = adapter.adapt(p, window=WINDOW, now=NOW)
            for t in out["tasks"]:
                codes.add(t["window_reason_code"])
        # NO_OCCURRENCE 需要窄窗口才出得来
        out = adapter.adapt(cases[-1], window=("2026-11-09", "2026-11-10"), now=NOW)
        codes.add(out["tasks"][0]["window_reason_code"])
        # 未给窗口
        codes.add(adapter.adapt(cases[0], window=None, now=NOW)["tasks"][0]["window_reason_code"])
        return codes

    def test_every_emitted_code_is_registered(self):
        declared = set(adapter.BUCKET_REASONS)
        emitted = self._all_codes()
        self.assertTrue(emitted.issubset(declared),
                        "未登记的原因码：%s" % sorted(emitted - declared))

    def test_bucket_names_are_declared(self):
        self.assertEqual(set(adapter.TASK_BUCKETS),
                         {"in_window", "overdue", "out_of_window", "undated", "unclassified"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
