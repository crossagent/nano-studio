# 本机制作与 UE 验收

两个角色随同一个 Nano commit 发布。每台机器安装相同的发行包，禁止在现场生成或替换 Python 源码。每关一个精确请求和一份本机配置，同一模板可在两台机器各填两次。模板里的仓库、版本、路径、人数与关卡均为虚构值。机器分工由外部调用方决定。

**实机验收仍为 HOLD。** 同一发行包可以调用操作员已审的本机 Python 驱动。工程、模型、录制工具、每关驱动及独立评审均留在包外。未配好驱动时保持 `runtime: null`，允许静态预检，不能取得 UE admission。只有原始记录的关卡用 `capture`，禁止据此报验。

## 离线安装

1. 独验 commit 和 tree 后，用 `python -B ops/working_agent_release.py stage-code <本地源码仓> <完整commit> <新绝对目录>` 一次提取。核对 `release.json` 的 commit、tree 和每个文件的 SHA-256，两端使用同一包并设为只读。回退时保留旧包和对应配置，先停止新进程。不要覆盖现有安装、历史证据或 Git 引用。
2. 在包外建 Python 3.13 虚拟环境，用该解释器执行 `python -m pip install -r <发行目录>/app/requirements.txt`。确认可运行 Git 与本地 LFS，提前同步允许的提交、studio-deliveries 和 LFS 实体。使用独立非裸仓库，禁止在工作机自动拉取。制作仓只授权制作，验收使用只读发布副本与独立可写报告仓。规划项目须登记报告仓别名。
3. 从包内 `ops/providers/` 复制对应示例到包外受保护的本机目录。替换仓库别名、本地绝对路径、身份、资源约束和所有版本 pin。将本次 `task_request` 原样放到 `workGrant` 或 `validationGrant.request`，不增删字段。两者沿用协议的角色名 `working_agent`，按 provider 分别装配，只装载选中的执行角色。只给需要签名的进程独立注入已有的 STUDIO_SIGNING_KEY，规划端只授予对应模式的公钥。仅采集进程不注入密钥。不得将签名材料写入配置、命令、工程或日志。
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

首项 output 是已发布的 .umap。使用该版本的专用只读检出，每个仓的 HEAD、实际挂载普通文件和 Git/LFS 字节须一致。工作端交付并不更新验收检出。发布 pin 使用已有的 entry、digest（manifest SHA-256）、game_port、runtime_port、mcp_port 及 shows[entry] 的 root、commit、map_sha256。三端口不同，分别为游戏 UDP、运行时 TCP、MCP TCP。stageEntry、manifest、pin、engine、recorder 和已授权的 runtime 均用绝对 path 及文件 sha256 绑定。所有工具和发布文件必须位于受保护目录。workRoot、validationRoot、recordingRoot、输入仓、报告仓彼此隔离。提前创建目录并设置 ACL，运行时只能写自己的运行目录与录制目录，不能回写挂载或访问 Edit、签名环境和报告仓。Windows Job 管理进程生命周期，无法代替账户权限。

### 固定运行时接口与信任条件

发布清单的 sha256 字典应包含相对 DLL 路径与哈希。预检从清单同级 base 目录逐个测量文件，工具和发布目录必须与工作区及内容仓分开。

若 pin 中的节目根是 Git 仓库的子目录，repositories 仍填包含 .git 的仓库根，首个 output.file 包含从仓库根到地图的完整相对路径。地图须在该节目目录内。每关驱动还须核实地图包名、实际加载路径与请求文件一致。

把本机副本的 stage.runtime 替换为以下结构，示例摘要均为占位。使用实际 Python 解释器，避免转发进程改变宿主 PID。

```json
{
  "purpose": "capture",
  "python": {"path":"X:/example/python/python.exe","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "script": {"path":"X:/example/driver/record.py","sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
  "profile": {"path":"X:/example/driver/operator.json","sha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"}
}
```

Provider 仅执行 `python.exe -I -S -B -X utf8 <script>`。无 shell、额外参数或调用者指定的环境。Job 在恢复主线程前纳管进程，独占 validationRoot 下的 .slot，锁住并复算三份 pin。每个并行槽使用独立目录。工作目录为 validationRoot 下新建的 instance 目录，录制目录为 recordingRoot 下同名目录。脚本从 launch.json 读取 binding、stage、repositories、criteria、recording。stage.runtime.profile 指向只读的本地配置，驱动负责校验其中的依赖、关卡和后端，缺失时以非零退出。仅继承系统目录变量，TEMP 和 TMP 指向本次运行目录。驱动需显式定位受信工具和依赖，禁止读取服务签名或用户凭据。按数据处理请求字段，不得拼入命令。运行目录和依赖须有独立权限保护。

### 仅采集已有流程

使用 `purpose: "capture"` 的进程无需签名密钥，只注册 agent_describe、agent_preflight、agent_capture 和 agent_cancel。使用同一份冻结请求反复调用 `agent_capture(request)`。首次调用核验 Git、挂载、空间与端口后启动 Job，后续在 UE 存活时继续轮询。不能提交命令、录像或判断。启动失败或缺少驱动应关闭本次请求，检查本机日志。

- 驱动在 UE 启动后原子写入运行目录 process.json，内容为 `{"instance":"本次实例","pid":1234}`。Provider 必须在进程存活时核实 Job 成员和引擎映像。保持轮询，直到驱动退出。取消、超时或关闭会回收自己的进程树。
- 驱动只将本次运行的 ue.log 和录制目录的 full.mp4 交给 Provider，另在运行目录保存 capture.json，含原样 binding、同一 pid、影片摘要 sha256 和日志摘要 log。保留逐帧、声音、模型、实际模块与局内事件等原始材料。Provider 核实宿主和 UE 正常退出、子进程清空以及两份摘要。返回 captured 只表示取得这两份文件，gameplayVerdict 始终为 null。该模式不验证媒体完整性、玩家自主性或终局，不签发 admission、Inspection，也不写入任务。禁止将这类旧格式记录导入签收流程。

### 可签验收

只有具备以下全部条件并经过实机独验的驱动才可使用 `purpose: "validation"`。本机 Validation Agent 独立审看实局、判断质量并提供 review.json，采集脚本不得代填决定。MCP 只管理流程、校验绑定和持久化报告。

1. `agent_preflight()` 只核对静态绑定。Init 在两个根下新建同一个随机 instance 对应的独立目录，检查剩余空间和端口，写入运行目录 launch.json。受控运行时在 Windows Job 内启动，工作目录即该目录。读取 binding、criteria、stage、repositories 和 recording。必须核实真实模型后端、配额、授权、独立评审身份、固定版本工具及原生挂载。仅在此宿主内允许按已审发布调用 stage_entry.prepare 一次、按原生固定参数启动 UE 和指定 PID/HWND 录制。不得调用会再次准备目录的 run。不得混用历史录像、受控脚本、桌面捕获或预置退出。
2. 宿主独占端口、挂载固定版本并完成录制准备后，原子生成 ready.json，含原样 binding、宿主 pid、uePid 和均为 true 的 mountsVerified、captureArmed、autonomous、portsOwned。Provider 核对 UE 进程归属、映像路径与当前字节后签 admission。第一次 agent_validate 创建 start 文件才允许开始对局。后续轮询返回 running，超时或取消结束本次 Job。调用方不分配端口或进程。
3. 自然终局、完整取证与独立审核后才允许进程树正常退出。运行目录保存 ue.log、runtime.json（逐人真实模型决策、命令、终态回执和会话关闭）、results.json（同局机制时间线、终因及封存成绩）、modules.json（本 PID 实载模块的清单相对名与 SHA-256）。录制目录保存 full.mp4、capture.json、delivered-video.csv、audio.pcm 和 packets.csv。需要原始 100 ns QPC 帧时钟、48 kHz 双声道 s16le 实包及设备帧号。完整解码后比对时间和覆盖。精确字段与失败条件见 `app/mcp/validation/evidence.py`。
4. round.json 含同一 binding、pid、round、players、自然结束及释放事实、runtime、fixture、technicalErrors 与以上九份实际文件的 digests（文件名到 SHA-256）。review.json 含 requestDigest、reportDigest（round.json 经 canonical 规范化的 SHA-256）、independent 和逐条 decisions。宿主负责可信采集、保存原始审计，等待独立评审完成。Provider 的一致性检查不能单独确立这些事实的来源。未实现或不能证明时禁止启用。
5. agent_validate 完成时将报告实际写入独立 Git 仓 Reports/请求摘要/实例.json 并回读。媒体留在受控目录，以实例及哈希追溯。agent_deliver(request, decisions) 只接受已经形成的原序决定，复核证据后签 Inspection。由外部持有者将 receipt 及 admission 交给 task_review 并回读。真实否定结论可以签署，工具故障和证据不足只报错。未交付可用 agent_cancel(request) 关闭。

CPU 回环仅用独立的 json_review，能力 artifact_review、等级 1、单一标准 `All pinned files parse as UTF-8 JSON`，每个文件不超过 1 MiB。它只能生成 cpu_json 报告。不得据此登记 UE 能力。上线门槛包括四个独立实局、跨机 Git/LFS 与报告回读、进程和端口回收、撤销、证据篡改拒签、独立签名核验及规划端完整签收。
