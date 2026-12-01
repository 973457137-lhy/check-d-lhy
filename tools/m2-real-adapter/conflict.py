# -*- coding: utf-8 -*-
"""写入前的固定时段冲突判定（M2 侧能力，供 M1 的写入 API 落库前调用）。

对应 M0 2026-11-10 03:22:36Z 第 6 条：
> 新增固定起止时间的任务/日程必须先检查所在日期与已固定课程及其他不可移动日程的重叠；
> 撞课则拒绝直接写入，并返回清楚的冲突原因与替代建议，不能静默覆盖课程或移动固定课。

**为什么不用改 Dart 引擎**：引擎的 `validate_schedule` 检查的是「已生成的提案」，
而这里要回答的是「还没写入的某一个时段能不能落」。两者输入不同，用一个纯函数更直接，
也避免再动一次冻结基线的哈希。

输入全部是**已经展开成具体日期**的数据（周次展开是适配层的职责，不在这里重复）。
"""

from __future__ import annotations

from datetime import date as _date

__all__ = ["check_fixed_slot_conflict", "SlotConflict"]


class SlotConflict(Exception):
    """入参不合法（不是业务冲突）。"""


def _hm(minutes: int) -> str:
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def _as_events(fixed_events, day: str):
    """挑出当天的不可移动事项，统一成 (start_min, end_min, 说明)。"""
    out = []
    for e in fixed_events or []:
        if e.get("date") != day:
            continue
        if e.get("fixed") is False:
            continue
        s, t = e.get("start_minute"), e.get("end_minute")
        if s is None or t is None:
            continue
        out.append({
            "start": int(s), "end": int(t),
            "kind": e.get("event_type") or "course",
            "id": e.get("source_id") or e.get("event_id"),
            "title": e.get("title") or "",
        })
    return out


def check_fixed_slot_conflict(
    fixed_events,
    *,
    day: str,
    start_minute: int,
    end_minute: int,
    day_start_minute: int = 480,
    day_end_minute: int = 1320,
    existing_blocks=None,
    max_alternatives: int = 3,
) -> dict:
    """判断某个固定时段能否落在指定日期。

    返回结构（**不抛业务异常**，调用方按 `allowed` 分支即可）：

        {
          "allowed": bool,
          "conflicts": [{"kind","id","title","start_minute","end_minute","overlap_minutes"}],
          "reason": str | None,          # allowed=False 时给一句人话
          "suggested_slots": [{"start_minute","end_minute"}],
          "checked": {"day","start_minute","end_minute","window"}
        }

    `existing_blocks` 是当天**已经排上的其他块**（可空），一并参与重叠判定——
    否则两个 Agent 任务会互相压在一起。
    """
    try:
        _date.fromisoformat(day)
    except ValueError:
        raise SlotConflict("day 必须是 YYYY-MM-DD，收到 %r" % day)
    if not (0 <= start_minute < end_minute <= 1440):
        raise SlotConflict("时段必须满足 0 <= start < end <= 1440，收到 %s–%s"
                           % (start_minute, end_minute))
    if day_start_minute >= day_end_minute:
        raise SlotConflict("可用窗口非法：%s–%s" % (day_start_minute, day_end_minute))

    busy = _as_events(fixed_events, day)
    for b in existing_blocks or []:
        s, t = b.get("start_minute"), b.get("end_minute")
        if s is None or t is None:
            continue
        busy.append({"start": int(s), "end": int(t),
                     "kind": b.get("kind") or "block",
                     "id": b.get("id"), "title": b.get("title") or ""})
    busy.sort(key=lambda x: x["start"])

    # 1) 是否越出可用窗口
    outside = start_minute < day_start_minute or end_minute > day_end_minute

    # 2) 是否与已有事项重叠（首尾相接不算冲突）
    conflicts = []
    for item in busy:
        if start_minute < item["end"] and item["start"] < end_minute:
            conflicts.append({
                "kind": item["kind"], "id": item["id"], "title": item["title"],
                "start_minute": item["start"], "end_minute": item["end"],
                "overlap_minutes": min(end_minute, item["end"]) - max(start_minute, item["start"]),
            })

    # 3) 找替代：在窗口内、避开全部已有事项，长度相同的最近空档
    duration = end_minute - start_minute
    free = []
    cursor = day_start_minute
    for item in busy:
        if item["start"] > cursor:
            free.append((cursor, min(item["start"], day_end_minute)))
        cursor = max(cursor, item["end"])
        if cursor >= day_end_minute:
            break
    if cursor < day_end_minute:
        free.append((cursor, day_end_minute))

    slots = []
    for f_start, f_end in free:
        if f_end - f_start >= duration:
            slots.append({"start_minute": f_start, "end_minute": f_start + duration})
    # 按与原提议的接近程度排序，取最近的几个
    slots.sort(key=lambda s: (abs(s["start_minute"] - start_minute), s["start_minute"]))

    allowed = not outside and not conflicts
    reason = None
    if outside:
        reason = ("时段 %s–%s 超出当天可用窗口 %s–%s"
                  % (_hm(start_minute), _hm(end_minute),
                     _hm(day_start_minute), _hm(day_end_minute)))
    elif conflicts:
        names = "、".join(sorted({c["title"] or c["kind"] for c in conflicts}))
        reason = "与「%s」时间重叠，不能直接写入" % names

    return {
        "allowed": allowed,
        "conflicts": conflicts,
        "reason": reason,
        "suggested_slots": slots[:max_alternatives] if not allowed else [],
        "checked": {
            "day": day,
            "start_minute": start_minute,
            "end_minute": end_minute,
            "window": [day_start_minute, day_end_minute],
        },
    }
