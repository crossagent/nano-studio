# 本机制作与 UE 验收

两个角色随同一个 Nano commit 发布。每台机器安装相同的发行包，禁止在现场生成或替换 Python 源码。每关一个精确请求和一份本机配置，同一模板可在两台机器各填两次。模板里的仓库、版本、路径、人数与关卡均为虚构值。机器分工由外部调用方决定。

**普通入口待实机独验。** 两机共用包内 R5 和原进程录制。每次授权固定一个窗口或一局，技术报告不判定玩法。未配置时保留 `stage: null`。

## 离线安装

1. 独验 commit 和 tree 后，用 `python -B ops/working_agent_release.py stage-code <本地源码仓> <完整commit> <新绝对目录>` 一次提取。核对 `release.json` 的 commit、tree 和每个文件的 SHA-256，两端使用同一包并设为只读。回退时保留旧包和对应配置，先停止新进程。不要覆盖现有安装、历史证据或 Git 引用。
2. 在包外建 Python 3.13 虚拟环境，用该解释器执行 `python -m pip install -r <发行目录>/app/requirements.txt`。确认可运行 Git 与本地 LFS，提前同步允许的提交、studio-deliveries 和 LFS 实体。使用独立非裸仓库，禁止在工作机自动拉取。制作仓只授权制作，验收使用只读发布副本与独立可写报告仓。规划项目须登记报告仓别名。
3. 从包内 `ops/providers/` 复制对应示例到包外受保护的本机目录。替换仓库别名、本地绝对路径、身份、资源约束和所有版本 pin。将本次 `task_request` 原样放到 `workGrant` 或 `validationGrant.request`，不增删字段。两者沿用协议的角色名 `working_agent`，按 provider 分别装配，只装载选中的执行角色。为每个 Nano 角色独立注入对应的 STUDIO_SIGNING_KEY，规划端只授予对应模式的公钥。不得将密钥传入 R5。不得将签名材料写入配置、命令、工程或日志。
4. 由受信的本机父进程独占标准流，执行 `python -B -X utf8 <发行目录>/app/mcp/server.py --stdio --config <绝对配置路径>`。stdio 没有监听端口，调用权限由启动环境和 OS ACL 限定，不得转发到共享网络。规划角色不支持此入口。配置在每次调用时复核，修改或撤回后应结束进程。新请求重启独立子进程。已完成结果仅在本进程内重放。
5. 从源码根用临时测试环境执行 `python -B -m unittest discover -s tests -p test_provider_stdio.py` 和 `python -B -m unittest discover -s tests -p test_native_evidence.py`。测试不需要数据库。批准生产前仍须走下述实机检查。

## Local Git Repository Provider

使用 [local-git.example.json](../ops/providers/local-git.example.json)。只接受授权的 work 请求。能力和等级随该次授权，调用方在本机直接使用编辑工具。Provider 不调用任意命令或选择编辑器。

- `agent_init(request)` 获取既有槽锁，验 Git/LFS 固定输入、输出基线与 Edit，返回 admission、workspace、instance 和 revision。实际临时目录为配置的 root 下的 workspace。现有源从 source.version 创建 detached worktree，新建源使用已初始化仓库的 HEAD。使用 --no-checkout，仅在 source.file 放入实际 Edit，按 inputs 零起始顺序提供 `.inputs/0` 等副本。没有全工程检出。工作树和源仓共享 Git 元数据，仅授权可信的本机制作账户。
- 直接编辑该文件。交付同仓同名 Edit 不需要导出。其余交付按 **outputs 的原下标** 放入 `.outputs/1` 等普通文件。不要修改 .git 或执行 git add、commit、checkout。每次编辑后可用 `agent_call(instance, action={"kind":"inspect"}, revision)` 查看 Edit 摘要。外部文件修改不会主动更新 revision。
- `agent_save(instance, revision)` 固定 Edit 和导出摘要。用最新 revision 调用 `agent_deliver(request, instance, revision)`。由原有 GitRepository 对所选字节执行基线检查并发布，原检出保持不变。将所有 proofs 和本次 admission 交给 task_submit。多文件发布逐项执行，发生冲突时先 agent_status 核对已写版本，不盲目重投。
- `agent_cancel(request, instance, revision)`、到期、正常关闭或交付会清理临时树，未保存的本地修改会丢失。已发布版本保留。强制终止后须人工核对残留 worktree。槽繁忙、版本错误、LFS 缺失或编辑失败直接返回调用方。

## UE Validation Provider

使用 [ue-validation.example.json](../ops/providers/ue-validation.example.json)。能力固定为 ue_level_validation，每次绑定一关。inputs 必须为空。只观测 outputs 再观测 references，source 不授予读写权限。若 Edit 本身就是交付物，只按 outputs 读取。独立报告仓不能用作 source 或观测仓。

### 本机配置

直接使用包内 `ops/providers/ue/r5`，不再从旧安装拼装四个脚本。R5 使用已装发行依赖的 Python，capturePython 可独立指定，须能导入 cv2 和 numpy。保留 Windows 的 SystemRoot、WINDIR、COMSPEC、ProgramFiles、ProgramData 和 PATH。预算目录须预先建立，和 runs、receipts、独立报告仓、代码、内容仓各自分离。沿用本机已审 ClockScoped 和 FFmpeg。不要覆盖已有实例。

1. 由构建方先提供已审的 base_release 格式 1 清单及经独立确认的 SHA-256、实际 UBT .target、.modules 和 DLL。base_commit 是编译时的源码 HEAD，发布方负责干净构建与来源证明。不得在验收机从待验 DLL 重新计算一份可信清单。直接使用已有原工程入口或已准备的挂载入口，不复制工程。清单中 world 下的相对产物路径须在 .uproject 所在目录解析到相同字节。
2. 在包外按 [native.example.json](../ops/providers/ue/native.example.json) 填写本机 registry。文件名、资源值均需核实。使用真实插件包名，`modules` 列出必加载的游戏模块，涵盖每个被验源码所属的 Source 子目录。主项目模块自动加入。不要把私钥、签名材料、访问令牌放入文件。复核登记的地图、构建清单及录制器摘要，保留原始 UBT 回执。
3. 由操作员运行 `python -B ops/providers/ue/r5/freeze_profile.py --registry <registry> --out <新profile>`。这一步不启动 UE。保持 profile 只读。仅从已核准的 profile 和发行包生成本机 station。复制 ue-validation.example.json，删除 validationGrant，填写仓库别名、身份和下列 stage 字段。buildManifest 填独立核准的清单摘要。controlledFixture 与本次实际服务类型对应。

```json
{
  "controlledFixture": true,
  "buildManifest": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
  "python": {"path":"X:/example/venv/Scripts/python.exe","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "r5": {"path":"X:/example/release/ops/providers/ue/r5","sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
  "profile": {"path":"X:/example/private/level.profile.json","sha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"}
}
```

两个文件的 sha256 用原字节计算并小写。先核对可信 R5 发行清单，从 Nano 发行包 app/mcp 目录用 Nano 解释器计算 r5.sha256，汇总顺序由 validation/owned.py 的 MODULES 固定。以下命令不会启动 UE。

```powershell
python -B -c "from validation.owned import kit_digest; import sys; print(kit_digest(sys.argv[1]))" "X:/example/release/ops/providers/ue/r5"
```

4. 笔记本原 task.py 和 role.py 只传原始请求和本机 station，去掉两处 `outputs[0]` 的地图假设。从包根运行以下共享入口。bind 复用 Validation 的 CPU 预检，不需要签名密钥。它完整保留请求顺序，不会改写旧配置。成功后以生成的 grant 启动独立角色。工作端照旧，规划端无新工具。

```powershell
python -B -X utf8 ops/providers/ue/bind.py --station $Station --request $Request --out $Grant
if ($LASTEXITCODE) { throw "Native grant refused" }
python -B -X utf8 app/mcp/server.py --stdio --config $Grant
```

**交付源码或补丁时，把既有地图绑定到验收参考。** 在 Checkpoint 的 validationRequirement.inputs 声明地图槽，在 Task 的 files.references 给出该槽的仓库、完整仓内路径和 Git commit。验收请求保留原序的 outputs 和 references，二者合计必须恰好有一个 .umap。地图本身是交付物时才放入 outputs。source、工作输入和本机默认地图不能替代该引用。已冻结请求缺图时须重新绑定新 Task，不改写请求。

每个观测仓都须在 R5 repositories 中以实际 Git 根和验收机 HEAD 冻结。地图路径和实体摘要必须匹配 pins.map，其他观测文件由 Git/LFS 固定，无需再逐一登记文件 pin。已登记的 pin 仍须相符。预检、准入、录制检查和签验均核对 Git/LFS、挂载字节及 HEAD。

可以直接使用已有的 Git linked worktree。在 station.repositories 和 R5 repositories 填同一个候选工作树的本机绝对路径，冻结该树的 HEAD，保持主检出不动。必须由正常非裸仓的 Git 工作树元数据双向登记。共享的对象、发布引用及 LFS 实体由 Git 公共目录提供。报告仓须独立，不能使用输入仓的另一个工作树。录制、回执与预算目录也须避开主检出和候选树。

独立 C++ 测试可作为原样交付保留。仅当同一仓的同一组件已绑定 Source 模块时，才将与 Source 同级的 Tests 目录下直属的 `*Test.cpp` 或 `*Tests.cpp` 记入 `nonRuntimeTests`。预检和报告包含原始引用、字节数及 SHA-256。该记录不证明测试通过，CPU 执行结果须由 Validation Agent 核对。Source 模块内的测试仍须验证对应 DLL。

地图、所有参考和普通 Git 文件的版本必须等于对应的冻结 HEAD。Working 在 studio-deliveries 逐文件提交时，非地图交付可各有版本。该提交须可从本地 studio-deliveries 追溯、确实更改该路径，且冻结 HEAD 同路径的 Git blob 和文件模式完全相同。报告的 files 保存交付原版本，mountedHeads 保存各观测仓实际检出版本。验收机需预先同步发布引用与 LFS 实体，备好受审的干净构建。Provider 不切分支、不应用补丁、不编译。补丁交付须另带实际参与编译的对应源文件引用或交付。Agent 仍须核对补丁实际作用。

Working 保存时仍须核对授权和基线。若 studio-deliveries 当前同路径的 Git blob 和文件模式都未变，返回最近一次实际改动该路径的发布提交，不写空提交。首次发布仍须把该路径写入发布分支。

旧空提交不能作为逐文件发布凭据。ValidationGrant 只包含验收请求，不携带已验签的制作回执。由外部调度保留原任务及签名，另建有明确基线的制作任务。核实当前发布历史后，可将既有版本用作新请求的基线。重新执行 Init、Save、Deliver 和 task_submit，按新提交取得验收请求，重新绑定并预检。禁止直接替换旧请求或回执中的版本。

### 原生录制配套

`ops/providers/ue/clock` 维护原 ClockScoped 与 ClockBeacon 源码。需要复核构建时，在 x64 Native Tools 命令行进入空输出目录，执行 `"<发行目录>\ops\providers\ue\clock\build.cmd" "<本机编辑器目录>\UnrealEditor.exe"`。编辑器绝对路径在编译时固定。校准窗口仅供技术测试。运行时仍要求既有已审二进制及其固定 SHA-256，重编译产物需独立审核，不会自动获准。

进程回环录音全段核对原生 PID、窗口、起止时钟、逐包 QPC、真实字节偏移和递增接收时间。两次校准的 QPC 和 UTC 都必须严格递增，覆盖采集起点、视频终点及录制器退出观察。PCM 必须声明整数 48000 Hz、2 声道和 16 位。设备位置全为零时，每包必须有 480 帧，报告标注 `devicePositionVerified=false`。设备位置可用时另查原始帧号。原始 PCM、包索引和时钟都保留。时钟无效、来源不符、文件截断或字节错位均拒绝。

ClockScoped 先发送视频终点，再等待回环线程退出。读取端对同一子进程等待成功后，记录退出观察上界 `recorderExitQpc100` 和原始包索引摘要 `audioPacketsSHA256`。样本越过视频终点或接收晚于终点一个 10 ms 包周期时，仅允许从末帧之后连续排空，逐包记入 `drainPackets`。最多三个 480 帧包，接收不得早于包结束、晚于退出观察，距视频终点和包起点各不得超过三个周期。缺少退出证据、侵入节目或靠尾包补足末帧均拒绝。原始时钟不移动，尾包不计入节目信号。

普通入口用本次 capture-ready 的 QPC 区分加载预滚和实录。完全在就绪前的时序缺陷逐项记入 `preRollDefects`。审看副本按原连续区间直接封装双声道 PCM，使用分片 MP4 保存缺口。以首帧为零点，按 48 kHz 采样格定位 QPC，解码后逐包核对精确的跳点、帧数和实际跨度。不补静音。FFmpeg 必须支持分片 MP4 中的 PCM，无法完整解码时拒绝。跨越就绪或就绪后出现缺包、重叠、断流都拒绝，即使首个交互事件更晚。验收时仅在实际节目段测量信号。

审看 MP4 的 H.264 按首帧起算的 QPC 毫秒时间戳编码，关闭 B 帧重排。每隔 0.5 秒在下一张实帧开启可跳转分片，加载停帧原样保留。全量解码后用 PyAV 核对两轨起止、容器时长、首 DTS 和分片索引，从节目起点、中点、终点分别回跳至前一关键帧并解码到目标画面。结果记入 `decodedMovie.playback`，时长误报、缺少索引或跳转解码不符均拒绝。

审看校验从原始包表、PCM、首帧和停止时钟独立重建保留区间，逐块核对 FFmpeg 实际解码的时间和 SHA-256。核对通过后将全部保留 PCM 的 SHA-256记入 `decodedMovie.decodedPCMSHA256`。两轨的索引须对应实际分片和样本字节位置。`visual_only` 下的静音同样逐字节核对，增音、消音和替换均拒绝。

分片头 `mvex/mehd` 按 48 kHz 影片时钟写入两轨实际较晚终点；`tfra` 定位使用其 `moof` 内目标轨道的真实 `traf` 序号。仅在新生成的临时 MP4 内复用 FFmpeg 编码器标签空间，不移动分片，不修改原始录像资料。WinRT 的时长和定位须直接回读；这不能证明 WPF 已成功解码 PCM，静音测试也不证明游戏事件有声。

`physicalIntegrity` 表示所查时段的物理完整性，`peakS16`、`nonSilent`、`aboveThresholdWindowFrames` 分别报告峰值、是否超过 80、超过 80 的立体声帧数。一次越阈不能证明事件有声。要求声音时保留默认 `required`，由 Validation Agent 对照录像和日志逐项判断。

仅当[冻结验收要求](protocol-design.md)明确写入 `audioPolicy=visual_only` 且入口为 `native-window`，物理完整的静默节目才可交给 Agent 审看。R5 在整个稳定段静默时报告 `silent_window`。验收端另查实际节目区间，并在 `agent_validate` 和 Git 报告中保留 `audioPolicy`、`programAudio` 及静默时的 `observed=false`、`nonSilent=false`。判定仍由 Agent 提交。`evidence_error`、损坏或缺失的音轨始终拒绝。整局、预览和旧受控入口拒绝 `visual_only`。本机配置、自由文本、夹具和 Agent 决定均不能改写策略。`bind.py` 直接绑定 Planner 导出的完整请求，无独立策略开关。

### 原有工具与证据

- agent_describe 和 agent_preflight 只读。静态预检回显 entry、地图 FileRef 和 mountedHeads。容量、可见窗口、录制和比赛仍待实测。
- agent_init 依据操作员配置启动 R5 的 `python -E -s -B -X utf8 server.py --profile <冻结文件>`。仅对同一 freeze 调用 workspace_init，重读输入和 ready 后才签 admission。UE 此时尚未启动。
- 首次 agent_validate 才触发 workspace_start。R5 自行管理进程、槽位、端口、超时和录制。继续轮询 agent_validate，内部用 workspace_observe 获取现状，再按同一租约 workspace_release。agent_cancel 或关闭只释放当前会话。任何阶段均不接受外传命令、路径、媒体、PID 或租约。
- 保留 R5 原生 receipts、runs/Trip-实例/Trip.log 与 av 目录。核对原生时间线、窗口 PID/HWND、WGC 帧时钟及程序窗口内 WASAPI 实包，调用原 mux_scoped.py 和 movie_audit 生成并完整解码 av/review.mp4。不切桌面、麦克风、离屏录制或历史录像。缺证和非正常退出不签收。
- 已登记的 preview 只验证实际窗口和采集，报告标明 preview 且拒绝 agent_deliver。整局必须有真实关卡驱动、完整对局时间线和独立审看。
- agent_validate 完成时报告写入独立 Git 仓 Reports/请求摘要/实例.json 并回读，受控模式和材料摘要均在报告中。实例名即 R5 实例，供本机授权的 Validation Agent 查阅原片。此时 decisions 为空。独立审看后用原 agent_deliver(request, decisions) 逐项按序提交，复核输入、报告及媒体后签署。报告不评定质量，技术错误不替代拒绝决定。

### 原生入口独验

- Laptop 大厅 CP01 使用 `scope=window`、`runtime=fixture`、`controlledFixture=true`。入口为 `/CausalStageLobby/Environment/L_Lobby -game -d3d12`。不带 LobbyReview、LobbyTestTrip、ExecCmds。端口对依次为回环 TLS、UE MCP，gamePort 为本局 UDP 端口。causal-stage.test 仅指向 127.0.0.1。在 agent_init 前由本机操作员准备既有回环 TLS 服务和 LocalBridge。ca 与 serverCertificate 为公开 PEM，R5 核对对端和监听 PID。需要场内投票时，按 registry 的 room、全新 session 和 port 运行原 `python -m causal_stage_external_input.bridge simulate --room <room> --session <session> --port <port>`，保持 stdin 打开。仅向桥和本次验收进程环境注入同一临时 CAUSAL_EXTERNAL_INPUT_TOKEN，R5 只转交给启用 audience 的 UE。不得把令牌写入日志。外部服务保持到 release，不由 Provider 启停。
- 在 agent_validate 轮询中等到同一实例的 `mapReady=true` 且 `captureStage=recording`，结合 Trip.log 确认普通投票已开放，才能经桥向当前会话发真实场内事件。保留原输入和接收日志。单有 map-ready 或 native-clock 不足以放行输入。稳定后至少实录 30 秒，有封盘时标时须覆盖封盘前完整 30 秒。Agent 核对同一轮实际开放、输入时序、计票和结果。无需等下一场完赛。夹具来源始终保留，不能据此签自主整局。
- Home 整局将 entry 改为 `scope=round`、`runtime=live`，去掉 audience，设置真实地图、模块、时长和资源，加入 files.runtimePython，指向实际监听进程的 Python 映像，stage.controlledFixture 设为 false。只在另获授权后接入已启动的正式 `python -m causal_stage_runtime.application.main` 回环 TLS 实例。不得为验收自行启动计费服务。Gold 不得用 StockContest.Review 替代真实入口。Minority 缺正式地图时停止。旧 preview 拒签，旧受控入口不能签通过。
- seconds 是本机已核准的录制上限，5 至 600 秒，须给加载、开场和结束留余量。出现原窗口即录，至进程自然退出或上限后仅关闭自有窗口。原片、QPC、capture-armed 和 map-ready 全段保留。从地图就绪后的首帧连续实录至少 1 秒且有可见画面后，写入同一 PID/HWND 的 capture-ready.json。minSeconds 从该信号起算。地图就绪后首帧至末帧及实际节目段均要求至少 8 fps、帧间隔不超过 2 秒，不允许在卡顿后重选起点。整局从原始首个交互事件到同局自然终局必须全在稳定段内。整局及所有 `required` 请求在节目峰值 S16 不超过 80 时保留实测值并拒绝。
- 在 runs 下按实例读取 Trip.log、loaded.json、原始 av 及审看副本。录制时核对 Job、PID、进程创建时间、模块路径和字节。加载记录须在实际录制时段内，签验前再次核对提交、文件、构建、报告、原始材料和回执。
- `agent_review_required` 仅表示整局材料可供独验。Agent 逐项对照原片、原始日志、同一局身份、自主决策执行及自然结算。只看到技术结束、超时关窗或缺少开局、结果、真实自主记录时不得判通过。Provider 不解析关卡业务规则。验证失败不生成通过签名。

单独的 json_review 只测试 UTF-8 JSON，保留原 artifact_review 能力和原验收条件。测试时用 STUDIO_TEST_R5 和 STUDIO_TEST_R5_PYTHON 指定已审目录和解释器，可额外核对真实 CLI 的拒绝路径。再指定 STUDIO_TEST_R5_RECORDER 可核对原录制器摘要，验证源码和地图参考通过静态检查后，真实 CLI 拒绝合成工程。测试不调用真实 workspace_start。
