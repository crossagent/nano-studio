> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# 通过 Studio MCP 配置服务与凭证

Studio 对外只有一套服务配置 API。客户端连接 Studio 的 Streamable HTTP 入口，默认本机地址为 `http://127.0.0.1:14659/mcp`。通过 `tools/list` 读取当前 Schema，再用 `tools/call` 调用工具。项目工程、Service、Endpoint 和 Credential 分别使用各自的 ID。

## 谁处理哪些信息

```mermaid
sequenceDiagram
    participant A as 外部 Agent
    participant M as Studio MCP
    participant UI as 工作台表单
    participant H as 用户
    participant V as 本机凭证库
    A->>M: studio_service_manage 登记定义和引用
    A->>M: studio_workbench_open 指定两个 ID
    M-->>UI: 宿主展示凭证表单
    H->>UI: 核对目标并输入 API Key
    UI->>M: studio_credential_begin 申请一次性票据
    M-->>UI: 票据、公钥和目标地址
    UI->>M: studio_credential_save 发送票据与密文
    M->>V: 核对关联后保存 DPAPI 密文或环境变量授权
    M-->>UI: 已保存
    A->>M: studio_service_list 查询配置
    M-->>A: 定义、引用和授权状态
```

Agent 可以提出配置、打开表单、查询配置状态。用户在工作台内输入真实密钥。不要让用户把密钥发到聊天，不要把它写进命令、工具参数、服务输入 Schema、工程文件或源代码。工作台通过宿主的 MCP 通道提交密文，不启动独立网页或凭证服务器。

## 注册与绑定

先查 `studio_service_list`，避免覆盖已有条目。以下为 `studio_service_manage` 的参数示例，每行一次调用。示例域名只用于说明字段。

```jsonl
{"action":"credential","key":"image-key","data":{"name":"绘图服务密钥","kind":"dpapi"}}
{"action":"endpoint","key":"images","data":{"name":"图像生成","kind":"api","address":"https://api.example.org/v1","credential":"image-key"}}
{"action":"service","key":"draw","data":{"name":"绘图","endpoint":"images","capability":"generate_image","operation":"POST /images","schema":{"type":"object","properties":{"prompt":{"type":"string"}},"required":["prompt"],"additionalProperties":false}}}
```

| action | data 约束 |
|---|---|
| `credential` | `name`、`kind`。Windows 加密选 `dpapi`。选 `env` 时另传 `ref`，只填服务器环境变量名 |
| `endpoint` | `name`、`kind`。网络类型 `api`、`mcp_http` 要求 HTTP(S) 地址，可引用 `credential`。程序类型 `cli`、`mcp_stdio` 的 `address` 是程序路径。`agent` 只填名称和类型 |
| `service` | 基本字段为 `name`、`endpoint`、`capability`。外部 Agent 只接收这三项。通用服务另传 `operation` 和对象型 `schema`，可指定 `model` 和覆盖凭证 ID。[云视频](cloud-video.md)使用 `operation`、`model`、`runtime`，由执行器给出 Schema |
| `enable`、`disable` | 只传 `action` 和服务 `key`，省略 `data` |
| `remove_service`、`remove_endpoint`、`remove_credential` | 只传 `action` 和 `key`，先解除引用 |

相同 ID 的写入是完整替换。ID 由小写字母开头，只用小写字母、数字、短横线和下划线，最多 80 个字符。传入未知字段、混用不同操作的数据、把 JSON 对象当作字符串或提交明文密钥字段都会被拒绝。修改凭证种类或环境变量名会撤销原授权。

配置完成后查询 `studio_service_list(project)`。用 `studio_service_bind` 传 `project`、`slot`、`service_key` 选择 `choices` 中的默认服务。`runChoices` 另需同时传入 `task_id`、`request_id`、`plan_sha256`、`max_cost_cents`。注册配置不会自动绑定或执行。仅已实现适配器的操作支持直接派发。

## 服务契约与接入点选择

工程选择 Service，调用方继续使用工具槽和任务 ID。直接接入的执行器通过 `execution` 声明 `stateful`、`asynchronous`、`interactive` 和 `requiresWorkspace`。这些特性由执行器给出，不能由调用方随意修改。`requiresWorkspace` 表示执行器需要准备工作环境。只需核对任务权限或媒体输入的服务仍可要求 `task_id`，无需检出本机工程。候选接入点在 `provisions` 中按优先顺序列出。`bound` 表示适配器接入状态，`busy` 表示采样时名额已满。两者都不保证远端在线或任务源已就绪。执行时还会核对资源并占用名额。

| 配置字段 | 范围与含义 |
|---|---|
| `endpoint` | 服务必填的主接入点 |
| `alternateEndpoints` | 可选的有序备选列表，1–8 个 ID，含主入口在内不得重复。仅限相同协议的同步 HTTPS 服务或本机 Creator 服务 |
| `resource` | 接入点引用已登记的实际执行资源。不同连接可指向同一资源，认证和路由仍各自独立。 |
| `maxConcurrent` | 旧式 API 配置简写。登记后容量归 Resource；查询中的此值为投影，不能与显式 resource 同时设定。 |
| `maxSessions` | 旧式本机 CLI 容量配置简写；真实占用按 Resource 计，Studio 原生适配器仍有各自的本机限制。 |

同步 HTTPS 服务若声明多个接入点，各地址必须各自关联凭证，禁止统一覆盖凭证。只向已明确登记并获授权的地址提交。不同供应商、计费方式或权限不能仅因接口相似就当作可互换入口。Creator 只接受符合当前原生预览绑定的可执行文件。备选入口不负责搬运工程或会话。

服务按声明顺序选择已接入且匹配的入口。同步 HTTPS 在请求发出前可以跳过已满的入口。Creator 还需满足当前机器的共享会话上限，没有名额时直接报告占用。派发后遇到超时、断线或错误不会再向其他入口重发。H3 和云视频沿用各自固定的执行契约。云视频的模型、操作、队列、上传入口与凭证引用必须和原计划一致。

例如在已配置两个独立授权的接入点后，可以用 `studio_service_manage` 登记同一能力的多个执行入口。

```json
{"action":"service","key":"draw","data":{"name":"绘图","endpoint":"images","alternateEndpoints":["images-b"],"capability":"generate_image","operation":"POST /images","schema":{"type":"object","properties":{"prompt":{"type":"string"}},"required":["prompt"],"additionalProperties":false}}}
```

## 同一 UE 工程并行精修两名角色

1. 确认项目已登记一个 `.uproject` 和其中两个不同的 MetaHumanCharacter 包。用各自的 `fileId` 作为 `file_id` 创建两个有对应操作权限的任务。
2. 查看项目的 `engine_action` 绑定。管理员可通过 `studio_service_manage` 在对应 CLI 接入点的完整定义中设置 `maxSessions=2`。默认是 1，资源不足时保留默认值。
3. 分别对两个任务调用 `studio_service_dispatch`，选择 `key=engine_action` 和 `action=begin`。每个任务使用自己的 `session` 与 `revision`，可同时修改、读帧并保存。无须外部选择进程。
4. 两次 `save` 各自登记候选，`discard` 只放弃对应会话。当前模式使用两个独立编辑器进程和任务副本，两个原始角色包都保持原样。

## 从 Editable Source 继续编辑

首次关联已登记文件时，`studio_task_link_native_source` 固定文件版本。可选的 `native_project` 只接收工程 `Source/` 内的 `.uproject`，由工程的源文件登记表保存。重复关联不会替换任务版本。

从 `studio_task_get(project, task_id)` 的 `editableSources[]` 中选择可编辑源。登记源的 `fileId` 标识文件，`gitCommit` 标识任务创建或首次绑定时的版本，`nativeDocument` 提示所属原生工程或可打开的文档。`sourceTypes` 对应到 `editableResources[]` 的工具槽和操作权限。支持选源的调用传入该项的 `ref`。Blender 支持任务的 `Source/…`、`native:Source/…` 和已索引的 `candidate:名称`，省略 `source` 时打开绑定的 `.blend`，没有绑定场景时从空场景开始。以下是 `studio_service_dispatch` 的参数。

```json
{"project":"demo","key":"blender","inputs":{"task_id":"T-0123456789abcdef","source":"Source/model.blend","code":"import bpy\\nprint(bpy.data.filepath)"}}
```

Studio 将普通保存目标切换到任务内独立的 `working.blend`。只有显式保存的修改才在进程退出后保留。脚本只应来自可信操作者，工作目录和引用校验不能代替操作系统隔离。UE Creator 则由任务绑定角色，使用 `begin` 或 `begin + from_candidate` 继续，再按 `session` 和 `revision` 调用。

## Resource 注册和旧目录迁移

先通过 `studio_service_manage` 注册 `action="resource"`，例如 `key="studio-workstation"`、`data={"name":"工作站","mode":"shared","capacity":2}`；独占使用 `dedicated` 和容量 1。在实际 endpoint 的定义中设置 `resource="studio-workstation"`；不要再为该 endpoint 设置容量。通过 `studio_service_list` 核对每个 provision 的 `endpoint`、`resource`、`resourceMode`、`resourceCapacity` 与 `busy`。查询不是预约。

原有 SQLite 服务目录需要一次显式迁移；正常服务读取不猜测、不自动改旧数据。停止关联的 Studio 进程，按既有规程备份数据库，用副本先演练。候选仓库根目录运行以下命令（`<python>` 为安装了本项目依赖的 Python）：

```powershell
$env:PYTHONPATH = 'mcp'
& <python> -B -m infrastructure.services.store --database <catalog-copy.db>
& <python> -B -m infrastructure.services.store --database <catalog-copy.db> --apply
& <python> -B -m infrastructure.services.store --database <catalog-copy.db>
```

第一步只读。最后一步应报告无需再次迁移。迁移只变更 registry；不重配地址、认证引用或 Task，不导出凭证。不同地址背后确实是同一物理资源时，管理员须显式指向同一 Resource；系统不能从 URL 猜测硬件拓扑。正式库仅在部署和回滚方案获确认后切换。

## Blender 常驻编辑

一次拟合使用一个任务。每次调用 `studio_service_dispatch` 都传相同的 `project`、`key="blender"` 和 `inputs.task_id`。省略 `action` 仍启动独立进程，不读取当前会话。默认保留单次脚本的文件输出；若只需临时计算，传 `ephemeral=true`，只返回文本，不创建 Git Worktree，结束即清理目录。所有动作同步返回。工作进程只监听回环，社区 MCP 启用安全模式。授权客户端仍须可信，脚本可通过 Blender 原生操作读写本机文件。

| inputs.action | 其余输入和行为 |
|---|---|
| begin | 可选 `source`。返回动态 `workspace_instance_id`、本次 `session` 租约与 `revision`；状态含 `task_id`、`resource_ids`、`sourceVersion`、`dirty`。临时目录在解绑后清理。 |
| status | 查询本任务的活动状态、版本、脏标记和上次保存的候选。断线先查询，避免重复提交。 |
| execute | 带 `session`、`revision` 和 `code`。每次使用新的脚本命名空间，显式 `import bpy`。场景留在内存中。可传 JSON 对象或数组 `data`（最多 1 MiB），作为 `STUDIO_INPUT` 使用。 |
| inspect | 带 `session`，可附 `revision`。返回当前场景、前 256 个对象和材质、相机及渲染设置。传网格对象名 `mesh` 时按顶点索引返回局部坐标，`offset` 默认 0，`limit` 默认 256，最多 1024。按 `nextOffset` 续读，分页时固定 revision。 |
| read | 若 execute 打印超过 16000 字符，用 `session`、`result_id` 和从 0 开始的字节 `offset` 读取完整输出。逐块解码 `dataBase64`，拼接后按 UTF-8 读取，`nextOffset` 为空表示结束。引用仅在原会话内有效。 |
| capture | 带 `session`、`revision`，可传整数 `yaw`（−180 至 180）。要求预览槽和编辑器使用同一 Blender。原生 Workbench 渲染当前场景的临时副本，返回工作帧 `image` 和 `capturePath="working"`。不保存场景、不登记验收。 |
| save | 带 `session`、`revision` 和未使用的 `candidate` 名称。Save 产生可编辑源版本，工作现场继续；已登记源的 `sourceVersion` 可由另一个 Task 在创建时明确以 `file_id` 和 `source_commit` 打开。既不覆盖既有 Task 的 Base，也不发布交付。 |
| release / discard | 带 `session` 和 `revision`。release 拒绝脏现场；discard 丢弃未保存修改，已保存的候选保留。清场成功后热实例进入 Idle，原租约失效。 |
| destroy | 传同项目的 `task_id` 与精确 `workspace_instance_id`，仅能销毁当前资源上已解绑的空闲实例。已复用或其他项目的实例不会被终止。 |

例如在已有 Head 网格的会话中同步一个控制点，以下为一次调用的 inputs。用 begin 返回的真实标识与版本替换示例值。

```json
{"task_id":"T-0123456789abcdef","action":"execute","session":"0123456789abcdef0123456789abcdef","revision":0,"data":{"index":0,"co":[0.1,0,0]},"code":"import bpy\np = STUDIO_INPUT\nbpy.data.objects['Head'].data.vertices[p['index']].co = p['co']"}
```

每次写入都使用上一次响应的 revision。execute 即使只打印也按可写操作处理。脚本中途失败可能已经改动场景，版本会前进。安全模式在执行前拒绝时版本保持不变。冲突后用 status 和 inspect 核对，再决定下一步。保存后从 `studio_task_get.candidatesByType.blender_scene` 查找名称，用 `studio_editable_preview` 指定 `source_type="blender_scene"` 和 `source="candidate:名称"` 预览该版本。

每个 Studio 服务进程最多保留一个 Blender 会话。先释放再切换任务。新任务获得新的工作目录、会话和版本。只有同一工程、执行配置一致且清场校验通过，才复用进程和 MCP 连接。导入其他 Python 模块或触及进程级状态时保守重启，查看 `restartReason`。热进程不会传递候选。跨任务共享仍需显式选择已保存的登记源或已发布输入。

干净会话和空闲进程 10 分钟后回收。脏会话保留到显式处理，请在核验、解绑服务或重启 Studio 前先保存并释放，或明确放弃。进程退出或命令超时后查询 status，检查 `reason` 和 `unsaved`。重新 begin 时显式传入已保存的源或候选，内存修改无法从崩溃中恢复。

可运行 `.venv/Scripts/python.exe -B tests/benchmark_blender.py [mean.obj 路径]` 在 local 下创建独立测试工程，执行真实 Blender 会话和单次派发对照。脚本输出统计和 report.json 所在目录。默认模型为本机 UE 5.9 标准头。

## 本机工作副本的回收与恢复

任务只指定可编辑源。Adapter 直接取该文件的任务版本，外链文件和其他资源沿用原生工具的处理方式。没有逐任务的复制清单。

本机 UE Creator 及需保留输出的 Blender 单次执行可使用可回收 Git Worktree。Blender 常驻编辑的临时 Scratch 不是可恢复的 Git 副本；关闭后仅持久化的源与正式交付仍然存在。远端或一次性处理不要求本机工作副本。

1. 调用 `studio_service_worktrees(project, task_id)` 查看服务为本任务创建的副本。返回的 `worktree_id` 用于管理，`commit` 是可恢复的提交，`present` 和 `locked` 表示目录是否存在、Git 是否锁定。
2. 关闭会话或等待脚本结束。确认重要内容已保留，再调用 `studio_service_worktree(project, task_id, worktree_id, action="remove")`。只释放该副本的磁盘空间，不清理 Git 对象。接口拒绝其他任务的 ID、锁定的副本、手动切换的分支和没有对应 Git 内容的已登记候选。
3. 需要重新检出时，调用同一接口并传 `action="restore"`。只重建整个缺失的目录，不覆盖已有目录。读取已登记候选时，若对应副本已回收，服务也会按需恢复。单纯查询候选清单不触发检出。

**回收会丢弃没有写入提交的中间文件。** Creator 保存时固定角色包及附属文件，返回 `gitCommit`。Blender 保留初始场景或空基线，以及通过会话 save 固定的各个候选。其余脚本结果、未保存修改及外部资源不会自动入库。重要输出应先移交到副本外的任务目录。备份或迁移工程时，需同时保留工程 Git 对象和 `refs/studio/` 下的基线、修订和工作副本引用，只备份当前分支无法保证恢复。

## 用户直接填写 API Key

Agent 用 `studio_workbench_open` 打开表单，参数如下。不要同时传工程名。

```json
{"credential_form":{"credential":"image-key","endpoint":"images"}}
```

1. 工作台只展示指定的凭证和 HTTPS API 接入点。凭证须是该接入点的默认凭证，或由其下某个服务显式引用。也可以从工作台首页进入「凭证管理」选择地址。
2. 用户核对地址后输入 API Key 并确认。工作台在本地加密。仅 App 使用 `studio_credential_begin` 和 `studio_credential_save`，后者只接收 `ticket`、`wrapped`、`iv`、`ciphertext`。票据有效期 120 秒，单次使用。服务器保存前重新检查凭证、接入点与关联。
3. `dpapi` 使用运行 Studio MCP 的 Windows 账户加密保存。远程客户端连接时，密文保存在 **MCP 服务器** 的本机数据库。选 `env` 时，用户在同一表单输入服务器对应变量的当前值进行核对，服务器只记录变量引用与地址授权。仅知道环境变量名无法完成授权。
4. 返回 `saved` 表示已保存。通过 `studio_service_list` 可以查询 `configured` 和授权地址。两者都不代表供应商已确认密钥有效。工作台不展示已保存的明文，更换时重新填写。

宿主必须可信并支持安全上下文中的 Web Crypto。远程访问应使用受保护的连接。宿主不支持表单时停止录入，切换到支持 MCP App 的可信宿主。工具的 `app` 可见性用于控制界面，不能替代客户端认证。所有获准的客户端共享管理员身份，同一 Windows 账户下的任意本机代码不在隔离范围内。

[配置 Schema](../mcp/Schema/services.py) · [服务工具](../mcp/tools/services.py) · [凭证保存](../mcp/infrastructure/services/credentials.py) · [服务内部依赖](../architecture/generated/services.md)
