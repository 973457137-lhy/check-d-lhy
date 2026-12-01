#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""脱敏 fixtures —— 全部字段形状严格对齐 supabase/migrations 的真实 DDL。

脱敏说明
    · 所有 id 使用固定假 UUID，不含任何真实用户数据；
    · 姓名/课程名为示意文本；
    · **不得**把这些行当作 App 真实读取结果，它们是 row-shape 测试素材。
"""

MONDAY = "2026-09-07"          # 第 1 周周一（测试用锚点；真实值在 public.semesters.first_week_start_date）

USER = "00000000-0000-4000-8000-000000000001"


def course(cid, name, *, semester="2026-2027-1", semester_id=None,
           status="active", deleted_at=None):
    return {"id": cid, "user_id": USER, "name": name, "color": 1, "semester": semester,
            "semester_id": semester_id,
            "status": status, "sync_version": 1, "deleted_at": deleted_at}


def rule(rid, cid, *, weekday=4, week_rule_type="everyWeek", start_week=1, end_week=None,
         interval_weeks=None, week_numbers=None, starts_at_minute=480, ends_at_minute=580,
         deleted_at=None):
    return {"id": rid, "course_id": cid, "user_id": USER, "weekday": weekday,
            "week_rule_type": week_rule_type, "start_week": start_week, "end_week": end_week,
            "interval_weeks": interval_weeks, "week_numbers": week_numbers or [],
            "section_ids": [], "starts_at_minute": starts_at_minute,
            "ends_at_minute": ends_at_minute, "deleted_at": deleted_at}


def task(tid, name, *, type_="long_term", status="active", deleted_at=None):
    return {"id": tid, "user_id": USER, "name": name, "type": type_, "color": 1,
            "status": status, "notes": None, "sync_version": 1, "deleted_at": deleted_at}


def long_term(tid, *, check_mode="timer", target_duration_seconds=1800, target_days=None):
    return {"task_id": tid, "user_id": USER, "check_mode": check_mode,
            "target_duration_seconds": target_duration_seconds,
            "target_days": target_days, "holiday_pause": False, "tag_id": None,
            "reminder_time": None}


def schedule(tid, *, schedule_type="daily", weekdays=None, starts_on="2026-09-07", ends_on=None,
             deleted_at=None):
    return {"id": "sched-" + tid[:8], "task_id": tid, "user_id": USER,
            "schedule_type": schedule_type, "weekdays": weekdays or [],
            "starts_on": starts_on, "ends_on": ends_on, "deleted_at": deleted_at}


def one_time(tid, *, due_date=None, due_at=None, planned_date=None, available_from=None,
             scheduled_at="2026-11-09T20:00:00+08:00", deleted_at=None):
    return {"task_id": tid, "user_id": USER, "scheduled_at": scheduled_at,
            "remind_before_minutes": None, "completed_at": None,
            "available_from": available_from, "planned_date": planned_date,
            "due_date": due_date, "due_at": due_at, "deleted_at": deleted_at}


def override(oid, item_type, item_id, local_date, action, *, start=None, end=None, deleted_at=None):
    return {"id": oid, "user_id": USER, "item_type": item_type, "item_id": item_id,
            "local_date": local_date, "action": action, "planned_start_minute": start,
            "planned_end_minute": end, "reminder_minute_of_day": None,
            "target_duration_seconds": None, "temporary_classroom": None,
            "notes": None, "deleted_at": deleted_at}


C_MATH = "11111111-1111-4111-8111-111111111111"
R_MATH = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
C_OLD = "22222222-2222-4222-8222-222222222222"

T_WORD = "33333333-3333-4333-8333-333333333333"
T_ALG = "44444444-4444-4444-8444-444444444444"
T_REPORT = "55555555-5555-4555-8555-555555555555"
T_LAB = "66666666-6666-4666-8666-666666666666"
T_GONE = "77777777-7777-4777-8777-777777777777"



def semester(sid="55555555-5555-4555-8555-555555555555", *, is_current=True,
             first_week_start_date=None, total_weeks=18, deleted_at=None, name="大二上学期"):
    """`public.semesters` 的一行（真实列名，见 stage_14 对齐迁移 L49）。"""
    return {
        "id": sid, "name": name,
        "first_week_start_date": first_week_start_date or MONDAY,
        "total_weeks": total_weeks,
        "is_current": is_current,
        "deleted_at": deleted_at,
    }

def base_payload():
    """一学期、两门课（一门已归档）、四项任务（一项已软删、一项已暂停）。"""
    return {
        "courses": [course(C_MATH, "离散数学"), course(C_OLD, "旧课", status="archived")],
        "course_rules": [rule(R_MATH, C_MATH, weekday=4, week_rule_type="everyWeek",
                              start_week=1, end_week=16)],
        "tasks": [
            task(T_WORD, "背单词"),
            task(T_ALG, "线性代数复习"),
            task(T_REPORT, "完成实验报告", type_="one_time"),
            task(T_LAB, "实验课作业", type_="one_time"),
            task(T_GONE, "已删除任务", deleted_at="2026-10-01T00:00:00+08:00"),
        ],
        "long_term": [long_term(T_WORD, check_mode="timer", target_duration_seconds=1800),
                      long_term(T_ALG, check_mode="simple", target_duration_seconds=None)],
        "schedules": [schedule(T_WORD, schedule_type="daily", starts_on="2026-09-07"),
                      schedule(T_ALG, schedule_type="custom", weekdays=[1, 3, 5],
                               starts_on="2026-09-07")],
        "one_time": [one_time(T_REPORT, due_date="2026-11-02"),
                     one_time(T_LAB, due_at="2026-11-10T18:00:00+08:00")],
        "overrides": [],
    }
