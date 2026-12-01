#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""REAL 数据 → 日程建议 的落地流水线（M2 侧）。

对应 M0 2026-11-10 03:12:39Z《REAL 真实连接为校赛硬目标》里点名 M2 的那条：

> 【M2】即刻与 M1 完成 semesters、课程规则、daily overrides 与任务数据契约接线，
> 优先让真实已同步任务和课程能够生成日程建议；若 REAL-READ 已通而排程暂缺，
> 可独立交 REAL 数据摘要和 MOCK 排程，**不要混充**。

输入：M1 `get_calendar_events` 的**原始输出 JSON**（一个文件）。
输出：
  1. `SUMMARY` —— 真实数据摘要（各表行数、学期锚点、source 标注、blocked 汇总）
  2. `PROPOSAL` —— 用 M2 引擎（逐日驱动）算出的日程建议
  3. `ARTIFACTS` —— 两个 JSON 文件，可直接贴进证据链

三条硬规矩（都是被现实教育出来的）
----------------------------------
* **不回退 MOCK**：真实数据为空 → 直接失败退出，绝不偷偷用演示数据顶上。
* **source 标注**：输出里带 `source=real`，MOCK 的产物永远是 `source=mock`，两者不混。
* **缺口不猜**：学期锚点缺失 / 课程指向未知学期 / 窗口在过去，都进 `blocked` 并计数。

用法
----
    export PATH="/e/flutter/bin:$PATH"
    dart run tools/m2-engine/bin/serve.dart            # 终端 1
    python docs/scheduler/tools/real-pipeline.py real_input.json \
        --window 2026-11-09:2026-11-15 --now 2026-11-10T09:00:00+08:00 \
        --out-dir .workbuddy/tmp/real-run

退出码 0 = 流水线跑通且产出非空；2 = 真实数据为空（拒绝回退 MOCK）；1 = 其他失败。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "tools", "m2-real-adapter"))

import adapter  # noqa: E402

ENGINE_URL = os.environ.get("M2_ENGINE_URL", "http://127.0.0.1:8787").rstrip("/")
DAY_LO, DAY_HI = 480, 1320          # 08:00–22:00

# 各表的「行数字段」——用于摘要，不去猜 M1 的具体命名
COUNT_KEYS = ("tasks", "courses", "course_rules", "course_schedule_rules",
              "long_term", "schedules", "one_time", "daily_overrides", "overrides",
              "semesters", "semester_blocked", "events")


def _hm(m: int) -> str:
    return "%02d:%02d" % (m // 60, m % 60)


def call_engine(inp: dict) -> dict:
    body = json.dumps({"input": inp}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENGINE_URL + "/generate_schedule", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            doc = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise SystemExit("引擎拒收（HTTP %s）：%s"
                         % (exc.code, exc.read().decode("utf-8", "replace")[:500]))
    except urllib.error.URLError as exc:
        raise SystemExit("连不上引擎 %s：%s" % (ENGINE_URL, exc))
    if not doc.get("ok"):
        raise SystemExit("引擎返回失败：%s" % json.dumps(doc, ensure_ascii=False)[:400])
    return doc["proposal"]


def due_on(rec: dict | None, day: str) -> bool | None:
    """周期任务在这一天是否应当出现。缺规则返回 None（未知，不是 False）。

    F-A（2026-11-10 变异实验 §3.3）：此前 `to_engine_input` 把每个任务都塞进
    每一天的 demands，**从不读 recurrence** —— 实测「工作日」任务被排到
    11-14（周六）、11-15（周日），App 那两天不显示这条任务，日程建议却给了它
    一个时段，演示现场会被看成 bug。同一处还丢了 starts_on / ends_on。
    """
    if not rec:
        return None
    try:
        wd = date.fromisoformat(day).isoweekday()
    except ValueError:
        return None
    wds = rec.get("weekdays") or []
    if wds and wd not in wds:
        return False
    if rec.get("starts_on") and day < rec["starts_on"]:
        return False
    if rec.get("ends_on") and day > rec["ends_on"]:
        return False
    return True


def to_engine_input(inter: dict, day: str, now: str, base_version: str,
                    skip_tasks: set | None = None,
                    gate_note: list | None = None) -> dict:
    fixed = [
        {"owner_id": e["source_id"], "owner_type": e.get("event_type") or "course",
         "title": e.get("title"), "start_at": e["start"], "end_at": e["end"]}
        for e in inter["fixed_events"]
        if e.get("date") == day and e.get("fixed")
    ]
    demands = []
    skip_tasks = skip_tasks or set()
    # 只喂 `demands`（= 适配层判定的 in_window），不喂 `tasks`（= 全量 active）。
    # M0 2026-11-10T11:57:19Z 裁定1：逾期任务「不能被引擎误排进未来日期」。
    # 全量里含逾期、窗口外、无日期三类，喂进去等于让引擎替用户决定日期。
    for t in (inter.get("demands") if "demands" in inter else inter["tasks"]):
        if t["task_id"] in skip_tasks:
            continue
        if t["kind"] != "one_time":
            # 周期任务按 recurrence 门控（F-A）：窗口内不该出现的那天不动它。
            # 注意「缺规则」这一态已上移到适配层处理 —— 缺 task_schedules 的周期任务
            # 会被分到 `undated_tasks`，压根不在 demands 里，所以这里 `dn is None`
            # 只是兜底（例如调用方手工传入 demands）。文案不再声称「按每天交给引擎」。
            dn = due_on(t.get("recurrence"), day)
            if dn is False:
                # 记下来，供「为什么这天没有它」的可解释性使用
                if gate_note is not None:
                    gate_note.append({"task_id": t["task_id"], "day": day,
                                      "reason": "RECURRENCE_NOT_DUE"})
                continue
            if dn is None and gate_note is not None:
                gate_note.append({"task_id": t["task_id"], "day": day,
                                  "reason": "MISSING_SCHEDULE_ROW"})
        d = {"task_id": t["task_id"],
             "title": t.get("name") or t.get("title") or t["task_id"],
             "task_kind": t["kind"]}
        if t.get("duration_minutes"):
            d["target_duration_seconds"] = int(t["duration_minutes"]) * 60
        if t.get("deadline"):
            dl = t["deadline"]
            # 契约要 instant；库里 available_from 是 date
            if dl.get("kind") == "date_only" and dl.get("date"):
                d["deadline"] = {"kind": "date_only", "date": dl["date"]}
            elif dl.get("kind") == "exact" and (dl.get("at") or dl.get("value")):
                d["deadline"] = {"kind": "exact", "at": dl.get("at") or dl.get("value")}
        af = t.get("available_from")
        if af:
            d["available_from"] = af if "T" in af else af + "T00:00:00+08:00"
        demands.append(d)
    return {
        "now": now,
        "horizon_start": "%sT%s:00+08:00" % (day, _hm(DAY_LO)),
        "horizon_end": "%sT%s:00+08:00" % (day, _hm(DAY_HI)),
        "base_version": base_version,
        "timezone": "Asia/Shanghai",
        "preferences": {"day_start_minute": DAY_LO, "day_end_minute": DAY_HI,
                        "minimum_block_minutes": 30},
        "availability": [{"start_at": "%sT%s:00+08:00" % (day, _hm(DAY_LO)),
                          "end_at": "%sT%s:00+08:00" % (day, _hm(DAY_HI))}],
        "fixed_blocks": fixed,
        "demands": demands,
    }


def find_block_course_overlaps(blocks: list, fixed_events: list) -> list:
    """产物块与固定课程的重叠。半开区间，首尾相接不算（与契约 §5 同口径）。

    抽成独立函数是为了能单测：端到端很难触发，因为引擎自己就会避开 fixed_blocks
    （实测 10 小时任务在当前窗口下直接判 WINDOW_INSUFFICIENT，压根不出块）。
    这道闸兜的不是「引擎现在有 bug」，而是：
      * 引擎未来回归（固定块被忽略）；
      * 按天驱动时日期切错（把 A 日的课程配给 B 日的块）；
      * 上游把 fixed_events 过滤空了却仍出件。
    这三种都不会让引擎报错，只会安静地把块排在课上。
    """
    by_date = {}
    for e in fixed_events:
        by_date.setdefault(e.get("date"), []).append(e)
    out = []
    for b in blocks:
        try:
            day = str(b["start_at"])[:10]
            bs = int(b["start_at"][11:13]) * 60 + int(b["start_at"][14:16])
            be = int(b["end_at"][11:13]) * 60 + int(b["end_at"][14:16])
        except (KeyError, ValueError, TypeError):
            continue
        for e in by_date.get(day, []):
            if bs < int(e["end_minute"]) and int(e["start_minute"]) < be:
                out.append({
                    "task_id": b.get("task_id"), "date": day,
                    "block": [str(b["start_at"])[11:16], str(b["end_at"])[11:16]],
                    "course": e.get("title"),
                    "course_span": ["%02d:%02d" % (int(e["start_minute"]) // 60, int(e["start_minute"]) % 60),
                                    "%02d:%02d" % (int(e["end_minute"]) // 60, int(e["end_minute"]) % 60)],
                })
    return out


def overdue_in_demands(demands: list, now: str) -> list:
    """找出「已过截止却仍在 demands 里」的任务。正常应为空。

    抽成纯函数是同一课：端到端里几乎触发不了，因为适配层已经把它们分到
    `overdue_tasks` 了。这道闸兜的是三种**不会报错**的情形：
      * 有人绕过适配层直接 handcraft demands；
      * 适配层未来回归 / 新增 kind 时忘了分类；
      * `now` 与窗口口径不一致（例如拿窗口末当今天用）。

    判据只认 `deadline`，不看 planned_date —— 计划日过了但截止未过，那是「待重排」。
    """
    from datetime import datetime as _dt
    try:
        now_dt = _dt.fromisoformat(now)
    except (TypeError, ValueError):
        return [{"task_id": None, "code": "BAD_NOW", "detail": "now 无法解析：%r" % (now,)}]
    out = []
    for t in demands or []:
        dl = t.get("deadline") or {}
        when = None
        if dl.get("kind") == "exact" and dl.get("at"):
            when = _dt.fromisoformat(dl["at"])
        elif dl.get("kind") == "date_only" and dl.get("date"):
            when = _dt.fromisoformat(dl["date"] + "T23:59:59+08:00")
        if when is not None and when < now_dt:
            out.append({
                "task_id": t.get("task_id"),
                "deadline": dl.get("at") or dl.get("date"),
                "code": "OVERDUE_IN_DEMANDS",
                "detail": "截止 %s 早于 now %s，不得进排程" % (when.isoformat(), now),
            })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="get_calendar_events 的原始输出 JSON")
    ap.add_argument("--window", default=None, help="起:止，如 2026-11-09:2026-11-15")
    ap.add_argument("--now", required=True, help="调度基准时刻，带 +08:00")
    ap.add_argument("--out-dir", default=".workbuddy/tmp/real-run")
    args = ap.parse_args()

    raw = json.load(open(args.input, encoding="utf-8"))
    # M1 可能把 payload 包在 data 里
    payload = raw.get("data") if isinstance(raw.get("data"), dict) else raw

    print("=" * 66)
    print("REAL 数据摘要（source=real，未做任何 MOCK 回退）")
    print("=" * 66)
    counts = {}
    for k in COUNT_KEYS:
        v = payload.get(k)
        if isinstance(v, list):
            counts[k] = len(v)
            print("  %-22s %d 行" % (k, len(v)))

    tasks_n = len(payload.get("tasks") or [])
    if tasks_n == 0:
        print("\n[FAIL] 真实数据里 tasks 为空。按规矩不回退 MOCK —— 请检查读取链路，"
              "而不是拿演示数据顶上。")
        return 2

    # 学期锚点
    sms = payload.get("semesters") or []
    cur = [s for s in sms if s.get("is_current") and not s.get("deleted_at")]
    print("\n  学期锚点: %d 行，其中 is_current 且未删 %d 条"
          % (len(sms), len(cur)))
    for s in cur:
        print("    - %s  首周 %s  共 %s 周"
              % (s.get("name"), s.get("first_week_start_date"), s.get("total_weeks")))

    sb = payload.get("semester_blocked") or []
    if sb:
        print("  semester_blocked: %s" % json.dumps(sb, ensure_ascii=False)[:300])

    # 窗口
    if args.window:
        w0, w1 = args.window.split(":")
    else:
        days = sorted({e.get("date") for e in (payload.get("events") or []) if e.get("date")})
        w0 = w1 = days[0] if days else date.today().isoformat()
    print("\n  窗口: %s ~ %s   now: %s" % (w0, w1, args.now))

    inter = adapter.adapt(payload, window=(w0, w1), now=args.now)
    print("\n  适配层输出: tasks=%d fixed_events=%d overrides=%d blocked=%d warnings=%d"
          % (len(inter["tasks"]), len(inter["fixed_events"]),
             len(inter["daily_overrides"]), len(inter["blocked"]), len(inter["warnings"])))
    if inter["blocked"]:
        for b in inter["blocked"][:8]:
            print("    blocked %-28s %s" % (b.get("code"), str(b.get("reason"))[:60]))

    # ---- 窗口语义（M0 2026-11-10T11:57:19Z 裁定1 乙口径）----
    #
    # 这一段的唯一职责：让「本窗口不该出现」和「数据读不到」在输出上长得不一样。
    # 逾期任务单列、**不进 demands**；无日期任务单列并要求追问，不套用时间。
    _ws = inter.get("window_summary") or {}
    print("\n  窗口语义(%s): 全量 active=%d → 窗口内 %d / 逾期 %d / 窗口外 %d / 无日期 %d"
          % (_ws.get("mode"), _ws.get("total_active", 0), _ws.get("in_window", 0),
             _ws.get("overdue", 0), _ws.get("out_of_window", 0), _ws.get("undated", 0)))
    if inter.get("overdue_tasks"):
        print("    逾期单列（不排程，截止日不属于本窗口）：")
        for t in inter["overdue_tasks"]:
            print("      %-9s 截止 %s  %s"
                  % (t["task_id"][:8], (t.get("deadline") or {}).get("at")
                     or (t.get("deadline") or {}).get("date"), t.get("name")))
    if inter.get("undated_tasks"):
        print("    无日期单列（需追问，未套用任何时间）：")
        for t in inter["undated_tasks"]:
            print("      %-9s %-22s %s"
                  % (t["task_id"][:8], t.get("window_reason_code"), t.get("name")))
    if inter.get("out_of_window_tasks"):
        print("    窗口外单列（非逾期）：")
        for t in inter["out_of_window_tasks"]:
            print("      %-9s %-32s %s"
                  % (t["task_id"][:8], t.get("window_reason_code"), t.get("name")))

    # 闸 0：逾期任务混进 demands。正常为空（适配层已分桶），兜的是绕过适配层的情形。
    _od = overdue_in_demands(inter.get("demands") or [], args.now)
    if _od:
        print("\n" + "!" * 66)
        print("拒绝出件（exit 6）：%d 个逾期任务仍在 demands 里" % len(_od))
        print("!" * 66)
        for o in _od[:10]:
            print("  %-9s 截止 %s" % (str(o.get("task_id"))[:8], o.get("deadline")))
        print("\n  按 M0 11:57 裁定1：逾期任务不得被引擎排进未来日期。")
        os.makedirs(args.out_dir, exist_ok=True)
        json.dump({"source": "real", "status": "REFUSED_BY_SELFCHECK",
                   "window": [w0, w1], "now": args.now,
                   "reasons": ["逾期任务混入 demands %d 个" % len(_od)],
                   "overdue_in_demands": _od},
                  open(os.path.join(args.out_dir, "refused.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("\n  已写出 %s/refused.json" % args.out_dir)
        return 6

    # ---- 出件前三道闸（F-B 落码）----
    #
    # F-B（M2-Pipeline-Silent-Degradation-2026-11-10 §3.4）：三条硬规矩
    # （不回退 MOCK / 标 source / 缺口不猜）都只作用在**读取侧**。一旦课程读到 0 条，
    # `fixed_events=0` 是**合法输入**，引擎照排、自校验照过（它校验的是它拿到的那份输入），
    # 于是块被排到本该有课的时间上，而头条计数（块数/未排数/退出码）**完全不变**。
    #
    # 2026-11-10 20:0x 复现：把 `courses` 键名改成 `course_list`，
    # 适配层出 21 条 ORPHAN_RULE、fixed_events=0，流水线仍 `共 7 块 / 0 未排` 且 `EXIT=0`。
    #
    # 所以闸必须放在**输入侧**（课程到底读到没有），而不是只放在产物侧。
    _blocked_codes = [b.get("code") for b in inter["blocked"]]
    _has_course_rows = bool(payload.get("courses") or payload.get("course_list"))
    _school_gap = [c for c in _blocked_codes
                   if c in ("ORPHAN_RULE", "MISSING_SEMESTER_ANCHOR", "SEMESTER_NOT_FOUND")]

    gate_fail = []
    # 闸 1：输入里有课程行，却一条固定事件都展开不出来 —— 一定是读取链路坏了
    if _has_course_rows and not inter["fixed_events"]:
        gate_fail.append(
            "课程行存在（%d 条）但展开出 0 条固定事件；blocked 里 %d 条 %s。"
            "这几乎一定是读取层键名/字段对不上，不是「这周没课」。"
            % (len(payload.get("courses") or payload.get("course_list") or []),
               len(_school_gap), sorted(set(_school_gap)) or "（无）"))
    # 闸 2：有课程侧的 blocked（孤儿规则 / 缺锚点 / 学期对不上）—— 课程表不完整，
    # 此时排出来的块不可信，因为「没课」和「没读到课」在几何上无法区分。
    if _school_gap and not gate_fail:
        gate_fail.append(
            "课程侧有 %d 条 blocked（%s）：课程表不完整时，"
            "「真的没课」与「没读到课」无法区分，排出的块可能压课。"
            % (len(_school_gap), sorted(set(_school_gap))))

    if gate_fail:
        print("\n" + "!" * 66)
        print("拒绝出件（exit 4）：输入侧自检未过")
        print("!" * 66)
        for i, g in enumerate(gate_fail, 1):
            print("  %d) %s" % (i, g))
        print("\n  按 M0 口径：宁可拒绝出件，也不把「读不到课」输出成正常课表。")
        print("  请先核对 get_calendar_events 的键名与 semesters 是否取到，再重跑。")
        os.makedirs(args.out_dir, exist_ok=True)
        json.dump({"source": "real", "status": "REFUSED_BY_SELFCHECK",
                   "window": [w0, w1], "now": args.now,
                   "reasons": gate_fail,
                   "adapter": {"fixed_events": len(inter["fixed_events"]),
                               "blocked_codes": sorted(set(_blocked_codes)),
                               "blocked": inter["blocked"][:50]}},
                  open(os.path.join(args.out_dir, "refused.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("\n  已写出 %s/refused.json" % args.out_dir)
        return 4

    # 逐日驱动引擎
    days, d = [], date.fromisoformat(w0)
    while d <= date.fromisoformat(w1):
        days.append(d.isoformat())
        d += timedelta(days=1)

    # 一次性任务只能落一次：按天驱动时如果不摘掉，同一个任务会在每天都被排一遍
    # （实测：120 分钟的「交课程论文」被拆成 11-11 与 11-12 两段各 30 分钟）。
    # 周期任务按 recurrence 门控（F-A 修复，见 due_on），不再「逐日全塞」。
    one_time_ids = {t["task_id"] for t in inter["tasks"] if t["kind"] == "one_time"}
    placed_one_time: set = set()
    gate_notes: list = []

    blocks, raw_unplanned = [], []
    for day in days:
        prop = call_engine(
            to_engine_input(inter, day, args.now, "real-%s" % day,
                            placed_one_time, gate_notes))
        day_blocks = prop.get("blocks") or []
        blocks.extend(day_blocks)
        placed_one_time |= {b["task_id"] for b in day_blocks
                            if b["task_id"] in one_time_ids}
        for u in (prop.get("unplanned_tasks") or []):
            raw_unplanned.append(dict(u, _day=day))

    # 未排汇总口径（按天驱动必须配这一层，否则同一任务会报 N 次、且原因被日切片扭曲）
    #
    # 引擎是「一次排布」纯函数，horizon 只有一天，于是 `_minutesBeforeDeadline`
    # 也只算这一天的空档 —— 把「周五截止」的任务放到周三评估，会得出
    # 「截止前时间不够」，其实周四周五还有空。这是按天驱动的副作用，不是引擎错。
    #
    # 所以：只要这一周里**任何一天**排进去了，就不算未排；真没排上的，
    # 原因按全局判：截止已过 → 逾期；否则取最具体的那条（不是「逾期」就算）。
    planned_ids = {b["task_id"] for b in blocks}
    by_task: dict = {}
    for u in raw_unplanned:
        by_task.setdefault(u["task_id"], []).append(u)

    _RANK = {"UNSCHEDULABLE_OVERDUE": 0, "SEMESTER_NOT_FOUND": 1,
             "INSUFFICIENT_TIME_BEFORE_DEADLINE": 2, "WINDOW_INSUFFICIENT": 3,
             "NO_AVAILABILITY": 4}

    from datetime import datetime as _dt
    now_dt = _dt.fromisoformat(args.now)
    unplanned = []
    for tid, items in by_task.items():
        if tid in planned_ids:
            continue
        dl = None
        for t in inter["tasks"]:
            if t["task_id"] == tid and t.get("deadline"):
                dl = t["deadline"]
        overdue = False
        if dl:
            if dl.get("kind") == "exact" and dl.get("at"):
                overdue = _dt.fromisoformat(dl["at"]) < now_dt
            elif dl.get("kind") == "date_only" and dl.get("date"):
                overdue = _dt.fromisoformat(dl["date"] + "T23:59:59+08:00") < now_dt
        if overdue:
            pick = items[0]
            pick = dict(pick, reason_code="UNSCHEDULABLE_OVERDUE", _days=len(items))
        else:
            pick = sorted(items, key=lambda x: (_RANK.get(x.get("reason_code"), 9), x["_day"]))[0]
            pick = dict(pick, _days=len(items))
        pick.pop("_day", None)
        unplanned.append(pick)

    print("\n" + "=" * 66)
    print("排程建议（M2 引擎，逐日驱动）")
    print("=" * 66)
    estimated = []
    for b in sorted(blocks, key=lambda x: x["start_at"]):
        src = b.get("duration_source") or "?"
        mark = ""
        if src == "scheduler_estimate":
            # M0 2026-11-10 05:39Z C1：不得把兜底值当成用户设定的时长。
            mark = "  ← 时长未指定，此处为引擎估算，不代表用户意图"
            estimated.append(b["task_id"])
        print("  %s  %-9s %s–%s  %s/%s%s"
              % (b["start_at"][:10], b["task_id"][:8], b["start_at"][11:16],
                 b["end_at"][11:16], b.get("ordering_reason"), src, mark))
    for u in unplanned:
        print("  未排  %-9s %s" % (u["task_id"][:8], u.get("reason_code")))
    if estimated:
        print("\n  ⚠️ %d 个块用的是引擎估算时长（这些任务的时长用户未指定）：%s"
              % (len(estimated), sorted(set(estimated))))
        print("     按 M0 C1 决策：不得写成「用户设了这么久」，也不得据此声称已确认时长。")
    # ---- 输出层加固：把「时长未指定」表达成下游不会误读的形式 ----
    #
    # 为什么必须做：引擎按 max(min_block, 30) 把无时长任务兜底成 30 分钟，
    # 这是契约三级兜底、本身没错；但产物里若只有 duration_seconds=1800，
    # 下游渲染日历必然读成「用户要 30 分钟」。
    # M0 2026-11-10T11:38:53Z 第 3 条：「缺时长不得被悄悄当成用户同意的固定 30 分钟」。
    # 本段只在产物上加字段，不改引擎、不动冻结基线。
    _task_index = {t["task_id"]: t for t in inter["tasks"]}

    for b in blocks:
        if b.get("duration_source") == "scheduler_estimate":
            b["needs_user_confirmation"] = True
            b["duration_is_estimate"] = True
            b["duration_note"] = ("引擎占位 %d 分钟，非用户设定；写入日历前必须向用户确认实际时长"
                                  % (int(b.get("duration_seconds") or 0) // 60))

    for u in unplanned:
        if u.get("remaining_minutes") is not None:
            # 这个数是兜底值，不是「剩余」。不能让它以 remaining_minutes 的名字流出去。
            u["remaining_minutes_fallback"] = u["remaining_minutes"]
            u["remaining_minutes"] = None
            u["remaining_minutes_unknown"] = True
        if u.get("reason_code") == "UNSCHEDULABLE_OVERDUE":
            # 引擎给的 message 是「没有开放任何时间窗口」，与 reason_code 语义相反，
            # 会误导用户去改可用时段，而真正该做的是改截止日期。
            u["message"] = "已过截止时间，不再排入；如需继续，请调整截止日期或标记完成。"
            u["reason_message"] = u["message"]

    # 完整待追问清单：**所有**时长未指定的任务都列进来，含逾期未排的。
    # 只统计「已排进块」的会漏掉逾期任务——它们同样缺时长，同样该问。
    pending_questions = []
    for t in inter["tasks"]:
        if t.get("duration_minutes"):
            continue
        title = t.get("title") or t.get("name") or t["task_id"]
        _sched = any(b["task_id"] == t["task_id"] for b in blocks)
        # 「未排」与「压根没进排程」必须分开写：逾期/无日期/窗口外的任务不是排不下，
        # 而是按窗口语义被排除。混成一句话，用户会以为「再挤挤时间就能排上」。
        if _sched:
            _state = "已排占位块"
        elif t.get("window_bucket") in ("overdue", "undated", "out_of_window"):
            _state = "未进排程(%s)" % t.get("window_reason_code")
        else:
            _state = "未排"
        pending_questions.append({
            "task_id": t["task_id"],
            "title": title,
            "task_kind": t.get("kind"),
            "duration_specified": False,
            "was_scheduled": _sched,
            "schedule_state": _state,
            "window_reason_code": t.get("window_reason_code"),
            "question": "「%s」预计需要多长时间？" % title,
        })

    if pending_questions:
        print("\n  待向用户确认时长（%d 条，含未进排程的）：" % len(pending_questions))
        for q in pending_questions:
            print("      %-10s %s  [%s]"
                  % (q["task_id"][:9], q["question"], q.get("schedule_state") or "未排"))

    # ---- 周期门控的可解释性：把「这天为什么没有它」显式化 ----
    #
    # 修掉 F-A 之后，周期任务在某些天不再进 demands。如果只做不说，
    # 就成了另一种静默：用户看不到「周三本来有这件事，为什么建议里没有」。
    # 两类记录必须分开：
    #   RECURRENCE_NOT_DUE    规则明确说这天不做 —— 正常，不算缺口
    #   MISSING_SCHEDULE_ROW  压根没有 task_schedules 行 —— 缺口，该问用户
    not_due, no_sched = {}, {}
    for g in gate_notes:
        if g["reason"] == "RECURRENCE_NOT_DUE":
            not_due.setdefault(g["task_id"], []).append(g["day"])
        else:
            no_sched.setdefault(g["task_id"], []).append(g["day"])
    # 缺周期规则的任务现在由适配层直接分到 undated，不再进 demands，
    # 因此不会在 gate_notes 里留痕（按天驱动根本没机会看到它）。
    # 若只读 gate_notes，这条缺口就会「因为修好了所以消失了」—— 必须补回来。
    for t in (inter.get("undated_tasks") or []):
        if t.get("window_reason_code") == "MISSING_SCHEDULE_ROW":
            no_sched.setdefault(t["task_id"], []).append("<整窗口：无规则>")
    if no_sched:
        print("\n  ⚠️ 以下任务没有周期规则（task_schedules 缺行），"
              "已单列为「无日期」、**不进排程**（不再按「每天」交给引擎）：")
        for tid in sorted(no_sched):
            _n = len(no_sched[tid])
            print("      %-10s %s  该问用户：多久一次？哪几天？"
                  % (tid[:9], "无规则可依" if _n == 1 and no_sched[tid][0].startswith("<")
                     else "涉及 %d 天" % _n))

    print("\n  共 %d 块 / %d 未排 / %d 天" % (len(blocks), len(unplanned), len(days)))

    # ---- 闸 3：产物侧自检 —— 任一块与任一固定课程重叠即拒出件 ----
    #
    # 前两道闸看输入，这道看结果：即使输入看起来完整，也必须验证「块没压课」。
    # 重叠判定用半开区间（首尾相接不算），与契约 §5 和适配层 overlaps() 同口径。
    # 这条同时兜住「引擎未来回归」和「我自己的按天驱动写错日期」两种风险。
    _overlaps = find_block_course_overlaps(blocks, inter["fixed_events"])
    if _overlaps:
        print("\n" + "!" * 66)
        print("拒绝出件（exit 5）：产物有 %d 处压课" % len(_overlaps))
        print("!" * 66)
        for o in _overlaps[:10]:
            print("  %s  %s %s–%s 压在「%s」%s–%s"
                  % (o["date"], o["task_id"], o["block"][0], o["block"][1],
                     o["course"], o["course_span"][0], o["course_span"][1]))
        os.makedirs(args.out_dir, exist_ok=True)
        json.dump({"source": "real", "status": "REFUSED_BY_SELFCHECK",
                   "window": [w0, w1], "now": args.now,
                   "reasons": ["产物块与固定课程重叠 %d 处" % len(_overlaps)],
                   "overlaps": _overlaps},
                  open(os.path.join(args.out_dir, "refused.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("\n  已写出 %s/refused.json" % args.out_dir)
        return 5

    os.makedirs(args.out_dir, exist_ok=True)
    summary = {
        "source": "real",
        "engine": "m2-engine",
        "window": [w0, w1],
        "now": args.now,
        "counts": counts,
        "semesters_current": cur,
        "semester_blocked": sb,
        "adapter": {"tasks": len(inter["tasks"]),
                    "demands": len(inter.get("demands") or []),
                    "fixed_events": len(inter["fixed_events"]),
                    "overrides": len(inter["daily_overrides"]),
                    "blocked": inter["blocked"],
                    "warnings": inter["warnings"]},
        "window_semantics": {
            "mode": inter.get("query_mode"),
            "policy": ("M0 2026-11-10T11:57:19Z 裁定1 乙口径：date_range 实际参与筛选；"
                       "一次性任务按有效截止/计划日期、周期任务按规则与窗口交集判定；"
                       "逾期单列且不进 demands；无日期任务单列并追问、不套用时间。"
                       "读取层 date_range 当前不生效（M3 代码层确认 L347/L354），故本层自己筛。"),
            "counts": inter.get("window_summary"),
            # ---- 计数展示口径（M3 2026-11-10 20:50 提出「同屏不能出现两套数字」）----
            #
            # 冲突来源：服务端 `_classify_task` 判 T5 为 overdue（planned_date 已过），
            # 我得 2/3/0/0；他得 1/4/0/0。同一份数据两个数，上屏没法圆。
            #
            # M3 给的两个选项：
            #   A 只上文字标签、不带计数
            #   B 计数直接取响应体 window_counts、不在本地重算
            #
            # **B 现在做不到**：19:07 那份原始响应的三次调用里，
            # data 只有 `data_window` / `task_count`，**没有 `window_counts` 字段** ——
            # 它在 M1 本地代码（053b9812）里，还没上线。
            # 所以现阶段只能 A，且必须把这层意思写进产物，避免下游把本地数当服务端数。
            "display": {
                "counts_are_local_only": True,
                "may_be_shown_as_server_counts": False,
                "reason": ("服务端响应体当前无 window_counts 字段（原始响应三次调用的 data 只有 "
                           "data_window/task_count）；本地计数是引擎自筛结果，"
                           "与服务端 _classify_task 的归类可能不同（T5 即一例：服务端判 overdue、"
                           "本层判 in_window），两者不得同屏并列。"),
                # 切 B 的触发条件（M3 2026-11-10T13:07Z 第六条改口径）：
                # 原来写「M1 的 window_counts 上线且经实测可读」——「上线」由 M1 自述，
                # 我无法核，且当时线上部署状态本身在争议（M1 报已部署、M0 21:01 冻结并令独立核验）。
                # 现改为**以响应体里真实出现的字段为准**：必须有人拿 `window_applied`
                # 这个字段确认窗口已生效，才允许切 B。没有该字段 ⇒ 一律留 A。
                "switch_to_server_counts_when": ("响应体中**实际出现 `window_applied` 字段**并经一人"
                                                 "书面确认（不是「M1 说上线了」）；"
                                                 "且 `window_counts` 可读。届时把 counts 切到响应体，"
                                                 "本层不再对外报数；自筛逻辑保留作第二道闸，"
                                                 "但结果只进日志不上屏。"),
                "switch_blocker": ("截至 2026-11-10T13:0xZ：19:07 原始响应的 data 无 "
                                   "`window_applied`、无 `window_counts`；"
                                   "线上部署版本存争议（M0 21:01 已冻结，令 M3 独立核验），"
                                   "M2 无 rt 口令、不能自行确认 ⇒ 保持 A。"),

            },
            "overdue": [{k: t.get(k) for k in ("task_id", "name", "kind", "deadline",
                                               "window_reason_code", "window_detail")}
                        for t in (inter.get("overdue_tasks") or [])],
            "undated": [{k: t.get(k) for k in ("task_id", "name", "kind",
                                               "window_reason_code", "window_detail")}
                        for t in (inter.get("undated_tasks") or [])],
            "out_of_window": [{k: t.get(k) for k in ("task_id", "name", "kind", "deadline",
                                                     "window_reason_code", "window_detail")}
                              for t in (inter.get("out_of_window_tasks") or [])],
        },
        "schedule": {"blocks": len(blocks), "unplanned": len(unplanned), "days": len(days),
                     "duration_unspecified_tasks": sorted(set(estimated)),
                     "pending_user_questions": pending_questions,
                     "selfcheck": {"input_gates_passed": True,
                                   "course_overlap": 0,
                                   "fixed_events": len(inter["fixed_events"]),
                                   "policy": ("出件前四道闸：①有课程行却展开 0 条→拒；"
                                              "②课程侧有 blocked（ORPHAN_RULE/MISSING_SEMESTER_ANCHOR/"
                                              "SEMESTER_NOT_FOUND）→拒；③产物块压课→拒；"
                                              "④逾期任务混入 demands→拒。"
                                              "任一不过即 exit 4/5/6 并写 refused.json，不出 summary.json")},
                     "recurrence_gate": {
                         "not_due": {k: sorted(v) for k, v in not_due.items()},
                         "missing_schedule_row": {k: sorted(v) for k, v in no_sched.items()},
                         "policy": ("F-A 修复：周期任务按 recurrence 门控（weekdays / "
                                    "starts_on / ends_on）后再进 demands；缺规则（task_schedules 缺行）"
                                    "的任务不进 demands、单列 undated_tasks 并要求追问 —— "
                                    "「不知道哪天做」不等于「每天都做」，不得套用时间")}},
        "duration_policy": ("M0 2026-11-10 C1 与 11:38Z 第 3 条：不默认任何时长。"
                            "duration_source=scheduler_estimate 的块已标 needs_user_confirmation=true，"
                            "其 duration_seconds 仅为引擎占位，不得渲染为用户意图；"
                            "未排任务的 remaining_minutes 已置 null 并保留 fallback 值；"
                            "写入日历前须逐条确认 pending_user_questions"),
    }
    json.dump(summary, open(os.path.join(args.out_dir, "summary.json"), "w",
                            encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"source": "real", "proposal": {"blocks": blocks,
                                              "unplanned_tasks": unplanned,
                                              # 逾期/无日期/窗口外必须随产物一起出去。
                                              # 只在 summary 里写计数，前端就无从展示
                                              # 「这些为什么不在本周」——而这正是
                                              # M0「逾期任务可供用户了解」的要求。
                                              "overdue_tasks": [
                                                  {"task_id": t["task_id"],
                                                   "title": t.get("name"),
                                                   "deadline": (t.get("deadline") or {}).get("at")
                                                   or (t.get("deadline") or {}).get("date"),
                                                   "reason_code": t.get("window_reason_code"),
                                                   "schedulable": False}
                                                  for t in (inter.get("overdue_tasks") or [])],
                                              "undated_tasks": [
                                                  {"task_id": t["task_id"],
                                                   "title": t.get("name"),
                                                   "reason_code": t.get("window_reason_code"),
                                                   "question": "「%s」计划哪天做？" % t.get("name"),
                                                   "schedulable": False}
                                                  for t in (inter.get("undated_tasks") or [])],
                                              "out_of_window_tasks": [
                                                  {"task_id": t["task_id"],
                                                   "title": t.get("name"),
                                                   "reason_code": t.get("window_reason_code"),
                                                   "schedulable": False}
                                                  for t in (inter.get("out_of_window_tasks") or [])]}},
              open(os.path.join(args.out_dir, "proposal.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n  已写出 %s/{summary,proposal}.json" % args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
