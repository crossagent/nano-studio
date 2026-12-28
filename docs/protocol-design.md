# 规划、工作和验收协议

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

[架构](studio-design.md) · [共享契约](../mcp/exchange.py) · [签名与执行](#签名与执行) · [发布与迁移](task-workflow-release.md)

## 启动与信任边界

使用新建的独立 PostgreSQL 库或 schema。旧库先根据[切换说明](activity-cutover.md)作出离线决定。

Planner 和本机 Task Workflow 各用独立配置与令牌。安装 requirements 后，`python -B mcp/server.py --config <absolute-private-config> --port <port>`。Windows 发行目录用 `control/Start-Studio.ps1`。Streamable HTTP 路径为 `http://127.0.0.1:<port>/mcp`，需要专属 32+ 位 bearer，禁止浏览器 Origin 与非预期 Host。一个令牌可使用该端点获准的全部仓库，隔离权限请独立部署。仅规划端允许通过经认证的 HTTPS 部署到云端；见[云端应用与权限](cloud-planning.md)。本机工作流从不使用此模式。

规划端配置示例，公钥需替换为实际 Base64 值。

```json
{"role":"planning","databaseBackend":"postgres","repositories":["art"],"publicKeys":["<Ed25519 public key>"]}
```

规划端用 publicKeys 验签。STUDIO_POSTGRES_DSN 由服务私下读取。签名端在本机通过 STUDIO_SIGNING_KEY 读取 32 字节 Ed25519 私钥的 Base64 形式。凭据不能作为模型输入、URL 参数或日志内容。静态 Profile 不授予签名权限。

本机只启动 [Task Workflow](local-tools.md)。独立验收可由另一个 Task Agent 按固定提交执行。示例配置见 [task_workflow.example.json](../ops/tools/task_workflow.example.json)。用于报告的仓库也要加入项目。

## 计划与实际文件

`project_start(project,goal,repositories,name)` 仅引用获准的仓库。name 为人类可读项目名称，使用用户语言；project 是稳定英文 ID。旧项目缺少 name 时以 ID 展示。对现有活跃项目，`project_add_repository(project,repository)` 按原顺序追加一个已获准的仓库 ID；重复调用不产生变更，不接受路径、文件或凭据，不改动既有 Plan 或 Task。端点必须获准访问项目的全部仓库；新增 ID 不在其范围内的端点将不再能看到该项目。`activity_create(project,activity,purpose,name)` 登记目的。可调用 `activity_add_thread` 添加原生讨论引用，格式为 `{harness,scope,session}`，不传正文。Thread 不参与选择仓库或创建任务。

用 `plan_start(project,activity,planId,plan,name)` 启动计划，也可以只提供 `pipeline` 作为模板。一个 Activity 可有多个 Plan。同一个项目内 planId 唯一。以下是可移植的计划示例。

```json
{
  "checkpoints": [{
    "id": "draft", "goal": "改写旁白", "human": false,
    "executionRequirement": {"criteria":["按原稿事件顺序改写"],
      "inputs":[{"slot":"original","purpose":"原稿","formats":["txt"]}]},
    "validationRequirement": {"criteria":["只有一段旁白"]},
    "outputs":[{"slot":"copy","purpose":"供审核的旁白","formats":["txt"]}]
  }]
}
```

制作标准写在 `executionRequirement.criteria`，验收标准写在 `validationRequirement.criteria`。每组为 1 到 128 条非空、有序、不重复的文本。Plan 写入接口拒绝 Checkpoint 顶层的 criteria，也拒绝在两种 requirement 内绑定 工具和能力等级。制作要求存在但 criteria 明确为 null 时，该检查点不能开工，也不能绕过制作直接验收已有文件。只有省略整个 executionRequirement 或把它设为 null 才是纯验收。

`validationRequirement.audioPolicy` 是可选的原生验收证据要求。省略或写 `required` 都采用严格信号门槛。仅当冻结标准完全不要求声音时，才可在普通 UE 窗口验收显式写 `visual_only`。两种策略均要求完整的原进程音轨。事件声音是否符合标准由 Task Agent 在验收阶段判断。

Planner 按提交的 `planVersion` 从原 Plan 重建验收 WorkRequest。`visual_only` 随 `audioPolicy` 进入请求摘要，Admission 和 Inspection 都签该摘要。工作请求拒绝此字段。改动验收请求会改变摘要，无法让 Planner 接受原任务的结果。

默认音频策略在序列化时省略。改变策略需要另发 Plan 修订，已有提交仍按原版核验。需要采用新策略时使用 task_update 重新对齐并重验。

Task Agent 通过 task_request 读取当前状态对应的一组标准。ability 和 abilityLevel 记录调用者的选择并参与请求签名，不会触发工具路由。制作依据绑定时的 Plan，验收依据提交时的 Plan。

执行与验收的 `inputs` 分别对应 Task 中的 `files.inputs` 和 `files.references`。所有交付物均参与验收。每个输入可声明 `upstream: {"checkpoint":"prior","slot":"approved-copy"}`，此时 `dependsOn` 须包含 prior，实际输入须与其已经批准的对应提交完全一致。格式约束是小写扩展名，不含点。绑定和文件版本只在 Task 中出现。

```json
{
  "project":"demo","planId":"script","checkpoint":"draft","version":1,
  "prerequisites":{},
  "files":{
    "source":{"repository":"art","file":"Source/script.txt","version":"replace-with-real-version"},
    "inputs":{"original":{"repository":"art","file":"Source/script.txt","version":"replace-with-real-version"}},
    "outputs":{"copy":{"repository":"art","file":"Exports/narration.txt"}}
  }
}
```

`task_create` 采用上面的参数。现有 Edit 在 `source` 上直接绑定精确版本；新建 Edit 只给目的地。制作输入和验收参考按 slot 绑定 FileRef，均须版本；现有输出要更新时在对应 `outputs` 目标上给基线版本，不再传独立 bases。若交付就是编辑文件，把该输出指向 source 的同仓库同路径；原生工具保存后由 deliver 签署该固定版本的真实字节，不另写一份。也可声明多个独立导出或与 Edit 混合交付。文件编码、编辑器能力和导出格式由本机工具决定，规划端不根据第一个输入或扩展名选择 Edit。

## 签名与执行

| 操作 | 单向汇报 |
|---|---|
| 读取标准 | task_request(project, task, ability, abilityLevel=1) 根据 state 返回目标、标准和文件。|
| 打开 | init_workspace(request) 签发 admission，get_workspace_info(request, instance) 返回工作区、绑定路径和实际状态。 |
| 制作 | Agent 直接使用原生文件工具或专业 Tool MCP 编辑与保存，调用 deliver(request, instance) 固定已产生的文件。 |
| 提交 | task_submit(project,task,proofs,admission,request) 验证原请求、文件顺序、共同源和签名，在标准相容时记录提交版本。 |
| 既有交付 | 纯验收通过 task_submit_artifacts(project,planId,checkpoint,version,files,prerequisites) 直接提交固定 FileRef。 |
| 验收 | 取 submission 版本的 验收请求，用 transition(instance, request) 切换，独立空间用 init_workspace(request)。保留验收 admission。只读检查后以 deliver(request, decisions=判定, artifacts=证据引用) 取得有序签名结论。 |
| 返工 | 否定回执交 task_review，立即回到 working。标准和绑定未变时取新请求并以 transition 复用工作树。|
| 收尾 | 核对提交仍有效，再按[本机说明](local-tools.md)执行 finish。冲突留在 validating，内容变化须重新提交验收。|
| 通过 | 只把 finish 返回的 receipt 连同原 admission 和验收请求交给 task_review。需要人工确认时保持 validating，直到操作员明确批准或拒绝。|
| 阻塞 | task_block 记录 working 或 validating 的 meta.block，解除时传 reason=null，不改变状态。|
| 终止 | 先保全用户资产，尝试清理持有的工作空间，再调用 task_fail 或 task_cancel。如须保留现场，一并传 cleanupException。|
| 销毁 | 本地 destroy_workspace 可单独释放实例，不写 Planner 或改变业务状态。|

每次 Init 与相应结果必须使用同一密钥，分别签署同一份请求摘要。Planner 重建标准、目标、文件和版本，核对有序判定与证据。制作验收的通过决定只授权尝试合入。工作流复核合入内容后签发最终回执。正常收尾须确认清理完成。清理失败且明确选择保留现场时，最终回执一并签署 cleanupException，终态 meta.cleanupException 留存原因、实际错误和已知位置。两种签名的消息域不同。验收既有固定文件无需制作树或合并。

Task 使用一个 state 字段。task_create 直接进入 working。纯验收的 task_submit_artifacts 在绑定时一并提交固定文件。task_update 可用于 working 和 validating，制作换绑会使原提交失效，纯验收换绑会提交新的固定版本。终态为 success、fail、cancelled。人工确认是 Checkpoint 的要求，保留操作结果。

## 上线范围

仅在隔离恢复库演练。先按[数据来源](activity-cutover.md)核对历史和[Checkpoint 标准](checkpoint-cutover.md)，再执行[Task 一次性迁移](task-workflow-release.md)。原始签名须使用原协议、公钥和原文离线校验。新版本不转换旧签名或接受旧请求。


活动、计划的 name 是面向用户的中文短标题，与英文 ID 分开。旧调用可省略 name，工作台以目的或中文说明回退；计划的显示名称不会改变计划版本、检查点标准或 Task 对齐。检查点和任务主标题使用目标文本，ID 仍用于定位和跨会话引用。
