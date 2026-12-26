# Self / Agent：谁在工作

调用方从规划 MCP 取 `task_request(mode="work")`，查看一个或多个 Service 的 `service_describe(ability)`，自行选定提供者和工作方式。**Service 不找人、不拆任务、不分派子任务。** Task、Plan 历史及验收模型未变。Self / Agent 不是 `ServiceRequest.mode`：后者仍区分工作和独立验收。

| | Self | Agent |
|---|---|---|
| 谁推理、谁承担模型使用 | 原调用 Agent；仅借用工具，不启动模型 | 外部 Harness 在自己的运行环境和账户下工作 |
| 入场 | `service_open(request, execution={"kind":"Self","agent":"dot","session":"opaque-session-id"})` | `service_open(request, execution={"kind":"Agent","summary":"可选的必要摘要"})` |
| 入场后 | 当前调用方持临时租约，按 revision 调用 service_call、save、export、release | 调用方得到 job 标识，不得到对方的工具租约。以同一 request 调用 service_agent_status 或 service_agent_cancel |
| 交付 | 提供者的真实 Save/Export | Harness 自己读版本、写 Git、以自身身份签交付，Service 转交已有证明，不替它签字 |

Self 的两个 ID 只是调用方在已认证连接上声明的引用，不是鉴权、可解引用的聊天地址或计费凭据。不会复制对话或迁移模型账户。不能把借到 Codex 类工具环境解释为使用 Codex 的推理额度。一个端口仍只服务一个受信调用方。同一活跃租约上，相同请求和两个相同引用重试返回同一 instance/current revision；释放后再次打开得到新租约。动作由 revision 防止重复修改；不保证每条动作的应答都可重放。独立验收继续使用 `service_open(validationRequest)`，不能选择工作模式。

`workModes` 是工作公告：只在本地工具确实可用或配置了外部 Harness 时列出相应模式；不含第三种 Cloud。Self 的 available 是此刻的资源状态，Agent 的远端容量只能在入场时确认。未配置 Harness 不提供 Agent 状态/取消工具。只读服务不公告任何工作模式。保留 abilities/validation 供验收发现；Agent 专用服务允许本地 abilities 为空。

## 外部 Harness 最小协议 v1

Service 配置可选 `harness`，例如 `{"provider":"worker-a","port":19441,"publicKey":"<worker Ed25519 public key in base64>","abilities":{"writing":2}}`。Service 的 repositories 是该端口允许的仓库别名；Harness 需要自己配置对应仓库、交付同步及工作区。规划端须单独信任 worker-a 公钥用于 work，并信任另一个身份用于 validation。配置独立的 32+ 字符字母数字 `STUDIO_HARNESS_TOKEN` 与对端匹配。不要使用模型密钥、用户会话、签名私钥或 MCP 令牌作为桥接令牌。生产 bridge/worker 必须是受信提供者，并分别管理密钥、访问范围、输入校验、资源释放。端口只由操作员配置，请求不能改地址、路由或启动命令。

传输：`POST http://127.0.0.1:<port>/studio-harness/v1`，Bearer 桥接令牌，JSON，无代理和重定向。这是与本地适配器的协议；实际 Harness 可在本地或云端。此候选不自带 Muse 连接器。即使某个 CLI 的模型请求走 cloud provider，也不能据此判断其命令、Blender 或工作区运行在云端。外部 Harness 无须引入 Nano Studio Python 包。仅有以下消息：

- start：`{protocol:1, op:"start", job, requestDigest, request, summary}`；request 是原封不动的 ServiceRequest（仅固定版本引用，不内嵌文件），summary 是调用者选定的短文本或 null。不要把敏感数据写入目标或摘要。不会发送 Self 引用、完整会话、模型凭据或 Service 的私钥。
- status / cancel：`{protocol:1, op:"status"|"cancel", job, requestDigest}`。job = SHA-256([Harness provider ID, task, planVersion, attempt])；requestDigest = SHA-256(request)。哈希的输入编码是 UTF-8 的规范 JSON，键升序、无空格、非 ASCII 按 JSON ASCII escapes 编码，对应 Python json.dumps(sort_keys=True,separators=(",",":"),ensure_ascii=True)。没有跨提供者自动重试或改派。
- 对端必须持久地按 job 去重，同 job 更改 request 或 summary 必须返回 409。相同 start 永远返回已有状态/结果，不能重复计费或启动；忙且未接受也可返回 409。首次 admission 须在开始外部工作前持久化；如调用另一个提供方 SDK，适配器应保存 job 到其原始 session/job ID 的映射，后续只查询该会话。start 丢应答或收到 5xx 时，Service 返回同一个 job 以及本地观察状态 `acceptance_unknown`，不自动重发；调用者先查同一请求的 status，不能据此改派或重开付费任务。若第三方 job 无可靠去重/查询，适配器不能宣称满足本协议。收到取消不等于已经撤回计费、提交或文件。
- 成功的 HTTP 响应：`{job,requestDigest,status,proofs:[]}`，状态为 queued、running、succeeded、failed 或 cancelled。失败、取消和超时由 Harness 清理其资源；连接超时意味着**未知**，不能擅自宣告失败。终态须可重查。Git 输入、源和导出的 version 均为完整的 40 或 64 位小写十六进制提交 ID。succeeded 必须按声明顺序返回真实的 ExportProof，共用同一源版本，签名须匹配配置的 Harness。桥接答复上限 4 MiB。
- Service 校验 scope、版本关联、证明和身份；签名并非成功验收。调用 Agent 自行提交 task_submit；另一提供者从 Git/LFS 读取冻结版本、签 inspection，调用方再按 criteria 提交独立判断。原有人工门槛不变。已写出的 Git 历史不会因取消而擦除。

## 可复现检查（独立临时测试库）

在仓库根用已安装 requirements 的 Python 3.12：

```powershell
python -B -m architecture
python -B -m unittest discover -s tests -p test_split_mcp.py -v
python -B -m unittest discover -s tests -p test_agent_mcp.py -v
python -B -m unittest discover -s tests -p test_spatial_provider.py -v
```

若要保留证据，请将环境变量 `STUDIO_TEST_EVIDENCE` 指向新的目录；每项测试输出 `self/` 或 `agent/`，含签名证明、独立 inspection、公钥、任务状态、冻结导出字节及可复核的 Git bundle。不含私钥和租约令牌。Self 用 LFS 的测试库还需使用同目录导出字节核对 LFS 对象，bundle 本身只含 LFS pointer。可用 `python -B tests/verify_work_evidence.py <证据目录>` 离线核对两套签名、提交可达性、Git 导出/指针和独立复读结果。测试公钥只在这份测试证据内可信，不是生产身份。

第一个 MCP 测试用真实规划端 / 工具端 / 独立验收端，创建文本工作，保存、导出和复读 Git/LFS。第二个启动另一个确定性的**无模型测试 Harness 进程**：它有自己的私钥、SQLite、Git 副本和工作区，处理一条文本任务并通过独立验收；覆盖变更重试、忙、失败、运行中取消、挂掉/重启和终态读取。故意在接收后断开应答，仅一次 start 即经轮询取回原交付；另一个 CLI 确实以 0 退出但无发布证明，桥接和规划端均拒绝当成交付。测试均使用临时端口与目录。未验证真实 Dot 客户端挂载、平台账单、Muse Code、Muse Cloud 或生产权限配置；本地离线作业不能证明这些能力。
