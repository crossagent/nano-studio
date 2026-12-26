# Working Agent 双 MCP 协议

[架构](studio-design.md) · [共享契约](../mcp/exchange.py) · [相同会话与独立会话](self-agent.md) · [发布与迁移](working-agent-release.md)

## 启动与信任边界

每个进程仅一个角色、独立令牌与操作员配置。安装 requirements 后，`python -B mcp/server.py --config <absolute-private-config> --port <port>`。Windows 发行目录用 `control/Start-Studio.ps1`。Streamable HTTP 路径为 `http://127.0.0.1:<port>/mcp`，需要专属 32+ 位 bearer，禁止浏览器 Origin 与非预期 Host。一个令牌可使用该端点获准的全部仓库，隔离权限请独立部署。远程操作需单独认证通道；不提供自动跨机复制或认证隧道。

规划端（例如 19251；publicKey 为占位，请换为已验证公钥）：

```json
{"role":"planning","database":"D:/private/timeline.sqlite","repositories":["art"],"providers":{"maker":{"publicKey":"<Ed25519 public key>","modes":["work"]},"check":{"publicKey":"<independent key>","modes":["validation"]}}}
```

`providers` 是证据签名信任关系，不是注册表、重试路由或匹配器。维护旧签名身份和旧公钥以保证历史证明仍有效。制作与独立验收使用不同身份/私钥；若工作端也有 validation 能力，并不自动获得独立验收授权。操作员单独提供必要的 `STUDIO_MCP_TOKEN`、本机签名用 `STUDIO_SIGNING_KEY`（Ed25519 原始 32 字节的 Base64），或 Harness 桥接用 `STUDIO_HARNESS_TOKEN`；不通过模型入参传送。

工具型 Working Agent（例如 19252）：

```json
{"role":"working_agent","agent":"maker","environment":"home-editing","repositories":{"art":"D:/content/maker"},"root":"D:/private/slot","readOnly":false,"abilities":{"writing":2,"modeling":3},"blender":"C:/Program Files/Blender Foundation/Blender 5.2/blender.exe"}
```

独立会话型 Working Agent（独立部署，可选；并非多加一个生产端口的必要条件）：

```json
{"role":"working_agent","agent":"worker-a","environment":"worker-session-host","repositories":{"art":"D:/content/worker"},"harness":{"port":19441,"publicKey":"<worker public key>","abilities":{"writing":2}}}
```

工作端点的 agent 是授权身份／签名者；executor 区分真正的调用方或独立执行者，environment 描述非机密的逻辑工作环境，两者不应互相推断。Self 原会话默认沿用原文，独立交接只发送完整任务需求和可选的调用方摘要。没有独立模型执行证据时不能把工具端点说成另一个在推理的 Agent。本机目录只由操作员配置。Harness 桥接只交付获准仓库名与固定版本，不把映射的本机路径发给工作者；实际工作者须自行配置相同逻辑仓库、取回必要 Git/LFS 实体、保存原生会话／job 映射并独立签名。仅配置端点不意味着接通付费提供商。只读验收端用独立工具型配置，`readOnly:true`，由操作系统进一步限制仓库写入。

## 规划和执行契约

| 请求 | 返回/约束 |
|---|---|
| `pipeline_create`, `project_start`, `task_create` | Plan 的 Checkpoint 有 goal、criteria、executionRequirement 和 validationRequirement；需求只有 file、ability、abilityLevel。Task 显式绑定版本和已满足的前置条件 |
| `task_request(project,task,mode)` | WorkRequest，包括 task/planVersion/attempt/work 或 validation、获准文件/输出、能力等级和目标；没有执行者类型、品牌或账户 |
| `agent_describe(ability?)` | agent、仓库、能力与等级、支持的用途/格式/可用性。外部 Agent 或人负责匹配；未知不承诺可用 |
| `agent_accept(request,caller?,summary?)` | 本机制作需 `caller={agent,session}`；返回活动租约及 revision 或独立 job 的状态。不转移原对话、模型 key 或账单 |
| `agent_status / agent_cancel / agent_deliver` | 同一请求；操作本机租约还需 instance，取消或交付需最新 revision。独立 job 使用原 request，不接收本机租约。终态工作交付完整签名的 ExportProof；独立验收交付 Inspection |
| 本机可用的 `agent_call / agent_save / agent_export / agent_release` | inspect/add_cube/write_text；Save 固化源，Export 固化交付并签名；仅通过显式 discard 才能丢弃未保存工作。release 不代替正式交付 |
| `task_submit`, `task_review` | 比对原请求、完整输出顺序、共同不可变源、签名、授权和逐项判断。提交固定当时 Plan，之后修订不改变旧审核标准或历史审核 |
| `project_get`, `studio_workbench_open` | 查看计划或任务状态及已有历史；无人工门槛批准权限 |

无输入时第一个 output 是新源，其余才是导出目标；有输入时第一个 input 是可编辑的精确源，outputs 是导出目标。覆盖已有导出须将旧版本列入 request 并给出匹配的 base。交付引用使用 repository/file/version，不使用工作目录；传输须同步 Git delivery refs 和 LFS 实体。验收只读冻结提交。人工门槛用可信本机 `python mcp/review_local.py <db> <project> --task <id>`，不向模型挂可跳过门槛的工具。

## 异常与重试

断线先用同一 request 和状态/证据查询，不擅自派新任务或发起模型请求。活动租约受 revision 防止重复写。工具端短期保留最近 16 个已完成交付供同句柄重读，重启不保留缓存；不可把它当永久任务存储。若响应不在缓存，从 planning 的 Task 历史和仓库的固定版本核实，而非拿当前分支顶端冒充交付。新任务以已有持久版本为起点。独立 Harness 必须自己按 job 持久去重；起始响应未收到不证明未执行或未计费。审批、付费授权及平台能力不随这份协议转移。
