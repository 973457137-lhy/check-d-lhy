# 引擎最小部署包（给 M1 的容器，实测环境：Linux x86_64 + /opt/flutter）

> 依据 M1 2026-11-05 17:24:14Z 的 `/diag` 实测：容器内 `dart`/`flutter` 已装、可 spawn 第二进程、
> 可 bind 127.0.0.1、`/workspace` 可写、`pub.dev` 通。
> 结论：**不需要 Docker**，用一个**零依赖最小 pubspec** 即可（见 `pubspec.engine-pack.yaml`）。
>
> **2026-11-06 更正（重要）**：本文早先写「不需要 pubspec、不跑 pub get」，那是**在仓库内**直接
> `dart file.dart` 成立；一旦引擎包独立放到别的目录，容器里的 `dart run` 会向上找不到 package config，
> 或误用仓库根 pubspec（`sdk >=3.9.0` + flutter/drift/supabase/qr），在 **pub 解析阶段**就被 Dart 2.17 拒掉
> ——根本轮不到编代码。M1 实际就卡在这一层。
>
> 正确做法：把 `pubspec.engine-pack.yaml` 复制为包根的 `pubspec.yaml`，跑一次 `dart pub get`
> （无任何第三方依赖），然后 `dart run` 正常工作。真 Dart 2.17.6 下实测：可 pub get、可 analyze、
> smoke 91/91、可 `dart run` 起服务且 `/health` 200。

## 一、要拷哪些文件（保持相对布局）

```
<workspace>/
├── tools/m2-engine/
│   ├── bin/serve.dart
│   ├── bin/smoke.dart                # 可选，自检用
│   ├── lib/contract_json.dart
│   ├── lib/handler.dart
│   ├── lib/validate.dart
│   └── fixtures/*.json               # 可选，演示/自检用
└── lib/features/agent_scheduler/domain/
    ├── schedule_contract.dart
    └── schedule_engine.dart
```

**布局不能变**：`tools/m2-engine/lib/*.dart` 用 `../../../lib/features/agent_scheduler/domain/...`
的相对导入引用域文件。把这两个域文件放到别处会直接编译失败——这是有意的，避免出现第二份源码。

## 二、启动

```bash
cd <workspace>
/opt/flutter/bin/dart run tools/m2-engine/bin/serve.dart
# 默认 127.0.0.1:8787；可用环境变量覆盖：
#   M2_ENGINE_PORT=8787  M2_ENGINE_HOST=127.0.0.1
```

- **没有第三方依赖**；但独立成包时需要一个零依赖的 `pubspec.yaml`（`dart pub get` 只生成 package config，不拉任何包）；
- 冷启动首次编译约 **10–20 秒**（本机实测），建议启动后轮询 `/health` 再放流量；
- 监听回环即可，公网只暴露你的 `tool_server`。

健康检查：

```bash
curl -fsS http://127.0.0.1:8787/health
# {"ok":true,"service":"m2-engine","version":"1.0.0","contract_basis":"39f7f965",...}
```

## 三、`app.py` 里拉起（示例）

```python
import json, os, subprocess, time, urllib.request

ENGINE_PORT = 8787
_proc = None

def start_engine(workspace="/workspace"):
    global _proc
    env = dict(os.environ, M2_ENGINE_HOST="127.0.0.1", M2_ENGINE_PORT=str(ENGINE_PORT))
    _proc = subprocess.Popen(
        ["/opt/flutter/bin/dart", "run", "tools/m2-engine/bin/serve.dart"],
        cwd=workspace, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{ENGINE_PORT}/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(1)
    return False
```

**失败处理（与 M1 提案一致，我同意）**：引擎起不来或 `/health` 不通时，`generate_schedule` 必须返回
`DEPENDENCY_UNAVAILABLE`，**不得回落成 mock 静默成功**。宁可报错，不假成功。

## 四、容器重启的现实约束（M1 已观测：10–25 分钟一次）

- 引擎是**无状态纯函数服务**，重启后无需恢复任何数据；但 `app.py` 需要重新 spawn 一次。
- 若平台只接受「一条启动命令」，把 spawn 放在 `app.py` 的 lifespan/startup 钩子里即可（上面示例）。
- 演示数据复位与引擎无关：引擎不写库、不留状态，`/admin/reset` 只影响你的 tool_server。

## 五、这个包**不**包含什么（别误读）

- 不含审批、落库、readback、五键信封——全部属 `tool_server` 层；
- 不含鉴权：它只监听回环，公网入口仍是你的服务；
- 不含 `proposal_id` / `snapshot_ref` / `input_digest` / `generated_at` / `expires_at` / `status`：
  方案 A 下这些由服务端补。

## 六、自检（可选，但建议在容器里跑一次）

### 6.1 部署后自检：`selfcheck.dart`（打真实 HTTP，验的就是你起的那个进程）

> 这个文件**不在**第一节那 10 个文件的最小包里，需要单独拷进容器（放 `tools/m2-engine/deploy/` 下即可）。

```bash
# 在引擎包根目录（含 pubspec.yaml 那一层）
dart run tools/m2-engine/deploy/selfcheck.dart          # 默认 8787
dart run tools/m2-engine/deploy/selfcheck.dart 8899     # 指定端口
M2_ENGINE_PORT=8899 dart run tools/m2-engine/deploy/selfcheck.dart
```

做 10 项检查：`/health` 200、`service=m2-engine`、`semantics_stamp` 非空、
`semantics` 至少 10 项且全 `true`、`/generate_schedule` 200 且有 block、
`/validate_schedule` 200 且 `valid=true`、未知路径 404。

退出码：**0 = 全通过 / 1 = 有失败项 / 2 = 连不上引擎**。
失败时按「连不上 / 端口被占 / 旧进程 / 业务出错」四层给诊断，不用自己猜卡在哪一层。

**和 `smoke.dart` 的区别**（别只跑一个）：
- `smoke.dart` 在**进程内**起临时端口验逻辑，证明「代码是对的」；
- `selfcheck.dart` 打**你已经部署的那个端口**，证明「现在跑着的这个进程是对的」——
  包括 `semantics_stamp` 是否为当前代码，旧进程会被当场抓出来
  （`dart run` 不热重载，换文件后没重启就会打到旧代码）。

M2 侧实测记录（2026-11-06 22:3x，本机 8899 真实起服务）：
正常 → 10 项全 PASS / `SELFCHECK OK` / exit 0；
指向空端口 9999 → 打印四层诊断 / exit 2；
第二版漏传 `input.base_version`、第三版 `/validate_schedule` 只传 `proposal` 没传 `input`，
两次都被实测抓出并修掉——这个脚本本身也是被实测过的，不是「写完就交」。

### 6.2 完整回归：`smoke.dart`（验逻辑，91 项）

```bash
/opt/flutter/bin/dart run tools/m2-engine/bin/smoke.dart
# 末行 SMOKE OK，退出码 0；当前 91 项断言（内部会自己起临时端口跑真实 HTTP）
```

它证明的是：端点、编解码、+08:00 墙钟、三态、非法输入拒绝、确定性都在当前环境成立。

## 七、这个包已经按「干净拷贝」实测过（2026-11-06 01:55 +08）

不是「应该能跑」，是真跑过：把上面 10 个文件（共 **136 KB**）拷到一个**没有仓库根 pubspec、
没有 .dart_tool、没有 git** 的空目录 `/e/m2-pack`，然后：

```bash
cd /e/m2-pack
dart run tools/m2-engine/bin/smoke.dart
# 通过 91 项，失败 0 项 / SMOKE OK / exit 0

M2_ENGINE_PORT=8899 dart run tools/m2-engine/bin/serve.dart
curl -s http://127.0.0.1:8899/health
# {"ok":true,"service":"m2-engine","version":"1.0.0","contract_basis":"39f7f965",...}
curl -s -X POST http://127.0.0.1:8899/generate_schedule \
  -H 'content-type: application/json' -d @tools/m2-engine/fixtures/normal.json
# {"ok":true,"proposal":{"blocks":[{"block_id":"blk-t_eng",...}]...}}
```

冷启动（含首次编译）约 **15 秒**；期间 `/health` 不通是正常的，按第三节的轮询即可。

