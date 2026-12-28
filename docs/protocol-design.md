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

`project_start(project,goal,repositories)` 仅引用获准的仓库。对现有活跃项目，`project_add_repository(project,repository)` 按原顺序追加一个已获准的仓库 ID；重复调用不产生变更，不接受路径、文件或凭据，不改动既有 Plan 或 Task。端点必须获准访问项目的全部仓库；新增 ID 不在其范围内的端点将不再能看到该项目。`activity_create(project,activity,purpose)` 登记目的。可调用 `activity_add_thread` 添加原生讨论引用，格式为 `{harness,scope,session}`，不传正文。Thread 不参与选择仓库或创建任务。

用 `plan_start(project,activity,planId,plan)` 启动计划，也可以只提供 `pipeline` 作为模板。一个 Activity 可有多个 Plan。同一个项目内 planId 唯一。以下是可移植的计划示例。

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

制作标准写在 `executionRequirement.criteria`，验收标准写在 `validationRequirement.criteria`。每组为 1 到 128 条非空、有序、不重复的文本。Plan 写入接口拒绝 Checkpoint 顶层的 criteria，也拒绝在两种 requirement 内绑定 ability、abilityLevel 或 Provider。制作要求存在但 criteria 明确为 null 时，该检查点不能开工，也不能绕过制作直接验收已有文件。只有省略整个 executionRequirement 或把它设为 null 才是纯验收。

`validationRequirement.audioPolicy` 是可选的原生验收证据要求。省略或写 `required` 都采用严格信号门槛。仅当冻结标准完全不要求声音时，才可在普通 UE 窗口验收显式写 `visual_only`。两种策略均要求完整的原进程音轨。事件声音是否符合标准由 Validation Agent 独立判断。

Planner 按提交的 `planVersion` 从原 Plan 重建验收 WorkRequest。`visual_only` 随 `audioPolicy` 进入请求摘要，Admission 和 Inspection 都签该摘要。工作请求拒绝此字段。验收授权只绑定整份原请求。改动本机授权里的请求会改变摘要，无法让 Planner 接受原任务的结果。

仅引入 audioPolicy 时，严格默认值在序列化时省略，保留本次变更前的请求摘要。旧版读取器会拒绝新枚举字段，须在启用前统一升级契约和 Provider。改变策略需要另发 Plan 修订，变动的检查点及依赖它的标准不再兼容。已有待验提交仍按原版核验。需要新策略时另建对齐新版本的 Task，重新绑定、初始化和实录。不得改写历史记录、转换旧失败回执或复用旧签名。

[现有数据库须先完成 Checkpoint 标准的一次性切换](checkpoint-cutover.md)。`task_request` 只向选定角色投影一组 criteria。调用方选择具体工具的能力与等级（默认等级 1），这只是该次只读请求的选择。制作请求使用制作标准，验收请求使用提交版本的验收标准。外部总调度将完整请求和所需上下文直接交给选定的调用者。禁止向制作工具转发验收要求、完整 Plan、规划凭据或会话正文。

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

`task_create` 采用上面的参数。现有 Edit 在 `source` 上直接绑定精确版本；新建 Edit 只给目的地。制作输入和验收参考按 slot 绑定 FileRef，均须版本；现有输出要更新时在对应 `outputs` 目标上给基线版本，不再传独立 bases。若交付就是编辑文件，把该输出指向 source 的同仓库同路径；Save 后 Deliver 签署该固定版本的真实字节，不另写一份。也可声明多个独立导出或与 Edit 混合交付。文件编码、编辑器能力和导出格式由本机工具决定，规划端不根据第一个输入或扩展名选择 Edit。

## 签名与执行

| 操作 | 单向汇报 |
|---|---|
| 读取标准 | 外部调用者使用 `task_request(project,task,mode,ability,abilityLevel=1)` 获取 work 或 validation 请求。读取不写入身份或执行历史。 |
| 能力查询 | 本机 `agent_describe(ability?)` 返回配置的能力、用途和文件格式，未提供的能力返回空列表和 `ability_not_provided`。查询不读取工作槽占用。由调用方处理 `agent_init` 的互斥冲突或其他实际失败。 |
| Init | 本机 `agent_init(request)` 初始化固定输入，返回 admission。由调用方暂存，**不向 Nano 报告接单**。工作区句柄仅留本机。 |
| 制作 | 在工作端用 `agent_call(instance,action,revision)` 编辑，再 `agent_save(instance,revision)` 固定源版本。使用最新 revision 调用 `agent_deliver(request,instance,revision)` 一次交付所有声明的目标。 |
| 提交 | `task_submit(project,task,proofs,admission,request)` 验证 Init、完整文件顺序、共同源版本和签名。若当前检查点及其上游标准仍相容，在同一数据库事务内锁定当前 Plan 版本。 |
| 既有交付 | 纯验收检查点通过 `task_submit_artifacts(project,planId,checkpoint,version,files,prerequisites)` 直接提交真实 Git FileRef，不要求制作步骤。 |
| 验收 | 对 validation 请求重新 Init，保留本次 admission。Validation Tools 只读观测固定版本，按需调用 `agent_materialize(ref)` 取出产物，使用 `agent_deliver` 提供有序 decisions。本机专用验证器只接受其获准的请求。 |
| 收尾 | 签名通过后，Validation Agent 按[本机流程](local-tools.md#验收与收尾)用 `agent_merge(request,receipt,workAttempt)` 尝试合入制作提交。纯验收跳过合并。被打断时由持有空间的 Agent 保全资产、清理本次空间。 |
| 汇报验收 | 调度者确认批准差异已合入正式 main 且临时空间已清理，再汇报通过。否定回执可直接登记 rejected。 `task_review(project,task,receipt,admission,request)` 原子校验本次 Init 与整份签名结果。校验精确文件、提交版本、交付字节、各项决定与验收物。人审检查点仍由 `python mcp/review_local.py <project> --task <id>` 确认。 |

Init、DeliveryProof 与 Inspection 分别签署请求摘要和对应事实。验收结论与报告引用在 Inspection 的签名内。签名者是受信工具，执行者、模型、会话、配额和租约都在 Nano 外部。同一 Agent 可在同一会话和工作空间连续承担两个阶段，按阶段切换提示、工具与请求。验收 Init 和只读约束始终生效。保留、复用和释放目录见[本机流程](local-tools.md#同一会话继续验收或返工)。不同工具必须先同步 Git refs 和实际 LFS 对象。使用 `agent_status` 与本机句柄恢复丢失的响应，已完成结果按原请求读回。

提交结果时传回获得并实际签署的完整 request。规划端按当时的标准、目标、文件和版本重建请求，核对签名；不能借选择工具修改标准。旧签名不能用于不同请求。拒绝、Init 失败或本机取消都不写 Task；外部调度可将相同冻结请求交给其他获准工具。只有真实交付或验收才提供**产出该结果的工具**签署的 admission；不接受跨工具拼接。验收与人工拒绝保留真实结果，进入 rejected，不批准上游，也不覆盖原提交。需重做时可使用 `task_update(project,task,expectedState,version,files,prerequisites)` 显式按当前 Plan 更新同一未结束 Task，先前的签名与复核不再有效；明确放弃且完成资产保全和清理后，只有调度者调用 `task_fail(project,task,expectedState,reason)` 明确终结原 Task，不能把一次工具失败直接映射为该调用。进行中或未处置的任务阻止关闭项目。

## 从 3badae69 切换：先做离线检查

没有 SQL 表结构迁移；**有请求契约切换**。服务不改写旧 body、历史签名、公钥、Git/LFS 对象或终态。下列只读查询在停写后的隔离备份副本上运行（search_path 仅指向待验业务 schema）：

```sql
SELECT body::jsonb->>'state' AS state, count(*) FROM tasks
WHERE body::jsonb->>'state' NOT IN ('success','fail','historical')
AND body::jsonb->>'fileContract' IS DISTINCT FROM '2' GROUP BY 1;
```

空结果：经备份恢复演练、对比历史行数和原文哈希后可原样保留终态与只读历史，不转换签名。非空：新版拒绝启动。先在旧版完成真正可收尾的工作；无法收尾的保留原库只读归档。若继续生产，离线在独立空库按经批准的标准和明确 slot 重新绑定新 Task、固定 Git/LFS 版本与审批依赖，不继承旧授权、签名、通过状态或遗留的执行句柄。核验新旧任务对应关系、版本与文件哈希，保留原库及旧验证器供审计，切换失败则恢复原部署与原备份。禁止事后补签或就地删字段。

新 WorkRequest 的 source、inputs、outputs、references 是签名摘要的一部分；旧请求和旧证据只可用其原版契约、公钥和原始字节离线核验，不能当作新请求结果。生产模式 source 是可写 Edit；验收模式 source 若存在仅标记**禁止另写验收物的 Edit 版本**，不授予读取或编辑权；观测顺序是 outputs 后接 references。与规划端一起升级在用 Working/Validation MCP、调用方和本机授权。外置 UE R5 的旧 grant 不是新版凭证：新契约适配、真实 UE 原生固定版本验收与新签名独验通过后才可上线，不能用库内通用验证器替代。

## 上线范围

16afa3f 已迁移的只读历史任务与原档无需重写。保持对应业务 schema。停写后，先在备份副本检查是否另有旧会话授权任务。

```sql
SELECT count(*) AS requires_offline_review
FROM nano_next_roles01.tasks WHERE body::jsonb ? 'authorization';
```

精确的 49 条旧记录对应结果为 0。非零时保留旧部署与备份，单独处理未结任务和旧签名。候选启动会拒绝混用，禁止删除授权字段、补签、覆盖旧数据。旧客户端、规划配置和本机工具须按本契约配套，不能直接沿用旧会话字段。
