# 规划、工作和验收协议

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

[架构](studio-design.md) · [共享契约](../mcp/exchange.py) · [相同会话与独立会话](self-agent.md) · [发布与迁移](working-agent-release.md)

## 启动与信任边界

使用新建的独立 PostgreSQL 库或 schema。旧库先根据[切换说明](activity-cutover.md)作出离线决定。

每个进程仅一个角色、独立令牌与操作员配置。安装 requirements 后，`python -B mcp/server.py --config <absolute-private-config> --port <port>`。Windows 发行目录用 `control/Start-Studio.ps1`。Streamable HTTP 路径为 `http://127.0.0.1:<port>/mcp`，需要专属 32+ 位 bearer，禁止浏览器 Origin 与非预期 Host。一个令牌可使用该端点获准的全部仓库，隔离权限请独立部署。仅规划端允许通过经认证的 HTTPS 部署到云端；见[云端应用与权限](cloud-planning.md)。工作端从不使用此模式。

规划端（例如 19251；publicKey 为占位，请换为已验证公钥）：

```json
{"role":"planning","databaseBackend":"postgres","repositories":["art"],"providers":{"maker":{"publicKey":"<Ed25519 public key>","modes":["work"]},"check":{"publicKey":"<independent key>","modes":["validation"]}}}
```

连接字符串由专属环境变量 `STUDIO_POSTGRES_DSN` 提供，不能作为模型参数。`attestors` 除公钥与 modes 外必须指定准确的 harness、scope；它只授权该会话命名空间及 role 的外部 Agent 声明。证据签名与 Agent 身份默认不互信。

`providers` 是证据签名信任关系，不是注册表、重试路由或匹配器。维护旧签名身份和旧公钥以保证历史证明仍有效。制作与独立验收使用不同身份/私钥；若工作端也有 validation 能力，并不自动获得独立验收授权。操作员单独提供必要的 `STUDIO_MCP_TOKEN`、本机签名用 `STUDIO_SIGNING_KEY`（Ed25519 原始 32 字节的 Base64），或 Harness 桥接用 `STUDIO_HARNESS_TOKEN`；不通过模型入参传送。

工具型 Working Agent（例如 19252）：

```json
{"role":"working_agent","agent":"maker","environment":"home-editing","repositories":{"art":"D:/content/maker"},"root":"D:/private/slot","readOnly":false,"abilities":{"writing":2,"modeling":3},"blender":"C:/Program Files/Blender Foundation/Blender 5.2/blender.exe"}
```

独立会话型工作／验收 Agent（独立部署，可选；并非多加一个生产端口的必要条件）：

```json
{"role":"working_agent","agent":"worker-a","environment":"worker-session-host","repositories":{"art":"D:/content/worker"},"harness":{"port":19441,"publicKey":"<worker public key>","abilities":{"writing":2},"modes":["work","validation"]}}
```

工作端点的 agent 是授权身份／签名者；executor 区分真正的调用方或独立执行者，environment 描述非机密的逻辑工作环境，两者不应互相推断。Self 原会话默认沿用原文；独立交接由调用方直接向选定的接收会话原生发送冻结任务、交接绑定与自包含正文；可附选定 Activity 中的 Thread 来源引用。规划端只保存任务与上下文的摘要绑定、来源引用，不接收或保存正文。接收者不依赖源 Thread 可读性，不代查或转译聊天。没有独立模型执行证据时不能把工具端点说成另一个在推理的 Agent。本机目录只由操作员配置。接收方既有本机 Harness 桥接只使用任务契约、摘要绑定、直接收到的正文、可选 Thread 来源引用、获准仓库名与固定版本，不把映射的本机路径发给工作者；实际工作者须自行配置相同逻辑仓库、取回必要 Git/LFS 实体、保存原生会话／job 映射并独立签名。仅配置端点不意味着接通付费提供商。只读验收端用独立工具型配置，`readOnly:true`，由操作系统进一步限制仓库写入。

## 计划与实际文件

`project_start(project,goal,repositories)` 仅引用获准的仓库。`activity_create(project,activity,purpose)` 登记目的。可调用 `activity_add_thread` 添加原生讨论引用，格式为 `{harness,scope,session}`，不传正文。Thread 不参与选择仓库或创建任务。

用 `plan_start(project,activity,planId,plan)` 启动计划，也可以只提供 `pipeline` 作为模板。一个 Activity 可有多个 Plan。同一个项目内 planId 唯一。以下是可移植的计划示例。

```json
{
  "checkpoints": [{
    "id": "draft", "goal": "改写旁白", "human": false,
    "executionRequirement": {"ability":"writing","abilityLevel":1,"criteria":["按原稿事件顺序改写"],
      "inputs":[{"slot":"original","purpose":"原稿","formats":["txt"]}]},
    "validationRequirement": {"ability":"writing","abilityLevel":1,"criteria":["只有一段旁白"]},
    "outputs":[{"slot":"copy","purpose":"供审核的旁白","formats":["txt"]}]
  }]
}
```

制作标准写在 `executionRequirement.criteria`，验收标准写在 `validationRequirement.criteria`。每组为 1 到 128 条非空、有序、不重复的文本。Plan 写入接口拒绝 Checkpoint 顶层的 criteria。制作要求存在但 criteria 明确为 null 时，该检查点不能开工，也不能绕过制作直接验收已有文件。只有省略整个 executionRequirement 或把它设为 null 才是纯验收。

`task_request` 与 `task_prepare_handoff` 保持单个 `WorkRequest.criteria`。work 只投影制作标准，validation 只投影提交版本的验收标准。Self、外部 v3 交接和签名工具共用这个投影。按验收标准原顺序提交 Decision。调用方应只交付该角色的请求及其独立上下文。不要向制作端转发完整 Plan、验收说明、规划令牌或任务历史。直接发送的正文由调用方负责，Nano 看不到正文，无法替调用方剔除其中的验收信息。

执行与验收的 `inputs` 分别对应 Task 中的 `files.inputs` 和 `files.references`。所有交付物均参与验收。每个输入可声明 `upstream: {"checkpoint":"prior","slot":"approved-copy"}`，此时 `dependsOn` 须包含 prior，实际输入须与其已经批准的对应提交完全一致。格式约束是小写扩展名，不含点。绑定和文件版本只在 Task 中出现。

```json
{
  "project":"demo","planId":"script","checkpoint":"draft","version":1,
  "prerequisites":{},
  "files":{
    "source":{"repository":"art","file":"Source/script.txt"},
    "inputs":{"original":{"repository":"art","file":"Source/script.txt","version":"replace-with-real-version"}},
    "outputs":{"copy":{"repository":"art","file":"Exports/narration.txt"}}
  }
}
```

`task_create` 采用上面的参数。已有可编辑源必须提供其精确输入版本，新增源由工作端初始化。覆盖已有交付时用 `files.bases` 指定基线，重试可沿用上次提交的版本。源文件与正式交付分开。Task 自动继承 Plan 的 Activity，不接收原生 Thread、Profile 或 Workspace。外部角色通过可选的 `external` 指定允许的签名身份，例如 `{"validation":"trusted-review-signer"}`。未指定的角色只允许 Self。签名身份由私有信任配置校验。

## 独立验收已有产物

无制作要求的 Checkpoint 省略 `executionRequirement`。使用 `task_submit_artifacts` 在同一事务创建 Task 并绑定实际 `files.artifacts`、参考文件、独验授权与提交时的 Plan 版本，直接进入 pending。必须使用完整的 Git 提交、独立签名与实际验收回执。含制作要求的检查点仍需工作证明。参见[双关卡连接和核验命令](native-validation.md)。

## 执行与单向汇报

| 阶段 | 工具与事实 |
|---|---|
| 查阅 | `registry_list(role?)` 返回[手工配置的 Profile](profile-settings.md)。外部总调度者选择调用方式并自行判断资源。 |
| 取请求 | `task_request(project,task,mode)` 可取工作请求。在承接或交接前通过 `caller={harness,scope,session}` 绑定发起方，规划端仅保存该任务范围的摘要。 |
| 准备 | 接收者自行核实 `agent_describe`、仓库访问和实际工作区。无能力或排期冲突可直接拒绝。 |
| 初始化 | 工具端调用 `agent_accept(request,caller={agent,scope,session})`，其中 agent 是原生 harness。成功时本地持有 instance 与 revision，回传签名 admission。只读验收也要传完整 caller。 |
| 汇报 | `task_respond(project,task,mode,attempt,outcome="accepted",actor,admission)` 检查请求、调用身份与签名。拒绝或失败改用 `declined` 或 `failed` 加简短 reason，无需会话、租约或凭据。 |
| 制作 | 本机 `agent_call`、`agent_save`、`agent_export`、`agent_deliver` 使用最新 revision 返回固定源及签名导出。 `task_submit` 核对当前标准、顺序、共同源及证明，登记提交版本。 |
| 验收 | 从 `mode="validation"` 请求重新走准备与初始化，`agent_call` 的 inspect 只读固定交付与参考版本。`task_review` 核验签名、产物字节及逐项决定。通过后依 human 进入人工门槛或批准，未通过可退回。 |

`actor` 为 `{selection,context:{harness,scope,session}}`。Self 必须与发起方一致。调用者声明的会话 ID 本身不构成宿主身份认证。初始化回执签名覆盖完整请求摘要、任务范围调用身份摘要、工具签名身份和环境，不能用配置或空能力报告代替。提交和验收仍须匹配承接的签名者与会话，独立外部签名另验。凭据只证明相应事实，不承诺实时可用性。

## 原生交接

对外部角色，先用 `task_prepare_handoff(project,task,mode,activity,contextDigest,threads=[])`。activity 必须与任务所属活动一致，来源引用必须已登记。来源可为空。发方直接对非空自包含正文的原始 UTF-8 字节计算 SHA-256，规划端只收摘要，另行计算完整 WorkRequest 摘要。原生 send 或调用直接向接收方传递 request、handoff 与原文。接收端验证两项摘要，不读取来源会话。原文不进入 Nano 的数据库、Task 或签名。具体交互见[原生交接 v3](self-agent.md)。

## 修订、回读与异常处理

- `project_get` 返回独立 plans 和 tasks。 `plan_get(project,planId,version?)` 读取指定标准。 `plan_replace(project,planId,expected,plan)` 使用单计划的乐观锁。执行依据和提交依据可有不同版本号，只有当前检查点及依赖均一致时才能沿用旧请求。
- `plan_promote(project,planId,version,pipeline)` 显式选取已通过的版本。关闭项目使用 `project_close(project)`，待验收或待人工确认时会拒绝。 `studio_workbench_open(project?)` 只读。
- 人工确认使用本机 `python mcp/review_local.py <project> --task <id>`，人工修订门槛另需 `--plan-id <id> --replace-plan <file>`。模型端无审批工具。
- 断线先通过同一请求查询 `agent_status` 或 `agent_deliver`，明确取消使用 `agent_cancel`。工具端缓存有限，重启后以固定交付和 Task 历史为准。跨环境同步 Git delivery refs 及 LFS 实体。重试不可拿当前分支顶端替代指定版本。
