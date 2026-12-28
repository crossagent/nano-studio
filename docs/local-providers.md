# 本机制作与验收 Provider

本机通过 `--stdio` 运行可复用的制作与验收工具进程，与同一个 Nano commit 发布。每台机器安装一份发行包和一份长期配置，直接接收来自 Planning 的 `WorkRequest`，无需为每个任务重新生成授权文件、计算本地软件/脚本 SHA-256 或重启进程。

Ed25519 公私钥只负责证明交付与验收回执确实由本机工具产生，防止 AI 伪造结果；私钥由 `STUDIO_SIGNING_KEY` 注入进程环境，规划端只存公钥。

## 离线安装

1. 使用 `python -B ops/working_agent_release.py stage-code <本地源码仓> <完整commit> <新绝对目录>` 提取发行包，核对 `release.json` 中的 commit 与文件列表。
2. 在包外准备 Python 3.13 虚拟环境，安装 `<发行目录>/app/requirements.txt`。确认 Git 与本地 LFS 可用。
3. 从 `ops/providers/` 复制模板到受保护目录，填写仓库别名、绝对路径和角色身份。
4. 由受信本机父进程以 `--stdio` 启动：
   `python -B -X utf8 <发行目录>/app/mcp/server.py --stdio --config <绝对配置路径>`

## Working：`local_git`

参考 [local-git.example.json](../ops/providers/local-git.example.json)。`workGrant` 为可选（省略即可跨任务长期复用）：

- `agent_init(request)` 核对 Git/LFS 输入与输出基线，创建 detached `--no-checkout` worktree，写入 Edit 和 `.inputs/<idx>` 副本，签署 `Admission`。
- 在临时工作树直接编辑源文件和 `.outputs/<idx>`，用 `agent_save(instance, revision)` 写入不可变版本，再用 `agent_deliver(request, instance, revision)` 交付所有声明的输出并签署 `DeliveryProof`。
- 交付完毕或 `agent_cancel` 会清理临时工作树，同一进程可立即承接下一个任务。

## Validation：`validation` / `artifact_review` / `ue_validation` / `json_review`

参考 [ue-validation.example.json](../ops/providers/ue-validation.example.json)。`validationGrant` 为可选，默认 `provider: "validation"` 按 `request.ability` 严格分流：

- **非 `ue_level_validation`（如纯代码/文档/配置 `artifact_review`）**：只读观测固定 Git/LFS 字节，支持 `agent_read_artifact` 读取文本摘录，`agent_validate` 或 `agent_deliver` 将报告写入独立 `reports` 仓库并回读确认后签署 `Inspection`。不需要 `.umap` 或 UE。
- **`ue_level_validation`**：仅在配置了 `stage.profile` 时可用（未配置时拒绝执行，绝不冒充 UE 签字）。通过包内 `ops/providers/ue/r5` 启动通用 UE5 `-game -d3d12` 窗口、采集真实 HWND 画面与进程回环 WASAPI 音轨、生成并校验 `av/review.mp4` 与 Git 报告，再由 Validation Agent 提交逐条决定。

## 通用 UE 配置（无游戏业务耦合）

参考 [native.example.json](../ops/providers/ue/native.example.json)。UE Provider 只负责引擎级通用事实：

- `files` 填写 `project`、`.umap` `map`、`UnrealEditor.exe`、`ClockScoped.exe`、`ffmpeg.exe` 与 `capturePython` 绝对路径（兼容旧 `pins` 写法）。不再要求对本机软件、脚本目录或 `buildManifest` 做防调包哈希链。
- `repositories` 可仅填写 `path`（记录当前实际 `HEAD`）；若显式指定 `commit`，则继续严格核对 `HEAD` 与交付引用。
- `entry` 仅描述通用参数：`scope`（`window` / `round`）、`map` 包路径、`seconds`、`minSeconds`，以及可选的 `gamePort`、`extraArgs`、`passEnv`（禁传 `STUDIO_*`）和 `markers`（可选的通用起止日志正则 `start`/`end`/`windowEnd`）。
- 不解析任何特定游戏的玩法规则、计分逻辑或外部平台协议；玩法审查由游戏仓自身检验工具与 Validation Agent 负责。
- 支持配置多组 `portPairs`（及可选多 `gamePort`）以支持并发窗口。`observe` 支持回放已完成/超时释放的实例结果，避免收尾竞态丢失已录证据。
- `audioPolicy="visual_only"` 仍仅允许用于冻结请求显式声明的 `ue_level_validation` 窗口验收，且音轨必须物理完整；`required` 策略与整局仍要求节目段有真实声信号。

## 证据保留

- 每次 UE 实录保留 `Trip.log`、`capture-armed.json`、`map-ready.json`、`capture-ready.json`、`av/origin.json`、`av/samples.mjpg`、`av/delivered-video.csv`、`av/process-pcm.s16`、`av/audio-packets.csv`、`av/native-clock.txt`、`av/source-video.csv`、`av/qpc-utc.csv` 以及封装核验后的 `av/mux.json` 与 `av/review.mp4`。
- `ClockScoped.cpp` 与构建脚本维护在 `ops/providers/ue/clock/`。
