# 本机 Working Tools 与 Validation Tools（MCP）

本机通过 `--stdio` 运行两个可复用的长期 MCP 工具进程，采用 **标准流程底座 + 按需挂载能力模块**，没有嵌套 MCP，也没有一任务一审批文件或本机二进制哈希链。

目录归属：`ops/tools/` 存放配置模板与按角色归属的能力实现（例如 `ops/tools/validation/ue/`）。

Ed25519 公私钥只负责证明交付与验收回执确实由本机工具产生，防止 AI 伪造结果；私钥由 `STUDIO_SIGNING_KEY` 注入进程环境，规划端只存公钥。

## 离线安装

1. 使用 `python -B ops/working_agent_release.py stage-code <本地源码仓> <完整commit> <新绝对目录>` 提取发行包，核对 `release.json` 中的 commit 与文件列表。
2. 在包外准备 Python 3.13 虚拟环境，安装 `<发行目录>/app/requirements.txt`。确认 Git 与本地 LFS 可用。
3. 从 `ops/tools/` 复制模板到受保护目录，填写仓库别名、绝对路径和角色身份。
4. 由受信本机父进程以 `--stdio` 启动：
   `python -B -X utf8 <发行目录>/app/mcp/server.py --stdio --config <绝对配置路径>`

## Working Tools（`tool: "working"`）

参考 [working.example.json](../ops/tools/working.example.json)。

- Working Tools（MCP）是**标准 Git 交付流程底座**，不是能力集条目。Git 版本固定、临时工作树、Save、Deliver 签署 `DeliveryProof` 和 Cancel 都属于底座标准流程。
- 具体专业制作能力（如 `python_dev`、`ue_cpp`、`ue_level_design`）由外部 Harness 和专业工具承担。配置里 `abilities` 为可选静态筛选表，省略时承接配置仓库内的任意 `mode: "work"` 请求。
- 流程：
  - `agent_init(request)` 核对 Git/LFS 输入与输出基线，创建 detached `--no-checkout` worktree，写入 Edit 和 `.inputs/<idx>` 副本，签署 `Admission`。
  - 在临时工作树直接编辑源文件和 `.outputs/<idx>`，用 `agent_save(instance, revision)` 写入不可变版本，再用 `agent_deliver(request, instance, revision)` 交付所有声明的输出并签署 `DeliveryProof`。
  - 默认 Deliver 释放工作树。制作中取消用 `agent_cancel(request, instance, revision)`。取消会丢弃本次临时编辑，先保全未提交的有效资产。登记、归属或 detached HEAD 改变、发现额外文件时拒绝删除。进程异常退出后由持有者检查残留，不扫描或批量清理其他工作树。
  - 首次制作提交到 `refs/studio/tasks/<task>`，更新后提交到 `refs/studio/task-attempts/<task>/<workAttempt>`。交接固定提交、对应 ref 和所需 LFS 对象。分机时由 Agent 确认同步，不传工作树、句柄或密钥。交付不推进 main，取消不批删已发布版本。

### 同一会话继续验收或返工

Working 和 Validation 是阶段职能。一个 Agent 可以在同一会话保留两套 stdio 工具连接。按阶段切换角色提示和工具，只向本阶段提供对应的 `task_request`。无需登记会话或工作树。

- 需要保留编辑环境时，用 Working 的 `agent_deliver(request, instance, revision, keepWorkspace=true)`。返回 `released=false`，工作树和本机槽位保留，写锁释放，旧句柄不能继续 Save。保持 Working 进程运行。
- 验收时可将 Validation 配置里的内容仓库指向上一步的工作树，或直接使用同一 Git 仓库。证据仓库仍单独配置。只读观测按提交 ID 取内容，工作树里未提交的文件不能充当验收依据。独立 Agent 也可从同步后的固定交付物验收。
- 拒绝后登记 rejected，调度者用 `task_update` 按当前 Plan 更新原 Task。取得新的 work 请求，同一 Task 的源基线、输入和输出绑定未变时，调用 Working 的 `agent_init(request, reuse=上次制作句柄)`。返回新句柄与 revision，原目录中的草稿保留。换绑时先保全成果、释放原目录，再按新绑定 Init。
- 通过并确认合入后，当前 Agent 调用 Working 的 `agent_release(instance)` 释放保留的工作树。验收中断则先调用 Validation 的 `agent_cancel(request)`，再释放所持工作树。清理会复核归属和交付时的内容，发现本地改动时拒绝删除。旧句柄不能释放新一轮制作的工作树。

### 验收与收尾

1. 使用 submission 对应的 validation 请求 Init。即使 Plan 已更新，本次仍按提交时的验收标准逐项核对。优先核对同版本的编译或打包产物及真实录像。需要查看二进制时用 `agent_materialize(ref)` 仅取出本次 outputs 或 references 中的一项，核对返回的 SHA-256，用本机查看器只读打开临时文件。仅在确需交互或诊断时准备相应运行依赖。无需共享 Working 工作树或全量检出工程。
2. 关闭查看器，`agent_deliver(request, decisions)` 签发 Inspection 并释放本次验收空间。被打断时由当前持有者取消，Validation 使用 `agent_cancel(request)`，Working 使用自己的句柄。清理错误必须处理并确认，不能当作成功。签发否定结论可交调度者登记 rejected，保留版本继续迭代。
3. 制作任务通过后，调度者先核对当前待验请求与签名对应的请求完全一致，期间不并发改绑。Validation Agent 在配置了正式 main 的本机调用 `agent_merge(request, receipt, workAttempt)`。前两项是原 validation 请求和通过的完整 Inspection，最后一项来自 **制作** 请求的 `attempt`，不能用验收请求的提交 ID。复用同一验收身份与签名密钥可在重启后重新核验。纯验收任务没有制作差异，跳过合并。
4. MCP 只尝试标准 Git 操作。所有 source 与 outputs 仓库先核对 main 分支、清洁状态、确切提交和路径，逐仓合入，仅按预期对象 ID 删除本次直接 ref，最后复核并返回各仓 `main` 提交。跨仓操作不原子，出错先核对各仓实际状态，重试仍逐仓预检。旧尝试、其他任务、历史 `studio-deliveries` 与 LFS 不批量清除。
5. 冲突、工作树归属不明或清理失败时，持有者用原生 Git 核对登记、差异、提交和用户资产，按真实情况处理。不得覆盖本地修改。若须改动已验收内容，重新制作、提交并验收。只有确认正式 main 的差异与批准版本一致、相关空间已释放，调度者才提交成功回执。需人审的检查点在批准合入前取得人工同意，并保留本机审批步骤。明确放弃且资产保全和空间清理完成后才能报告 Fail。MCP 不访问 Planner、不推送、不代报终态。

## Validation Tools（`tool: "validation"`）

参考 [validation.example.json](../ops/tools/validation.example.json)。

- Validation Tools（MCP）是**固定版本观测、报告与显式合并工具**，通过 `capabilities` 挂载**进程内验证能力模块**。当前内置能力模块：`ue_level_validation`。
- **通用只读审查（无专项模块）**：如纯代码/文档/配置 `artifact_review`，直接由底座观测固定 Git/LFS 字节，支持 `agent_read_artifact` 读取文本摘录，`agent_validate` 或 `agent_deliver` 将报告写入独立 `evidence` 仓库并回读确认后签署 `Inspection`。不需要 `.umap` 或 UE。
- **`ue_level_validation` 能力模块**：必须在 `capabilities.ue_level_validation` 中配置 `profile`（可选 `runtime` 覆盖默认的 `ops/tools/validation/ue/runtime` 目录；未配置 `profile` 时直接拒绝，绝不降级冒充 UE 签字）。Validation Tools 在进程内直接调用 `ops/tools/validation/ue/runtime/ue_workspace.py`，不再嵌套子 stdio MCP。UE 进程与 `ClockScoped.exe` 仍运行在独立 Windows Job 中。

## 通用 UE 能力配置（无游戏业务耦合）

参考 [profile.example.json](../ops/tools/validation/ue/profile.example.json)。UE 能力模块只负责引擎级通用事实：

- `files` 填写 `project`、`.umap` `map`、`UnrealEditor.exe`、`ClockScoped.exe`、`ffmpeg.exe` 与 `capturePython` 绝对路径。
- `repositories` 可仅填写 `path`（记录当前实际 `HEAD`）；若显式指定 `commit`，则核对 `HEAD` 与交付引用。
- `entry` 仅描述通用参数：`scope`（`window` / `round`）、`map` 包路径、`seconds`、`minSeconds`，以及可选的 `gamePort`、`extraArgs`、`passEnv`（禁传 `STUDIO_*`）和 `markers`（可选的通用起止日志正则 `start`/`end`/`windowEnd`）。
- 不解析任何特定游戏的玩法规则、计分逻辑或外部平台协议；玩法审查由游戏仓自身检验工具与 Validation Agent 负责。
- 支持多组 `portPairs`（及可选多 `gamePort`）以支持并发窗口。`observe` 支持回放已完成/超时释放的实例结果，避免收尾竞态丢失已录证据。
- `audioPolicy="visual_only"` 仅允许用于冻结请求显式声明的 `ue_level_validation` 窗口验收，且音轨必须物理完整；`required` 策略与整局仍要求节目段有真实声信号。

## 证据保留

- 每次 UE 实录保留 `Trip.log`、`capture-armed.json`、`map-ready.json`、`capture-ready.json`、`av/origin.json`、`av/samples.mjpg`、`av/delivered-video.csv`、`av/process-pcm.s16`、`av/audio-packets.csv`、`av/native-clock.txt`、`av/source-video.csv`、`av/qpc-utc.csv` 以及封装核验后的 `av/mux.json` 与 `av/review.mp4`。
- `ClockScoped.cpp` 与构建脚本维护在 `ops/tools/validation/ue/clock/`。
