#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 sample input/output，供材料引用与 M1 联调对照。

运行：python tools/m2-real-adapter/demo.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import adapter  # noqa: E402
import fixtures as fx  # noqa: E402

WINDOW = ("2026-11-09", "2026-11-15")


def main():
    payload = fx.base_payload()
    payload["overrides"] = [
        fx.override("ov-skip", "course", fx.C_MATH, "2026-11-12", "skip"),
        fx.override("ov-task", "recurring", fx.T_WORD, "2026-11-10", "reschedule",
                    start=1140, end=1170),
    ]

    payload["semesters"] = [fx.semester()]
    out = adapter.adapt(payload, window=WINDOW,
                        now="2026-11-09")

    print("=" * 72)
    print("INPUT（脱敏 fixtures，行数）")
    print("=" * 72)
    for k, v in payload.items():
        print("  %-14s %d 行" % (k, len(v)))
    print("  semantics: 学期锚点取自 semesters.is_current.first_week_start_date = %s"
          % payload["semesters"][0]["first_week_start_date"])
    print("  行数: semesters 1 行（真实表 public.semesters，非外部参数）")
    print("  window         %s ~ %s" % WINDOW)

    print()
    print("=" * 72)
    print("OUTPUT.tasks")
    print("=" * 72)
    for t in out["tasks"]:
        print("  %-10s %-14s kind=%-9s duration=%-5s deadline=%s"
              % (t["task_id"][:8], t["name"], t["kind"], t["duration_minutes"],
                 t["deadline"]))
        if t["recurrence"]:
            print("             recurrence=%s weekdays=%s"
                  % (t["recurrence"]["schedule_type"], t["recurrence"]["weekdays"]))

    print()
    print("=" * 72)
    print("OUTPUT.fixed_events（课程展开，已应用单日例外）")
    print("=" * 72)
    for e in out["fixed_events"]:
        print("  %s %-6s %s-%s  %s  override=%s"
              % (e["date"], e["title"], e["start"][11:16], e["end"][11:16],
                 e["event_id"][-24:], e["applied_override_id"]))
    if not out["fixed_events"]:
        print("  （空 —— 11-12 被 skip 例外取消）")

    print()
    print("=" * 72)
    print("OUTPUT.blocked / warnings（缺口显式化，不假造）")
    print("=" * 72)
    for b in out["blocked"]:
        print("  BLOCKED  %-22s %s" % (b["code"], b.get("reason", "")[:44]))
    for w in out["warnings"]:
        print("  WARN     %-22s %s" % (w["code"], w.get("detail", w.get("task_id", ""))[:44]))
    if not out["blocked"] and not out["warnings"]:
        print("  （无）")

    print()
    print("=" * 72)
    print("冲突判断（课程 08:00–09:40 vs 两个候选块）")
    print("=" * 72)
    fixed = [{"event_id": "ev_x", "date": "2026-11-13", "start_minute": 480, "end_minute": 580}]
    clean = [{"block_id": "b-clean", "start": "2026-11-13T09:40:00+08:00",
              "start_minute": 580, "end_minute": 610}]
    dirty = [{"block_id": "b-dirty", "start": "2026-11-13T09:00:00+08:00",
              "start_minute": 540, "end_minute": 640}]
    print("  紧接课程结束的块 09:40 →", adapter.find_conflicts(clean, fixed) or "无冲突 ✅")
    print("  侵入课程的块   09:00 →", adapter.find_conflicts(dirty, fixed))

    print()
    print("=" * 72)
    print("OUTPUT.window_in_past =", out["window_in_past"],
          "| window =", out["window"])
    print("=" * 72)

    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "sample_output.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("已写出 sample_output.json")


if __name__ == "__main__":
    main()
