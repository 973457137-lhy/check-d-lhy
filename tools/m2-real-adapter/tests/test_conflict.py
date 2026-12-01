# -*- coding: utf-8 -*-
"""固定时段冲突判定的行为测试。

对应 M0 第 6 条：撞课必须拒绝写入并给替代建议。
"""

import unittest

import conflict


def ev(day, s, t, title="离散数学", kind="course", eid="c1", fixed=True):
    return {"date": day, "start_minute": s, "end_minute": t, "title": title,
            "event_type": kind, "source_id": eid, "fixed": fixed}


DAY = "2026-11-12"


class TestAllowed(unittest.TestCase):
    def test_空档放得下(self):
        r = conflict.check_fixed_slot_conflict(
            [ev(DAY, 480, 580)], day=DAY, start_minute=600, end_minute=660)
        self.assertTrue(r["allowed"])
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(r["suggested_slots"], [])

    def test_首尾相接不算冲突(self):
        r = conflict.check_fixed_slot_conflict(
            [ev(DAY, 480, 580)], day=DAY, start_minute=580, end_minute=640)
        self.assertTrue(r["allowed"], r)

    def test_无任何固定事项(self):
        r = conflict.check_fixed_slot_conflict([], day=DAY, start_minute=480, end_minute=540)
        self.assertTrue(r["allowed"])


class TestConflict(unittest.TestCase):
    def test_撞课被拒并给出原因(self):
        r = conflict.check_fixed_slot_conflict(
            [ev(DAY, 480, 580)], day=DAY, start_minute=540, end_minute=600)
        self.assertFalse(r["allowed"])
        self.assertEqual(len(r["conflicts"]), 1)
        self.assertEqual(r["conflicts"][0]["overlap_minutes"], 40)
        self.assertIn("离散数学", r["reason"])

    def test_完全包含也算冲突(self):
        r = conflict.check_fixed_slot_conflict(
            [ev(DAY, 480, 580)], day=DAY, start_minute=470, end_minute=600)
        self.assertFalse(r["allowed"])

    def test_与已排块冲突(self):
        r = conflict.check_fixed_slot_conflict(
            [], day=DAY, start_minute=600, end_minute=660,
            existing_blocks=[{"start_minute": 630, "end_minute": 690, "kind": "task"}])
        self.assertFalse(r["allowed"])
        self.assertEqual(r["conflicts"][0]["kind"], "task")

    def test_别的日期的事项不影响(self):
        r = conflict.check_fixed_slot_conflict(
            [ev("2026-11-13", 480, 580)], day=DAY, start_minute=480, end_minute=540)
        self.assertTrue(r["allowed"])


class TestWindow(unittest.TestCase):
    def test_超出窗口被拒(self):
        r = conflict.check_fixed_slot_conflict(
            [], day=DAY, start_minute=420, end_minute=480,
            day_start_minute=480, day_end_minute=1320)
        self.assertFalse(r["allowed"])
        self.assertIn("超出", r["reason"])

    def test_窗口刚好贴边可以(self):
        r = conflict.check_fixed_slot_conflict(
            [], day=DAY, start_minute=480, end_minute=540,
            day_start_minute=480, day_end_minute=1320)
        self.assertTrue(r["allowed"])


class TestAlternatives(unittest.TestCase):
    def test_给出最近的可落位置(self):
        # 08:00–09:40 有课，提议 09:00–09:30 撞课；替代应在 09:40 之后
        r = conflict.check_fixed_slot_conflict(
            [ev(DAY, 480, 580)], day=DAY, start_minute=540, end_minute=570)
        self.assertFalse(r["allowed"])
        self.assertTrue(r["suggested_slots"])
        self.assertGreaterEqual(r["suggested_slots"][0]["start_minute"], 580)

    def test_替代不与任何事项重叠(self):
        fixed = [ev(DAY, 480, 580), ev(DAY, 600, 660, title="大学英语", eid="c2")]
        r = conflict.check_fixed_slot_conflict(
            fixed, day=DAY, start_minute=540, end_minute=600)
        for s in r["suggested_slots"]:
            for item in fixed:
                self.assertFalse(s["start_minute"] < item["end_minute"]
                                 and item["start_minute"] < s["end_minute"], s)

    def test_排满时无替代但仍是拒绝(self):
        fixed = [ev(DAY, 480, 1320, title="全天集训")]
        r = conflict.check_fixed_slot_conflict(
            fixed, day=DAY, start_minute=600, end_minute=660)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["suggested_slots"], [])

    def test_替代数量受上限约束(self):
        r = conflict.check_fixed_slot_conflict(
            [ev(DAY, 480, 580)], day=DAY, start_minute=540, end_minute=570,
            max_alternatives=2)
        self.assertLessEqual(len(r["suggested_slots"]), 2)


class TestBadInput(unittest.TestCase):
    def test_起止颠倒报参数错(self):
        with self.assertRaises(conflict.SlotConflict):
            conflict.check_fixed_slot_conflict([], day=DAY, start_minute=600, end_minute=540)

    def test_日期格式错报参数错(self):
        with self.assertRaises(conflict.SlotConflict):
            conflict.check_fixed_slot_conflict([], day="2026/11/12",
                                               start_minute=480, end_minute=540)

    def test_窗口非时报参数错(self):
        with self.assertRaises(conflict.SlotConflict):
            conflict.check_fixed_slot_conflict([], day=DAY, start_minute=480, end_minute=540,
                                               day_start_minute=1320, day_end_minute=480)


if __name__ == "__main__":
    unittest.main()
