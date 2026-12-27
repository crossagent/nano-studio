# 规划、工作和验收协议

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

[架构](studio-design.md) · [共享契约](../mcp/exchange.py) · [签名与执行](#签名与执行) · [发布与迁移](working-agent-release.md)

## 启动与信任边界

使用新建的独立 PostgreSQL 库或 schema。旧库先根据[切换说明](activity-cutover.md)作出离线决定。

每个进程仅一个角色、独立令牌与操作员配置。安装 requirements 后，`python -B mcp/server.py --config <absolute-private-config> --port <port>`。Windows 发行目录用 `control/Start-Studio.ps1`。Streamable HTTP 路径为 `http://127.0.0.1:<port>/mcp`，需要专属 32+ 位 bearer，禁止浏览器 Origin 与非预期 Host。一个令牌可使用该端点获准的全部仓库，隔离权限请独立部署。仅规划端允许通过经认证的 HTTPS 部署到云端；见[云端应用与权限](cloud-planning.md)。工作端从不使用此模式。

规划端（例如 19251；publicKey 为占位，请换为已验证公钥）：

```json
{"role":"planning","databaseBackend":"postgres","repositories":["art"],"providers":{"maker":{"publicKey":"<Ed25519 public key>","modes":["work"]},"check":{"publicKey":"<independent key>","modes":["validation"]}}}
```

规划端只持有授权 MCP 的 Ed25519 公钥和模式。一个工具可以同时获准 work 和 validation，也可以分别授权。STUDIO_POSTGRES_DSN 由服务私下读取。签名端在本机通过 STUDIO_SIGNING_KEY 读取 32 字节 Ed25519 私钥的 Base64 形式。凭据不能作为模型输入、URL 参数或日志内容。静态 Profile 不授予签名权限。

工具型 Working Agent（例如 19252）：

```json
{"role":"working_agent","agent":"maker","environment":"home-editing","repositories":{"art":"D:/content/maker"},"root":"D:/private/slot","readOnly":false,"abilities":{"writing":2,"modeling":3},"blender":"C:/Program Files/Blender Foundation/Blender 5.2/blender.exe"}
```

工作区只在本机使用。只读端点设 `readOnly:true`，并由操作系统限制写入。只读单次授权与原生 UE 接线见[既有产物验收](native-validation.md)。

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

`task_request` 只向选定角色投影一组 criteria。制作请求使用制作标准，验收请求使用提交版本的验收标准。外部总调度将完整请求和所需上下文直接交给选定的调用者。禁止向制作工具转发验收要求、完整 Plan、规划凭据或会话正文。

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

`task_create` 采用上面的参数。已有可编辑源必须提供其精确输入版本，新增源由工作端初始化。覆盖已有交付时用 `files.bases` 指定基线，重试可沿用上次提交的版本。源文件与正式交付分开。Task 自动继承 Plan 的 Activity，不接收原生 Thread、Profile 或 Workspace。
## 签名与执行

| 操作 | 单向汇报 |
|---|---|
| 读取标准 | 外部调用者使用 `task_request(project,task,mode)` 获取 work 或 validation 请求。读取不写入身份或执行历史。 |
| 能力查询 | 本机 `agent_describe(ability?)` 返回配置的能力、用途和文件格式，未提供的能力返回空列表和 `ability_not_provided`。查询不读取工作槽占用。由调用方处理 `agent_init` 的互斥冲突或其他实际失败。 |
| Init | 本机 `agent_init(request)` 初始化固定输入，返回 admission。将其原样交给 `task_respond(project,task,mode,attempt=request.attempt,outcome="accepted",admission=...)`。工作区句柄仅留本机。 |
| 制作 | 在工作端用 `agent_call(instance,action,revision)` 编辑，再 `agent_save(instance,revision)` 固定源版本。使用最新 revision 调用 `agent_deliver(request,instance,revision)` 一次交付所有声明的目标。 |
| 提交 | `task_submit(project,task,proofs)` 验证 Init、完整文件顺序、共同源版本和签名。若当前检查点及其上游标准仍相容，在同一数据库事务内锁定当前 Plan 版本。 |
| 既有交付 | 纯验收检查点通过 `task_submit_artifacts(project,planId,checkpoint,version,files,prerequisites)` 直接提交真实 Git FileRef，不要求制作步骤。 |
| 验收 | 对 validation 请求重新 Init 并汇报。工具端用 `agent_call` 的 inspect 只读固定版本，在 `agent_deliver` 提供有序 decisions。本机专用验证器只接受其获准的请求。 |
| 汇报验收 | `task_review(project,task,receipt)` 仅接收整份签名结果。校验精确文件、提交版本、交付字节、各项决定与验收物。人审检查点仍由 `python mcp/review_local.py <project> --task <id>` 确认。 |

Init、DeliveryProof 与 Inspection 分别签署请求摘要和对应事实。验收结论与报告引用在 Inspection 的签名内。签名者是受信工具，执行者、模型、会话、配额和租约都在 Nano 外部。具体工作者可连续承担两个角色，验收的 Init 和只读约束不会因此省略。不同工具必须先同步 Git refs 和实际 LFS 对象。使用 `agent_status` 与本机句柄恢复丢失的响应，已完成结果按原请求读回。

拒绝接单或工具失败用 `task_respond` 的 declined 或 failed 加简短 reason，勿附日志或正文。取消本机工作用 `agent_cancel`，之后独立汇报失败。已保存的文件版本保留。终态为 success 或 fail，重做请另建任务并显式绑定基线。所有进行中任务须结束才能关闭项目。Plan 修订、上游一致性和人工门槛见[架构图](studio-design.md)。

## 上线范围

16afa3f 已迁移的只读历史任务与原档无需重写。保持对应业务 schema。停写后，先在备份副本检查是否另有旧会话授权任务。

```sql
SELECT count(*) AS requires_offline_review
FROM nano_next_roles01.tasks WHERE body::jsonb ? 'authorization';
```

精确的 49 条旧记录对应结果为 0。非零时保留旧部署与备份，单独处理未结任务和旧签名。候选启动会拒绝混用，禁止删除授权字段、补签、覆盖旧数据。旧客户端、规划配置和本机工具须按本契约配套，不能直接沿用旧会话字段。
