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
  - 交付完毕或 `agent_cancel` 会清理临时工作树，同一进程可立即承接下一个任务。

### Task Git 收尾（外部调度器）

- Working Tools 只保存任务独立的 `refs/studio/tasks/T-...`（Task 更新后的新尝试使用 `refs/studio/task-attempts/T-.../<attempt>`），从本地 `main` 起步；Deliver 不是验收，也不改 main。Cancel 只释放本次临时工作区，已保存版本仍可读。
- 外部调度器须等 Planner 的 production Task 进入终态，再在持有对应仓库与 Working Tools 本地配置的机器运行：

  `python -B -X utf8 <安装目录>/app/mcp/task_closeout.py --config <Working Tools 配置路径> --codex-config <Codex config.toml> --project <项目 ID> --task <任务 ID>`

  默认使用现有 ~/.codex/config.toml 的 studio stdio Planner 配置，不读取或传递凭据。该 CLI 只读取 Planner `project_get`，不接受自报终态，不改 Planner。若任务仍 active/pending/human/rejected，拒绝关闭。
- success：核对确切已批准的 source/output 版本与目标路径，预检所有相关仓库，main 干净且可合并时逐仓整合；冲突报错，保留任务 ref 待处理。fail：仅丢弃该 Task 的独立 ref 与所有可证明为该 Task 所有的 Git worktree，不删其他任务或 legacy refs。
- 调度器必须先停掉该 Task 的所有 Working 会话，避免终态收尾与跨槽位写入竞态；本地槽位锁与仓库内 Task 锁会拒绝同槽位或跨槽位的同 Task 活跃会话。关闭成功再安排下一阶段。跨仓合并不是原子事务；部分整合后失败会明确拒绝关闭，重试前会重新核对确切批准字节。
- 旧 `studio-deliveries` 与 LFS 历史不改写。远端读副本需按任务同步对应 task ref 和 LFS 对象，终态成功后同步 main；该 CLI 不 push，不做旧交付迁移。失败任务放弃后，未合入 main 的版本可能不再可读。

## Validation Tools（`tool: "validation"`）

参考 [validation.example.json](../ops/tools/validation.example.json)。

- Validation Tools（MCP）是**标准只读观测与报告流程底座**，通过 `capabilities` 挂载**进程内验证能力模块**。当前内置能力模块：`ue_level_validation`。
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
