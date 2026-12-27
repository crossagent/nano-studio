# 谁在执行？Working Agent 与当前会话

**Working Agent 是承接工作的角色；Self 仅表示发起请求和继续推理的是同一个 Agent。** 规划端保存调用者选择的角色及会话，不替人选择账号、品牌、计费方案、机器或工具。一个程序的 CLI、MCP、Blender 或 UE 编辑器都不是另一位 Agent。

| 场景 | 谁决定下一步？ | 工作现场和返回值 |
|---|---|---|
| Dot 从当前对话自己编辑 | 仍是发起请求的 Dot 会话；Studio 不调用模型 | 工作端将同一请求及调用者引用关联到临时 workspace lease；Dot 调用语义工具并提交真实导出 |
| Dot 把同一需求交给另一个 Agent | 接收方在自己的 Harness / 会话里判断和执行；包括有权限的 Codex 会话 | 远端保存 job 与**自己原生会话**的对应关系，持有工作目录、工具、额度与签名身份；Dot 查询同一次尝试 |
| Dot 只借 Codex 环境的文件 / 工具 | 仍是 Dot；使用 Codex 的工具不等于唤起 Codex 推理 | 不能据此称「借用了 Codex 模型额度」，也没有转移对话 |

Studio 的 `caller={agent,scope,session}` 是不透明的相关标识，不是认证、计费凭据、会话恢复令牌或完整上下文。重复接受**仍然活跃**的同一调用者/请求可取回同一 lease 和最新 revision。工具调用不启动第二个推理客户端；这不是平台计费数据，也不意味着当前对话后续推理免费。新对话不能靠填同一个字符串恢复模型上下文。不要传原生 token、API key、聊天记录或付款信息。

## 三个要分开的问题

1. **谁在做（executor）？** 若由当前 Dot 自己判断下一步，实际执行者是 Dot，不是提供工具的端点签名身份；若交给某个 Codex 会话承接，执行者才是该独立 Agent。没有提交自己身份的只读检查不虚构推理者。
2. **在哪做（environment）？** 工作环境是获准的逻辑现场：哪台机器上的工具／仓库／工作区由操作员配置。环境可独立命名，不把文件系统绝对路径放进需求；远端没有声明时就是未知。使用 Home 的 Codex 工具或 Blender 不会自动换推理者，同一个工具也不代表同一原生会话。
3. **带什么上下文（context）？** Self 默认沿用**原会话里用户的原文和已有上下文**，不是先让另一个模型总结再转发。工作工具只收任务所需的请求、动作和不透明引用，不记录私人对话。给外部 Agent 时，调用方通过原生 send／调用直接向选定接收会话发送固定 WorkRequest（目标、每项标准、输入/输出、版本）、摘要绑定和显式撰写的自包含任务上下文；规划端只冻结绑定，不接收或保存正文。可从选定 Activity 中选择相关 Thread 指针，仅作为来源记录；无需读取源会话，不代取历史、不自动转译聊天。接收方在自己的实际会话承接，不因源 Thread 不可读而拒绝，也不换模型或另找提供者或继承调用者账单。平台截断、权限和持久原生会话恢复由各自 Host 决定。

## 调用示例（同一个规划需求）

1. 向规划端 `task_request(..., mode="work")` 取冻结的 WorkRequest；查询各 Working Agent 的 `agent_describe`。由调用方比较 ability、等级、仓库权限、用途和可用性。
2. 只向所选端点发 `agent_accept(request, caller={agent:"dot", scope:"private-scope", session:"opaque-ref"})`；没有 `execution.kind` 或 Self/Agent 路由。工具型端点返回临时 instance / revision，调用者操作；独立会话端点返回 job 状态，不让调用者控制它的编辑器。
3. 工具型现场以 `agent_call → agent_save → agent_export → agent_deliver` 取得不可变源、导出及证明；任何写操作必须给最新 revision。独立执行者以 `agent_status / agent_deliver` 查询同一请求，不因响应断线而新建工作。`agent_cancel` 向相同所有者取消；未确认不等于已停费。
4. 调用方以 `task_submit` 登记证明及实际工作会话；所选 Validation Agent（Self 或 external）按冻结输出检查，调用方再交 `task_review`。签名不是审核通过。验收通过也不是上下文或账单证明。

## 外部 Harness 的线协议 v3

旧 v2 已冻结的仅 Thread 交接不被转换或冒充一次 v3 交接；保留历史，仍需工作时另开任务／尝试。外部验收不能使用本次工作者的同一个原生会话；标为 Self 的检查不是独立外部验收。

每个端点只配置一个执行身份；若使用 Harness，配置桥接端口、公钥、能力和仓库授权。HTTPS 跨机路由、模型接入和原生会话 `resume` 均不是 Studio 的自动功能。此版本的操作员桥接仅连接固定 loopback `POST /studio-harness/v3`，使用单独的 32+ 位字母数字 bearer，在接收方本机交接冻结的任务契约及摘要绑定、调用方直接发送的自包含上下文、可选 Thread 来源引用，不转发模型密钥或线程访问凭证，不自动读取、复制或转译原对话。

* 调用方先用 `task_prepare_handoff(project, task, mode, activity, contextDigest, threads=[])`，选择来源 Activity，在发方对实际的非空、非纯空白、自包含正文 `context`（最长 16384 字符，不改变空格、换行或 Unicode 内容）计算 UTF-8 SHA-256，只向规划端提交 `contextDigest`，可选登记其成员 Thread 作为来源（默认 `[]`）。返回 `{request,handoff:{requestDigest:"...",contextDigest:"...",threads:[...]}}`。发方通过原生 send／调用把 request、handoff 与单独的 `context` 直接送入目标会话；接收方本机调用 `agent_accept(request,handoff,context)`。Nano 云规划、Task、PostgreSQL、签名记录均不保存正文。任务已关联活动时只接受该活动；未关联的任务可显式选择来源，这不为任务或执行者新增活动归属。同一来源、两项摘要绑定和引用重复准备是幂等的；不能为同一已准备尝试替换交接。
* start: `{protocol:3,op:"start",job,requestDigest,request,handoff:{requestDigest:"...",contextDigest:"...",threads:[...]},context:"..."}`。status/cancel 不发送正文。接收方本机仅凭冻结的 WorkRequest 和直接收到、经摘要校验的自包含正文即可启动自己的 job；源 Thread 引用可为空，即使不可读也不妨碍启动。规划端只核对任务关联的 Activity 与任何给定成员引用，**不是**跨宿主聊天阅读器。交付内容仍由冻结的目标、标准、文件与版本界定；交接上下文和来源引用不改写验收标准或增加授权，不允许改投其他 Harness。
* job 取 [执行身份,task,planVersion,attempt] 的规范 JSON SHA-256，requestDigest 取整个请求的规范 JSON SHA-256（键排序、无空格、ASCII escape）。规划端生成 `handoff.requestDigest`，与整份冻结 WorkRequest 的摘要一致，覆盖目标、标准、文件版本及 attempt 等全部字段；发方生成 `handoff.contextDigest`（精确 UTF-8 正文的 SHA-256）。接收端须在开工前核对两项摘要。AgentAttestation 的签名继续覆盖 request 和 handoff，不签入正文。摘要不是新凭据或仓库授权；不回退 v2。Harness 自行按 job 持久去重，先登记再开始推理；请求或交接内容冲突返回 409。先验证 Dot→Codex 和 Codex→Codex 的原生直接发送；由已授权 Host 关联 job→实际接收会话 ID，并对同一 job 查询／取消同一会话；本仓库不另建跨平台适配，不宣称未验的宿主连接或外部在线签名已实现。
* 回复 `{job,requestDigest,status,proofs,receipt,attestation}`，状态 queued/running/succeeded/failed/cancelled。succeeded 必须带与绑定角色匹配、包含实际原生会话引用的签名 AgentAttestation。工作返回按顺序签名的全部 ExportProof；验收返回 Inspection、逐项 decisions（在 attestation 内），不允许导出。证据签名与会话身份签名可不同（配置 evidencePublicKeys）；起始响应丢失为 acceptance_unknown，不自动重放。退出码 0 或自然语言自报成功都不是证明。
* 测试用确定性离线 Harness 有独立 Git、签名和 job 状态；该 fixture 不是原生 Codex、云账单或真实 Dot 工具挂载的实测。

**原生宿主限制：** [Google Antigravity ACP 官方 Sessions 文档](https://antigravity.google/docs/ide/extensions/acp/#sessions) 说明，ACP 可加载或恢复 CLI 保存的会话，也可自动导入旧 ACP 扩展保存的会话，但 App / Antigravity IDE 的原生会话不会出现在该列表中，尝试加载、恢复或派生会返回 `-32002`。派生会话是新会话，不是原 Thread；不能用导入副本或新会话冒充 IDE 中的原 Thread。源会话无法访问不是外部交接的阻碍：指定接收者可凭自包含上下文在自己的原生会话开始任务；不得把接收会话冒充原 Thread，也不得改投其他模型或提供者。

## 四组原生会话对照（上线验收，不是单元测试）

| 宿主 | 对照：直接做与自检 | 试验：Nano Self/Self |
|---|---|---|
| Dot | 同一真实 Dot thread，直接用原生工具 | 同一 Dot 的当前 thread 作为 scheduler、workingAgent、validationAgent；通过已挂载候选 MCP 调用工具 |
| Codex | 同一真实 Codex thread，直接用原生工具 | 同一 Codex 当前 thread，其他条件相同；不用另起 CLI/model API |

1. 每个宿主准备两组等难度的**合成**文本源／输出及一项可观察标准；固定模型、账户、工具版本与授权，记录顺序、时间、宿主版本。比较单元是“每个 arm 内的原生会话是否始终相同”；交叉尝试时换等价题目，避免把前一遍答案当上下文优势。不使用既有用户工程、私聊或付费测试环境。
2. 先直接在原生对话中给一个随机的非机密 marker，**不写入**项目目标、文件、Thread 引用、WorkRequest、工具动作、判断、交接上下文或数据库。最后在**原会话**询问 marker。独立观察者核对原生 UI / 宿主事件中的实际 thread ID、阶段和回答，在私有记录中仅登记匹配与否；测试报告不保存原聊天或 marker。不能用配置值或模型自述证明同会话。
3. 直接组使用现有工具做一处编辑、保存、导出、重新读取和按标准判断。Nano 组使用同样的内容与工作标准，通过 `project_start → activity_create → activity_add_thread → task_create(routing=Self/Self, activity=<id>) → task_request(work) → agent_accept/call/save/export/deliver → task_submit → task_request(validation) → agent_accept/inspect/deliver → task_review`。验收拒绝写入；从 `project_get` 核对两次 actor、证据提供者、所选 Activity 中保留的讨论 Thread、实际角色与成员数、交付版本，确认没有多生任务。工作端的 caller 应取宿主实际会话非机密引用，不是新建账号或伪造会话。
4. 区别**既有线程后续 turn**、**新线程／进程**与**新推理请求**。从宿主事件计数，不用 MCP 调用次数冒充推理次数。记录每组的原生 thread 前/后及工具轨迹、是否出现新模型客户端、可见的输入/缓存读取/缓存写入 token 与模型计价事实、时间窗和账单归属。没有提供者的遥测／账单证据就写“未验／不可见”，不是零。格式建议： `host | arm | native thread evidence ref | marker matched/not forwarded | turn count | new client/session? | payer evidence ref | cache evidence ref | result`。仅在私有验收档里记录敏感标识。
5. 先确认候选确实挂载到两个宿主，再记录真实结果。宿主不暴露会话引用、模型计量或缓存时，不能靠 fixture、换会话粘贴上下文、推测免费额度或启动额外计费客户端补足。SDK 与签名夹具仅验证协议及持久化。**目前四组均待原生验收，不能宣称缓存复用、计费相同或已独立通过。**
