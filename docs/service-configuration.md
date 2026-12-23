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
