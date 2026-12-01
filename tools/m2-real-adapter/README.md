# m2-real-adapter · 真实 schema → Agent 结构 的可执行转换层

> **定位声明（材料引用时必须照抄）**
> 本目录是**隔离的 Python 适配层**，只做「Supabase 行 → Agent 输入结构」的确定性转换，
> 供 M1 在 REAL-READ 接通后组合调用。
> 它**不是** Flutter/Dart 调度引擎，**线上没有任何调用方**；任何材料不得据此宣称「引擎已集成」。
> fixtures 全部脱敏，**不得**当作 App 真实读取结果。

---

## 1. 目录

| 文件 | 作用 |
|---|---|
| `adapter.py` | 转换实现（纯标准库、无 I/O、无全局状态、输入相同输出必相同） |
| `fixtures.py` | 脱敏行素材，字段形状严格对齐 `supabase/migrations/**` 的真实 DDL |
| `tests/test_adapter.py` | 行驱动测试（45 项） |
| `demo.py` | 生成 sample input/output，供 M1 联调对照 |
| `sample_output.json` | 一次转换的完整输出（可 diff） |

运行：

```bash
python -m unittest discover -s tools/m2-real-adapter/tests
python tools/m2-real-adapter/demo.py
```

---

## 2. 转换契约

### 2.1 入口

```python
adapter.adapt(payload, *, window=("YYYY-MM-DD","YYYY-MM-DD"),
              semester_start="YYYY-MM-DD"|None, now="YYYY-MM-DD"|None) -> dict
```

`payload` 是**按表分组**的行集合（与 Supabase 查询结果一一对应，不做联表）：

```python
{"tasks": [...], "long_term": [...], "schedules": [...], "one_time": [...],
 "courses": [...], "course_rules": [...], "overrides": [...]}
```

### 2.2 四族字段映射

| 目标字段 | 来源 | 规则 |
|---|---|---|
| `task_id` / `name` | `tasks.id` / `tasks.name` | 原样 |
| `kind` | `tasks.type` | `long_term → recurring`；`one_time → one_time` |
| `duration_minutes` | `long_term_tasks.target_duration_seconds // 60` | **仅 `check_mode='timer'` 有值**；`simple` 或单次事项 → `null` + `DURATION_MISSING` |
| `deadline.kind` | `one_time_reminders.due_date` / `due_at` | `due_at → exact`（归一 `+08:00`）；`due_date → date_only`；两者同给 → `DUE_SHAPE_CONFLICT` |
| `recurrence.schedule_type` | `task_schedules.schedule_type` | `daily/weekdays/weekends/custom` 原样保留（并给出展开后的 `weekdays`） |
| `recurrence.weekdays` | `task_schedules.weekdays` | `daily` 覆写为 1–7；`weekends` 覆写为 `[6,7]`；`weekdays` 为空时兜底 `[1..5]` |
| `recurrence.starts_on/ends_on` | 同表字段 | `date` 原样；`ends_on` 可空 |
| `fixed_events[]` | `courses` × `course_schedule_rules` | 按 `week_rule_type` 展开成**具体日期**，仅保留窗口内 |
| `fixed_events[].start/end` | `starts_at_minute` / `ends_at_minute` | 转 `HH:MM` 并补 `+08:00` |
| `fixed_events[].fixed` | 恒 `true` | 课程不可移动 |
| `daily_overrides[]` | `daily_item_overrides`（非 `course`） | 透传，由调度器消费 |
| `daily_overrides[].item_type` | 同上 | 库内 `oneTime`（camelCase）、读取层可能已转 `one_time`；**两侧写法都接受、幂等归一为 `one_time`**，不会「转第二次」（契约 §五 第 7 条） |
| 课程例外 | `daily_item_overrides.item_type='course'` | `skip` 删除该日实例；`courseChange`/`reschedule` 改时间并回填 `applied_override_id` |

### 2.3 周次展开（`rule_week_numbers` + `expand_course_events`）

| `week_rule_type` | 判定 | 必需字段 |
|---|---|---|
| `everyWeek` | 区间内全部周 | `start_week`；`end_week` 可空（以窗口上界封顶） |
| `oddWeeks` | 奇数周 | 同上 |
| `evenWeeks` | 偶数周 | 同上 |
| `everyNWeeks` | `(week - start_week) % interval == 0` | **`interval_weeks` 必填**，缺则 `MISSING_INTERVAL_WEEKS` |
| `custom` | 直接取 `week_numbers` 并在区间内过滤 | **`week_numbers` 非空**，缺则 `MISSING_WEEK_NUMBERS` |

日期公式：`date = semester_start + 7×(week−1) + (weekday−1)`，`weekday` 1=周一。

---

## 3. 最低必要字段清单（REAL-READ 接通用）

```text
tasks              id, name, type, status, deleted_at
long_term_tasks    task_id, check_mode, target_duration_seconds
task_schedules     task_id, schedule_type, weekdays, starts_on, ends_on, deleted_at
one_time_reminders task_id, scheduled_at, available_from, planned_date,
                   due_date, due_at, completed_at, deleted_at
courses            id, name, semester, status, deleted_at
course_schedule_rules  id, course_id, weekday, week_rule_type, start_week, end_week,
                       interval_weeks, week_numbers, starts_at_minute, ends_at_minute, deleted_at
daily_item_overrides   id, item_type, item_id, local_date, action,
                       planned_start_minute, planned_end_minute, deleted_at
```

**外部必需（schema 里没有）**：`semester_start`（第 1 周周一）、`window`（≤31 天）、`now`。

---

## 4. 已知缺口（字段不存在，一律不假造）

| 编号 | 缺口 | 影响 | 处置 |
|---|---|---|---|
| **G1** | `courses.semester` 仅为 `text`，**无学期起止日** | `start_week/end_week` 无法自行换算成日期 | 强制外部传 `semester_start`；缺则该校全部规则进 `blocked/MISSING_SEMESTER_ANCHOR` |
| **GAP-1** | `one_time_reminders` **全表无 duration 列** | 单次事项无法按预计耗时排程 | `duration_minutes=null` + `DURATION_MISSING`；材料不得写「按预计耗时排程」 |
| G2 | `long_term_tasks.target_duration_seconds` 仅 `check_mode='timer'` 非空 | `simple` 模式无时长 | 同上，显式告警 |
| G3 | 单次事项无「优先级」字段 | 窗口不足时无取舍依据 | 不在本层解决，登记为算法后续规划 |
| G4 | 课程 `section_ids` 为 jsonb 数组，无对应实体表 | 分节信息不可展开 | 本版忽略，不猜测语义 |

---

## 5. 错误码（稳定，供联调断言）

| 码 | 触发 |
|---|---|
| `DUE_SHAPE_CONFLICT` | `due_date` 与 `due_at` 同时存在（对应 DB `num_nonnulls(...) <= 1`） |
| `NAIVE_TIMESTAMP` | 时间戳无时区，拒绝猜测 |
| `BAD_TIMESTAMP` | 无法解析 |
| `MISSING_SEMESTER_ANCHOR` | 未给 `semester_start`（进 `blocked`，不抛异常） |
| `SEMESTER_ANCHOR_NOT_MONDAY` | 锚点不是周一 |
| `MISSING_INTERVAL_WEEKS` / `MISSING_WEEK_NUMBERS` / `UNKNOWN_WEEK_RULE` | 周次规则不完整 |
| `UNKNOWN_SCHEDULE_TYPE` / `BAD_WEEKDAY` / `BAD_MINUTE_RANGE` | 行内取值非法 |
| `BAD_OVERRIDE_RANGE` / `UNKNOWN_OVERRIDE_ACTION` | 单日例外非法 |
| `WINDOW_TOO_LONG` / `BAD_WINDOW` | 窗口超 31 天或起止倒置 |
| `MISSING_EXT_ROW` / `ORPHAN_RULE` | 扩展行缺失或课程不存在（进 `blocked`） |

---

## 6. 测试与覆盖

```
Ran 45 tests  ... OK
```

覆盖维度：截止形态互斥与归一（含 UTC→+08:00）、时长缺失三态、软删/归档过滤、
五种 `week_rule_type`、窗口裁剪与 31 天上限、锚点缺失/非周一、单日例外三态、
recurrence 四型、冲突判断（含首尾相接不算冲突）、**幂等性**（同输入同输出）、
**脱敏断言**（fixtures 不含邮箱）。

留白（下一阶段补，11-10 20:00 前）：真实排程实验（固定课完整避让、逾期单列、
窗口在过去不安排新块、无数据不降级 MOCK 的端到端样例）。

---

## 7. 与 M1 的对接方式

M1 在 REAL-READ 接通后：

```python
from adapter import adapt
rows = fetch_rows(supabase, user_id, window)      # M1 侧
out = adapt(rows, window=window, semester_start=semester_start, now=today)
# out["tasks"] / out["fixed_events"] 直接喂给调度器；
# out["blocked"] / out["warnings"] 必须原样带进响应，不得吞掉。
```

三条硬要求：

1. `blocked` / `warnings` **不得为空时静默丢弃**——它们是"没有假造"的证据。
2. 若 `semester_start` 缺失，**不得回落 MOCK**，应返回带 `MISSING_SEMESTER_ANCHOR` 的明确拒绝。
3. 该层输出**不含** `proposal_id` / `snapshot_ref` 等调度元信息，保持与 M2 纯函数边界一致。


---

## 8. 周次展开的归属与签名（对 M1 契约 §四 的答复）

**结论：周次展开归 M2 侧，`events` 在 M1 读取层保持空数组并注明「由 M2 展开」。**

理由：展开需要 **`semester_start`（第 1 周周一）**，而它是 schema 里**不存在**的外部参数（G1）。
读取层拿不到它，硬展开只能靠猜——那就违反「字段不存在不能假造」。

签名（比草案多两个入参，少一个误判）：

```python
expand_course_rules(courses, rules, window, semester_start) -> (events, blocked)
```

- 需要 `rules` **单独传入**（课程行本身不含 weekday/周次，草案漏了这一点）；
- `semester_start` 必填，缺失时**不抛异常**，而是把每条规则放进 `blocked/MISSING_SEMESTER_ANCHOR`；
- `window` ≤31 天，超出抛 `WINDOW_TOO_LONG`。

因此 M1 侧只需保证：`courses` + `course_schedule_rules` 两族行**原样**（或按最低字段清单）交过来，
外加 `semester_start` 与 `window` 两个外部参数。**两边都不做二次转换。**
