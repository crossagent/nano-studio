# 本机 Task Workflow

## 离线安装

1. 在已有源码仓运行 `python -B ops/task_workflow_release.py stage-code <仓库> <完整commit> <新绝对目录>`。按 release.json 核对 commit、tree、文件哈希。在独立 Python 3.13 环境安装包内 app/requirements.txt，确认 Git 和 LFS 对象可用。
2. 将 [task_workflow.example.json](../ops/tools/task_workflow.example.json) 复制到私有目录。root 是独立工作目录，repositories 用绝对路径绑定内容仓库与独立证据仓库。evidence 指定证据别名，Planner 项目也要包含它。父进程通过 STUDIO_SIGNING_KEY 注入 Base64 Ed25519 私钥，Planner 的 publicKeys 只配验签公钥。
3. 启动 **一个** `python -B -X utf8 <发行目录>/app/mcp/server.py --stdio --config <绝对配置路径>`。也可用同一配置启动回环 HTTP，Windows 发行包用 `control/Start-Studio.ps1 -Role task_workflow`，对应 private/task_workflow.json、task_workflow.dpapi、signing.dpapi 和 task_workflow-tmp。两种传输挂载相同工具。规划端独立部署。
4. `agent_describe()` 查看能力。abilities 可限制制作能力及等级，省略时允许外部专业工具直接编辑声明的文件。可配置 blender、cutlass 绝对路径。level 是验收等级，capabilities 挂载专项验证能力。未配置 UE 能力时明确拒绝 UE 验收。

## 同一个 Task Agent 完成闭环

每次从 Planner 取完整 `task_request(project, task, ability, abilityLevel)`。Task Agent 以当前返回的 goal、criteria 和文件作为阶段指令，保留原请求和 admission 供对应签名校验。工作流仅使用本机数据，调用方负责向 Planner 登记结果。

1. 制作阶段取 working 请求，`agent_init(request)` 创建 detached --no-checkout 工作树。只写入 root/workspace 下的 Edit 和 .inputs/序号。直接编辑源文件，另行导出到 .outputs/序号，序号从 0 起按完整 outputs 顺序。也可用 `agent_call(instance, action, revision)` 调用已配置的编辑操作。
2. `agent_save(instance, revision)` 固定源和导出字节。用返回的新 revision 调用 `agent_deliver(request, instance, revision)`。将 proofs、admission 和原请求交给 task_submit。默认保留冻结工作树，禁止继续编辑。当前阶段与结果可用 `agent_status(request, instance)` 核对。
3. 取 validating 请求，`agent_transition(instance, request)` 校验本次源和有序输出，观测固定提交，签发该阶段 admission。检查依据是 submission.planVersion，后续 Plan 修订不替换已提交的标准。验收不写 Edit。优先看对应的编译或打包产物与真实录像。用 `agent_read_artifact(ref, offset)` 读取文本，`agent_materialize(ref)` 仅提取一份已固定文件并返回 SHA-256。需要原生观测时先用 `agent_preflight(request)` 核对环境，再在验收阶段用 `agent_validate(request)` 执行或轮询。
4. 关闭查看器，用 `agent_deliver(request, decisions)` 逐项签署结论，校验证据回读，释放观测副本。拒绝时 task_review 直接返回 working，再取制作请求。标准或文件改变时以 task_update 更新同一任务。文件绑定未变时 `agent_transition(instance, request)` 复用原工作树和草稿，返回新制作句柄，旧句柄失效。若需换绑，保全资产、取消原空间再初始化。
5. 通过后先核对 Planner 当前待验请求，避免并发换绑。人工门槛须在合入前获得人工同意。用 `agent_finish(request, receipt, workAttempt)` 尝试合入并清理。request 为验收请求，workAttempt 来自制作请求的 attempt。确认各仓 main 已合入批准内容。正常收尾应看到 released=true。只将 agent_finish 的最终 receipt 原样传给 task_review。保留 Planner 的人工审批步骤。
6. 明确放弃时先保全资产，`agent_cancel(request, instance, revision)` 清理本次空间，制作中必须带当前 revision。验收中可省略 revision。主动取消调用 task_cancel，决定最终失败调用 task_fail。工具失败不会自动终结任务。

### 阻塞、清理异常与独立销毁

- 制作中或验收中，用 task_block 传 expectedState 和具体 reason 汇报临时障碍，解除时显式传 reason=null。该说明不阻止继续操作，切换阶段时清除。
- 清理确实失败且无法安全解决时，重试 agent_finish 或 agent_cancel，显式传 cleanupReason 说明保留原因。合并失败或批准内容不一致仍不能签发通过回执。检查 released=false 和异常记录的 reason、error、locations。通过时异常在签名 receipt.cleanupException 内，取消或失败时把返回的 cleanupException 交给 task_cancel 或 task_fail。保留现场时如无法调用本机入口，终止汇报也须如实填写异常和已知实际位置，避免填入凭据。
- 独立调用 agent_destroy(request, instance, revision) 释放持有的实例，制作未交付时须带当前 revision。先保全草稿。终态后仍可调用，不改 Task 或结案时的记录。重启后仅传原请求，只接受原仓库唯一可核实的 Task 登记，要求 detached HEAD 已由分支保全、无本地改动或忽略文件。不能确认时保留现场，使用原生 Git 核实和处理。

## 独立验收与中断

- 交给独立空间时制作交付显式传 keepWorkspace=false，释放本次工作树。同步首次提交 refs/studio/tasks/&lt;task&gt; 或后续 refs/studio/task-attempts/&lt;task&gt;/&lt;workAttempt&gt; 及所需 LFS 对象。Task Agent 用同一个入口 `agent_init(验收请求)`，无需创建制作树。同步副本只能验收。制作任务的 agent_finish 必须在能访问原制作仓库 Git 登记的环境中使用同一验收签名密钥执行。原仓库不可达时由 Task Agent 协调恢复访问。已有固定产物走 task_submit_artifacts，纯验收通过时 agent_finish 省略 workAttempt，跳过合并。独立验收被拒绝或放弃时用 agent_cancel 释放本机阶段。
- 标准合并逐仓预检，跨仓不原子。冲突、异常或归属不明时，Task Agent 用原生 Git 核对提交、注册、路径和本地修改，自行处理。内容变化必须更新、重交并重验。保持批准内容时可用原验收请求、同一签名密钥和回执重试 agent_finish，逐仓复核。只移除匹配的本次直接引用，历史版本和 LFS 保留。
- 进程断开不会授权丢弃制作树。重启后不自动认领遗留路径，由 Task Agent 保全并核对实际登记后处理。用 git worktree list --porcelain 核对原仓库的登记，包括其他槽位和移动后的工作树。保全私有改动并显式释放遗留工作树后，可凭已签通过决定重试正常收尾。禁止把一次签发回执、一次工具失败或临时目录消失直接当作终态。

## 通用 UE 能力配置（无游戏业务耦合）

参考 [profile.example.json](../ops/tools/validation/ue/profile.example.json)。UE 能力模块只负责引擎级通用事实：

- `files` 填写 `project`、`.umap` `map`、`UnrealEditor.exe`、`ClockScoped.exe`、`ffmpeg.exe` 与 `capturePython` 绝对路径。
- `repositories` 可仅填写 `path`（记录当前实际 `HEAD`）；若显式指定 `commit`，则核对 `HEAD` 与交付引用。
- `entry` 仅描述通用参数：`scope`（`window` / `round`）、`map` 包路径、`seconds`、`minSeconds`，以及可选的 `gamePort`、`extraArgs`、`passEnv`（禁传 `STUDIO_*`）和 `markers`（可选的通用起止日志正则 `start`/`end`/`windowEnd`）。
- 不解析任何特定游戏的玩法规则、计分逻辑或外部平台协议；玩法审查由游戏仓自身检验工具与 Task Agent 负责。
- 支持多组 `portPairs`（及可选多 `gamePort`）以支持并发窗口。`observe` 支持回放已完成/超时释放的实例结果，避免收尾竞态丢失已录证据。
- `audioPolicy="visual_only"` 仅允许用于冻结请求显式声明的 `ue_level_validation` 窗口验收，且音轨必须物理完整；`required` 策略与整局仍要求节目段有真实声信号。

## 证据保留

- 每次 UE 实录保留 `Trip.log`、`capture-armed.json`、`map-ready.json`、`capture-ready.json`、`av/origin.json`、`av/samples.mjpg`、`av/delivered-video.csv`、`av/process-pcm.s16`、`av/audio-packets.csv`、`av/native-clock.txt`、`av/source-video.csv`、`av/qpc-utc.csv` 以及封装核验后的 `av/mux.json` 与 `av/review.mp4`。
- `ClockScoped.cpp` 与构建脚本维护在 `ops/tools/validation/ue/clock/`。
