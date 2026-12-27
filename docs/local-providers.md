# 本机制作与 UE 验收

两个角色随同一个 Nano commit 发布。每台机器安装相同的发行包，禁止在现场生成或替换 Python 源码。每关一个精确请求和一份本机配置，同一模板可在两台机器各填两次。模板里的仓库、版本、路径、人数与关卡均为虚构值。机器分工由外部调用方决定。

**整局验收待独验。** UE 端直接使用单独安装的 R5 CLI 和原进程录制。仅为明确授权的受控离线关卡配置，不能作为自主玩家实局或质量结论。未配置时保留 `stage: null`。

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

使用发行包内的 `ops/providers/ue/r5` 和已审 R5 同版的四个本机项目文件。在包外建全新目录。为下列 PowerShell 变量填写发行目录、本机 R5 项目适配目录及新安装目录的绝对路径。保留现役安装和所有历史文件。

```powershell
$ErrorActionPreference = "Stop"
if (Test-Path -LiteralPath $Kit) { throw "Expected a new kit directory" }
Copy-Item -LiteralPath (Join-Path $Release "ops/providers/ue/r5") -Destination $Kit -Recurse
foreach ($Name in "ue_workspace.py", "fixture_child.py", "map_ready_capture.py", "round_timeline.py") {
    Copy-Item -LiteralPath (Join-Path $ProjectR5 $Name) -Destination $Kit
}
```

上述四个文件包含项目启动、受控服务、地图和对局标志，须与本机项目版本一起审核。共用部分直接采用 R5 既有 CLI、Job、锁和原始媒体处理。R5 解释器安装 `mcp==1.29.0`，运维父进程应保留 Windows 的 SystemRoot、WINDIR、COMSPEC、ProgramFiles、ProgramData 和 PATH 以运行 GPU 检查。禁止向 R5 透传服务凭证。

使用该版 register_laptop.py 的 `--help` 查看参数，显式填写本机项目、编辑器、原录制器、FFmpeg、采集及受控场解释器、关卡、地图摘要、版本、时长、槽、端口对、GPU、内存、磁盘和证据目录。也可用同版 freeze_profile.py 从已审的私有 registry 生成 profile。保持只读代码、输入检出、报告仓、runs、receipts 和机器预算目录分离。录制解释器须能导入 cv2 和 numpy。原录制程序的 SHA-256 必须匹配该版 scoped_capture 的 EXPECTED。没有对应的关卡驱动、挂载、工具或授权时禁止改名代用。

将本机配置副本中的 stage 换成以下结构。r5.path 指向含 server.py 的受保护目录。python.path 是可运行 R5 stdio 的解释器。profile.path 指向本机冻结的 R5 JSON。只为授权的受控测试设置 controlledFixture。不得将自主验收请求授予该配置。

```json
{
  "controlledFixture": true,
  "python": {"path":"X:/example/venv/Scripts/python.exe","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "r5": {"path":"X:/example/tools/ue_validation","sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
  "profile": {"path":"X:/example/private/level.profile.json","sha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"}
}
```

两个文件的 sha256 用原字节计算并小写。先核对可信 R5 发行清单，从 Nano 发行包 app/mcp 目录用 Nano 解释器计算 r5.sha256，汇总顺序由 validation/owned.py 的 MODULES 固定。以下命令不会启动 UE。

```powershell
python -B -c "from validation.owned import kit_digest; import sys; print(kit_digest(sys.argv[1]))" "X:/example/tools/ue_validation"
```

**交付源码或补丁时，把既有地图绑定到验收参考。** 在 Checkpoint 的 validationRequirement.inputs 声明地图槽，在 Task 的 files.references 给出该槽的仓库、完整仓内路径和 Git commit。验收请求保留原序的 outputs 和 references，二者合计必须恰好有一个 .umap。地图本身是交付物时才放入 outputs。source、工作输入和本机默认地图不能替代该引用。已冻结请求缺图时须重新绑定新 Task，不改写请求。

每个观测仓都须在 R5 repositories 中以实际 Git 根和验收机 HEAD 冻结。地图路径和实体摘要必须匹配 pins.map，其他观测文件由 Git/LFS 固定，无需再逐一登记文件 pin。已登记的 pin 仍须相符。预检、准入、录制检查和签验均核对 Git/LFS、挂载字节及 HEAD。

地图、所有参考和普通 Git 文件的版本必须等于对应的冻结 HEAD。Working 在 studio-deliveries 逐文件提交时，非地图交付可各有版本。该提交须可从本地 studio-deliveries 追溯、确实更改该路径，且冻结 HEAD 同路径的 Git blob 和文件模式完全相同。报告的 files 保存交付原版本，mountedHeads 保存各观测仓实际检出版本。验收机需预先同步发布引用与 LFS 实体，备好受审的干净构建。Provider 不切分支、不应用补丁、不编译。补丁在仓库中存在不能证明补丁已生效，仍须独验运行模块与交付源码的对应关系。

### 原生录制配套

`ops/providers/ue/clock` 维护原 ClockScoped 与 ClockBeacon 源码。需要复核构建时，在 x64 Native Tools 命令行进入空输出目录，执行 `"<发行目录>\ops\providers\ue\clock\build.cmd" "<本机编辑器目录>\UnrealEditor.exe"`。编辑器绝对路径在编译时固定。校准窗口仅供技术测试。运行时仍要求既有已审二进制及其固定 SHA-256，重编译产物需独立审核，不会自动获准。

在固定的进程回环录制器上，所有设备位置均为零时，必须核对原生 PID、窗口和起止时钟、每包 480 帧、逐包 QPC 与真实字节偏移、递增接收时间、完整画面区间和有效信号。报告明确标注 `devicePositionVerified=false`。缺包、错位、时间戳错误或者无有效信号均拒绝。设备位置可用时继续检查原始帧号。校准音无法证明游戏语音、整局覆盖或质量。

### 原有工具与证据

- agent_describe 和 agent_preflight 只读。静态预检回显 entry、地图 FileRef 和 mountedHeads。容量、可见窗口、录制和比赛仍待实测。
- agent_init 依据操作员配置启动 R5 的 `python -E -s -B -X utf8 server.py --profile <冻结文件>`。仅对同一 freeze 调用 workspace_init，重读输入和 ready 后才签 admission。UE 此时尚未启动。
- 首次 agent_validate 才触发 workspace_start。R5 自行管理进程、槽位、端口、超时和录制。继续轮询 agent_validate，内部用 workspace_observe 获取现状，再按同一租约 workspace_release。agent_cancel 或关闭只释放当前会话。任何阶段均不接受外传命令、路径、媒体、PID 或租约。
- 保留 R5 原生 receipts、runs/Trip-实例/Trip.log 与 av 目录。核对原生时间线、窗口 PID/HWND、WGC 帧时钟及程序窗口内 WASAPI 实包，调用原 mux_scoped.py 和 movie_audit 生成并完整解码 av/review.mp4。不切桌面、麦克风、离屏录制或历史录像。缺证和非正常退出不签收。
- 已登记的 preview 只验证实际窗口和采集，报告标明 preview 且拒绝 agent_deliver。整局必须有真实关卡驱动、完整对局时间线和独立审看。
- agent_validate 完成时报告写入独立 Git 仓 Reports/请求摘要/实例.json 并回读，受控模式和材料摘要均在报告中。实例名即 R5 实例，供本机授权的 Validation Agent 查阅原片。此时 decisions 为空。独立审看后用原 agent_deliver(request, decisions) 逐项按序提交，复核输入、报告及媒体后签署。报告不评定质量，技术错误不替代拒绝决定。

### 原生入口独验

本版预检、原生报告与验收结果均标明 `autonomousRound="refused"`。预览不能签整局。现有 Gold 会起受控服务并运行 StockContest.Review，Glass 使用集成场景。两者只可签受控检查。不得向受控配置授予自主任务，也不能靠改名、设标志或提交外部文件解锁。

独验时先从正式发布方取得真实地图、挂载、构建和已审入口。缺地图即停止。项目侧须在同版 R5 的 ue_workspace 中用原生入口启动本局，保留原 Job 和实例标识，让 map_ready_capture 在同一 PID/HWND 上覆盖首个有效事件至自然终局。由 round_timeline 从原生日志核对实际关卡、局号、参赛者、决策与执行回执、最终结算和退出，另核自主运行记录，排除受控驱动及测试音。仅有 STOCK_REVIEW、开局、窗口、计时或音画均不足。新入口、验收规则和工具摘要须独验后另行获准，当前候选不签自主局。

单独的 json_review 只测试 UTF-8 JSON，保留原 artifact_review 能力和原验收条件。测试时用 STUDIO_TEST_R5 和 STUDIO_TEST_R5_PYTHON 指定已审目录和解释器，可额外核对真实 CLI 的拒绝路径。再指定 STUDIO_TEST_R5_RECORDER 可核对原录制器摘要，验证源码和地图参考通过静态检查后，真实 CLI 拒绝合成工程。测试不调用真实 workspace_start。
