# 谁在执行？Working Agent 与当前会话

**Working Agent 是承接工作的角色；Self 仅表示发起请求和继续推理的是同一个 Agent。** 规划端不区分「自己做／交给别人」，不选择账号、品牌、计费方案、机器或工具。一个程序的 CLI、MCP、Blender 或 UE 编辑器都不是另一位 Agent。

| 场景 | 谁决定下一步？ | 工作现场和返回值 |
|---|---|---|
| Dot 从当前对话自己编辑 | 仍是发起请求的 Dot 会话；Studio 不调用模型 | 工作端将同一请求及调用者引用关联到临时 workspace lease；Dot 调用语义工具并提交真实导出 |
| Dot 把同一需求交给另一个 Agent | 接收方在自己的 Harness / 会话里判断和执行；包括有权限的 Codex 会话 | 远端保存 job 与**自己原生会话**的对应关系，持有工作目录、工具、额度与签名身份；Dot 查询同一次尝试 |
| Dot 只借 Codex 环境的文件 / 工具 | 仍是 Dot；使用 Codex 的工具不等于唤起 Codex 推理 | 不能据此称「借用了 Codex 模型额度」，也没有转移对话 |

Studio 的 `caller={agent,session}` 是不透明的相关标识，不是认证、计费凭据、会话恢复令牌或完整上下文。重复接受**仍然活跃**的同一调用者/请求可取回同一 lease 和最新 revision。工具调用不启动第二个推理客户端；这不是平台计费数据，也不意味着当前对话后续推理免费。新对话不能靠填同一个字符串恢复模型上下文。不要传原生 token、API key、聊天记录或付款信息。

## 三个要分开的问题

1. **谁在做（executor）？** 若由当前 Dot 自己判断下一步，实际执行者是 Dot，不是提供工具的端点签名身份；若交给某个 Codex 会话承接，执行者才是该独立 Agent。没有提交自己身份的只读检查不虚构推理者。
2. **在哪做（environment）？** 工作环境是获准的逻辑现场：哪台机器上的工具／仓库／工作区由操作员配置。环境可独立命名，不把文件系统绝对路径放进需求；远端没有声明时就是未知。使用 Home 的 Codex 工具或 Blender 不会自动换推理者，同一个工具也不代表同一原生会话。
3. **带什么上下文（context）？** Self 默认沿用**原会话里用户的原文和已有上下文**，不是先让另一个模型总结再转发。工作工具只收任务所需的请求、动作和不透明引用，不记录私人对话。给其他 Agent 时，调用方可选择必要原文或重新组织交接摘要；固定的 WorkRequest（目标、每项标准、输入/输出、版本）完整传递，不由摘要替换。独立 Agent 不会因此读到原 Dot 聊天，也不继承其账单。平台截断、权限和持久原生会话恢复由各自 Host 决定。

## 调用示例（同一个规划需求）

1. 向规划端 `task_request(..., mode="work")` 取冻结的 WorkRequest；查询各 Working Agent 的 `agent_describe`。由调用方比较 ability、等级、仓库权限、用途和可用性。
2. 只向所选端点发 `agent_accept(request, caller={agent:"dot", session:"opaque-ref"})`；没有 `execution.kind` 或 Self/Agent 路由。工具型端点返回临时 instance / revision，调用者操作；独立会话端点返回 job 状态，不让调用者控制它的编辑器。
3. 工具型现场以 `agent_call → agent_save → agent_export → agent_deliver` 取得不可变源、导出及证明；任何写操作必须给最新 revision。独立执行者以 `agent_status / agent_deliver` 查询同一请求，不因响应断线而新建工作。`agent_cancel` 向相同所有者取消；未确认不等于已停费。
4. 调用方以 `task_submit` 登记证明；独立验证者按冻结输出检查，调用方再交 `task_review`。签名不是审核通过。验收通过也不是上下文或账单证明。

## 外部 Harness 的线协议 v1

每个端点只配置一个执行身份；若使用 Harness，配置桥接端口、公钥、能力和仓库授权。HTTPS 跨机路由、模型接入和原生会话 `resume` 均不是 Studio 的自动功能。此版本的操作员桥接仅连接固定 loopback `POST /studio-harness/v1`，使用单独的 32+ 位字母数字 bearer，不转发调用者会话引用或模型凭据。

* start: `{protocol:1, op:"start", job, requestDigest, request, summary}`；status/cancel 只发 op、protocol、job、requestDigest。summary 是调用方挑选的必要文本；request 只引用仓库版本，不含文件字节。
* job 取 [执行身份,task,planVersion,attempt] 的规范 JSON SHA-256，requestDigest 取整个请求的规范 JSON SHA-256（键排序、无空格、ASCII escape）。Harness 自行按 job 持久去重，先登记再开始推理；内容或摘要冲突返回 409。真正的 Codex 对接应由已授权的 Host 存储 job→原生会话 ID，并对同一 job 查询／取消同一会话；本仓库没有假装实现该客户端。
* 回复 `{job,requestDigest,status,proofs}`，状态 queued/running/succeeded/failed/cancelled。succeeded 带按顺序签名的全部 ExportProof；起始响应丢失为 acceptance_unknown，不自动重放。退出码 0 或自然语言自报成功都不是证明。
* 测试用确定性离线 Harness 有独立 Git、签名和 job 状态；该 fixture 不是原生 Codex、云账单或真实 Dot 工具挂载的实测。
