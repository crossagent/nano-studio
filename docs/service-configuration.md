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

工程选择 Service，调用方继续使用工具槽和任务 ID。直接接入的执行器通过 `execution` 声明 `stateful`、`asynchronous`、`interactive` 和 `requiresTaskWorkspace`。这些特性由执行器给出，不能由调用方随意修改。候选接入点在 `provisions` 中按优先顺序列出。`bound` 表示适配器接入状态，`busy` 表示采样时名额已满。两者都不保证远端在线或任务源已就绪。执行时还会核对资源并占用名额。

| 配置字段 | 范围与含义 |
|---|---|
| `endpoint` | 服务必填的主接入点 |
| `alternateEndpoints` | 可选的有序备选列表，1–8 个 ID，含主入口在内不得重复。仅限相同协议的同步 HTTPS 服务或本机 Creator 服务 |
| `maxConcurrent` | API 接入点在本 Studio 进程内可同时处理的请求数，1–64，默认 1。异步任务占用的是当前 HTTP 调用时段 |
| `maxSessions` | CLI 接入点的 Creator 会话数，1 或 2，默认 1。独立编辑器共用 UE 原生预览名额 |

同步 HTTPS 服务若声明多个接入点，各地址必须各自关联凭证，禁止统一覆盖凭证。只向已明确登记并获授权的地址提交。不同供应商、计费方式或权限不能仅因接口相似就当作可互换入口。Creator 只接受符合当前原生预览绑定的可执行文件。备选入口不负责搬运工程或会话。

服务按声明顺序选择已接入且匹配的入口。同步 HTTPS 在请求发出前可以跳过已满的入口。Creator 还需满足当前机器的共享会话上限，没有名额时直接报告占用。派发后遇到超时、断线或错误不会再向其他入口重发。H3 和云视频沿用各自固定的执行契约。云视频的模型、操作、队列、上传入口与凭证引用必须和原计划一致。

例如在已配置两个独立授权的接入点后，可以用 `studio_service_manage` 登记同一能力的多个执行入口。

```json
{"action":"service","key":"draw","data":{"name":"绘图","endpoint":"images","alternateEndpoints":["images-b"],"capability":"generate_image","operation":"POST /images","schema":{"type":"object","properties":{"prompt":{"type":"string"}},"required":["prompt"],"additionalProperties":false}}}
```

## 同一 UE 工程并行精修两名角色

1. 确认项目已登记一个 `.uproject` 和其中两个不同的 MetaHumanCharacter 包。用各自的 `fileId` 作为 `asset_id` 创建两个有对应操作权限的任务。
2. 查看项目的 `engine_action` 绑定。管理员可通过 `studio_service_manage` 在对应 CLI 接入点的完整定义中设置 `maxSessions=2`。默认是 1，资源不足时保留默认值。
3. 分别对两个任务调用 `studio_service_dispatch`，选择 `key=engine_action` 和 `action=begin`。每个任务使用自己的 `session` 与 `revision`，可同时修改、读帧并保存。无须外部选择进程。
4. 两次 `save` 各自登记候选，`discard` 只放弃对应会话。当前模式使用两个独立编辑器进程和任务副本，两个原始角色包都保持原样。

## 从 Task Workspace 继续编辑

登记 UE 文件时，`studio_task_link_native_source` 的可选路径参数由 `workspace` 改名为 `native_project`，只接收工程 `Source/` 内的 `.uproject`。调用方须同步更新。Project Manifest 已保存的 `source_members[].workspace` 字段保持原义，不需要改写。

从 `studio_task_get(project, task_id)` 读取 `taskWorkspace.workspaces[]`。核对原生入口 `entry`，从 `targets[]` 选择当前任务的 `ref`，按 `sourceTypes` 对应到 `resources[]` 中的工具槽和操作权限。Blender 支持任务的 `Source/…`、`native:Source/…` 和已索引的 `candidate:名称`。例如以下是 `studio_service_dispatch` 的参数。

```json
{"project":"demo","key":"blender","inputs":{"task_id":"T-0123456789abcdef","source":"Source/model.blend","code":"import bpy\\nprint(bpy.data.filepath)"}}
```

Studio 将普通保存目标切换到任务内独立的 `working.blend`。只有显式保存的修改才在进程退出后保留。脚本只应来自可信操作者，工作目录和引用校验不能代替操作系统隔离。UE Creator 则由任务绑定角色，使用 `begin` 或 `begin + from_candidate` 继续，再按 `session` 和 `revision` 调用。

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
