# 本机制作与 UE 验收

两个角色随同一个 Nano commit 发布。每台机器安装相同的发行包，禁止在现场生成或替换 Python 源码。每关一个精确请求和一份本机配置，同一模板可在两台机器各填两次。模板里的仓库、版本、路径、人数与关卡均为虚构值。机器分工由外部调用方决定。

**当前原生状态为 HOLD。** 参考的单独启动、录制与 CPU 检查不能组成自主对局。此包只含 Provider 和托管运行时契约，不含符合下文接口的真实自主运行时、UE 工程或独立评审服务。没有通过独验的固定入口时保持 `runtime: null`。此时可以预检，不能取得 UE admission 或结论。不要把现有脚本或普通可执行文件改名接入。

## 离线安装

1. 独验 commit 和 tree 后，用 `python -B ops/working_agent_release.py stage-code <本地源码仓> <完整commit> <新绝对目录>` 一次提取。核对 `release.json` 的 commit、tree 和每个文件的 SHA-256，两端使用同一包并设为只读。回退时保留旧包和对应配置，先停止新进程。不要覆盖现有安装、历史证据或 Git 引用。
2. 在包外建 Python 3.13 虚拟环境，用该解释器执行 `python -m pip install -r <发行目录>/app/requirements.txt`。确认可运行 Git 与本地 LFS，提前同步允许的提交、studio-deliveries 和 LFS 实体。使用独立非裸仓库，禁止在工作机自动拉取。制作仓只授权制作，验收使用只读发布副本与独立可写报告仓。规划项目须登记报告仓别名。
3. 从包内 `ops/providers/` 复制对应示例到包外受保护的本机目录。替换仓库别名、本地绝对路径、身份、资源约束和所有版本 pin。将本次 `task_request` 原样放到 `workGrant` 或 `validationGrant.request`，不增删字段。两者沿用协议的角色名 `working_agent`，按 provider 分别装配，只装载选中的执行角色。每个进程独立注入已有的 STUDIO_SIGNING_KEY，规划端只授予对应模式的公钥。不得将签名材料写入配置、命令、工程或日志。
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

以下是**待实机接线验证**的最小宿主接口。仅批准同版、独验过的 Windows 自主运行时后才可把 runtime 改为与 engine 同形的 pin。唯一启动形式是固定文件名 `NanoValidationRuntime.exe --nano-validation-v2`，无调用者参数。此名称是接口约定，现有 stage_entry.py 并不提供这个接口。不得从 MCP 传入路径、脚本、录像、命令、角色或用户提供的结果。

1. `agent_preflight()` 只核对静态绑定。Init 在两个根下新建同一个随机 instance 对应的独立目录，检查剩余空间和端口，写入运行目录 launch.json。受控运行时在 Windows Job 内启动，工作目录即该目录。读取 binding、criteria、stage、repositories 和 recording。必须核实真实模型后端、配额、授权、独立评审身份、固定版本工具及原生挂载。仅在此宿主内允许按已审发布调用 stage_entry.prepare 一次、按原生固定参数启动 UE 和指定 PID/HWND 录制。不得调用会再次准备目录的 run。不得混用历史录像、受控脚本、桌面捕获或预置退出。
2. 宿主独占端口、挂载固定版本并完成录制准备后，原子生成 ready.json，含原样 binding、宿主 pid、uePid 和均为 true 的 mountsVerified、captureArmed、autonomous、portsOwned。Provider 核对 UE 进程归属、映像路径与当前字节后签 admission。第一次 agent_validate 创建 start 文件才允许开始对局。后续轮询返回 running，超时或取消结束本次 Job。调用方不分配端口或进程。
3. 自然终局、完整取证与独立审核后才允许进程树正常退出。运行目录保存 ue.log、runtime.json（逐人真实模型决策、命令、终态回执和会话关闭）、results.json（同局机制时间线、终因及封存成绩）、modules.json（本 PID 实载模块的清单相对名与 SHA-256）。录制目录保存 full.mp4、capture.json、delivered-video.csv、audio.pcm 和 packets.csv。需要原始 100 ns QPC 帧时钟、48 kHz 双声道 s16le 实包及设备帧号。完整解码后比对时间和覆盖。精确字段与失败条件见 `app/mcp/validation/evidence.py`。
4. round.json 含同一 binding、pid、round、players、自然结束及释放事实、runtime、fixture、technicalErrors 与以上九份实际文件的 digests（文件名到 SHA-256）。review.json 含 requestDigest、reportDigest（round.json 经 canonical 规范化的 SHA-256）、independent 和逐条 decisions。宿主负责可信采集、保存原始审计、全局语义核验和真实独立评审。Provider 的一致性检查不能单独确立这些事实的来源。未实现或不能证明时禁止启用。
5. agent_validate 完成时将报告实际写入独立 Git 仓 Reports/请求摘要/实例.json 并回读。媒体留在受控目录，以实例及哈希追溯。agent_deliver(request, decisions) 只接受已经形成的原序决定，复核证据后签 Inspection。由外部持有者将 receipt 及 admission 交给 task_review 并回读。真实否定结论可以签署，工具故障和证据不足只报错。未交付可用 agent_cancel(request) 关闭。

CPU 回环仅用独立的 json_review，能力 artifact_review、等级 1、单一标准 `All pinned files parse as UTF-8 JSON`，每个文件不超过 1 MiB。它只能生成 cpu_json 报告。不得据此登记 UE 能力。上线门槛包括四个独立实局、跨机 Git/LFS 与报告回读、进程和端口回收、撤销、证据篡改拒签、独立签名核验及规划端完整签收。
