# Nano Studio 双 MCP 协议

[架构图](studio-design.md) · [共享消息](../mcp/exchange.py) · [Plan](../mcp/temporal/models.py) · [执行能力与限制](../mcp/spatial/README.md) · [历史迁移](../mcp/transition/README.md)

## 启动与信任边界

每个进程只运行一个角色。Python 3.12 安装仓库 requirements 后，在不同终端运行以下命令。这里的路径只由本机操作员使用，不能经 MCP 工具调用设置。

```powershell
python -B mcp/server.py --config D:/private/plan.json --port 19251
python -B mcp/server.py --config D:/private/modeling.json --port 19252
python -B mcp/server.py --config D:/private/inspection.json --port 19253
```

分别由私有进程管理器向各进程注入不同的 `STUDIO_MCP_TOKEN`（至少 32 个字符，推荐 32 个随机字节转十六进制）。Service 还需各自的 `STUDIO_SIGNING_KEY`（Ed25519 原始 32 字节私钥的标准 Base64）。使用 cryptography 的 Ed25519PrivateKey.generate 生成并由操作员的秘密存储保管。只把对应公钥的原始 32 字节 Base64 交给规划进程。不要把令牌、私钥、API Key 交给模型、写进配置或提交到 Git。

规划端示例，两个 publicKey 占位符必须替换。数据库父目录预先创建，限制为本机操作员可访问。

```json
{
  "role": "planning",
  "database": "D:/private/timeline.sqlite",
  "repositories": ["art"],
  "providers": {
    "maker": {"publicKey": "<maker public key>", "modes": ["work"]},
    "check": {"publicKey": "<check public key>", "modes": ["validation"]}
  }
}
```

执行与验收进程各有独立现场。目标路径指向已授权的本机 Git 仓库。开发测试中两台服务的仓库目录不同，逻辑 ID 相同。

```json
{
  "role": "service", "provider": "maker", "readOnly": false, "abilities": {"modeling": 3},
  "root": "D:/private/maker-work", "repositories": {"art": "D:/content/author"},
  "blender": "C:/Program Files/Blender Foundation/Blender 5.2/blender.exe"
}
```

```json
{
  "role": "service", "provider": "check", "readOnly": true, "abilities": {"modeling": 2},
  "root": "D:/private/check-work", "repositories": {"art": "D:/content/inspection"}
}
```

使用 Streamable HTTP，客户端在 `http://127.0.0.1:<port>/mcp` 发送 Bearer 头。仅接受本机回环和精确的 Host，拒绝来自浏览器的 Origin。由可信 Host 在服务端管理连接，不把密钥放入 iframe。令牌授权范围是该进程配置的项目集或整个仓库集，不能把一个进程的令牌发给不同信任域。授权服务调用者可直接请求该进程支持的操作。请求本身不是访问令牌。只读进程应配只读仓库权限，公钥只信任 validation。工作与验收可以要求同种能力，确需独立验收时分别授权不同密钥。

没有远程监听或自动复制进程。跨机部署前需由操作员建立认证加密通道、逐端隔离身份和访问控制，配置版本同步与密钥轮换。Git 复制须包括 `refs/heads/studio-deliveries`、所需 V8 引用及 LFS 实体。同步到另一工作副本时，可在受信任副本使用 `git fetch <来源> refs/heads/studio-deliveries:refs/heads/studio-deliveries`。新副本须另外取回相关 LFS 对象，缺失、截断或摘要不符时读取失败。原生 Blender 仅限操作员核准的独立场景，当前未提供不可信输入的 OS 沙箱。

## 服务注册和缺少能力

每个 Service 从本机操作员提供的新配置启动。只有该实例的 abilities、可用适配器、读写模式和仓库白名单决定可承接的请求。规划端单独登记身份公钥和用途。两端均不从旧目录推断工具、地址、密钥或能力等级。

`service_describe(ability="video_editing")` 可单独询问剪辑能力。当前提供方返回 `available=false`、`abilities=[]` 和 `reason="ability_not_provided"`，`service_open` 会拒绝请求。已提供但暂时占用的能力仍列出等级和支持的格式。只读服务的 work 和 export 为空，调度者须核对相应模式。后续可由独立剪辑提供者实现契约并登记，无需重建历史任务或沿用旧服务 ID。

## 静态需求

每个 Checkpoint 独立定义业务目标 goal 和逐项产物标准 criteria。executionRequirement 与 validationRequirement 都使用 ServiceRequirement。file 是有序文件列表，对象使用 repository、file 和可选 version。ability 描述服务能做什么，abilityLevel 表示提供方须达到的专业等级。协议接受 1 至 5，示例中制作方声明 3 级，验收方声明 2 级。级别不决定产物通过与否。下面的 Plan 由 pipeline_create 注册。

```json
{
  "checkpoints": [{
    "id": "cube",
    "goal": "制作单个立方体",
    "criteria": ["OBJ 仅有一个对象和八个顶点"],
    "executionRequirement": {"file": [], "ability": "modeling", "abilityLevel": 2},
    "validationRequirement": {
      "file": [{"repository":"art","file":"Exports/Cube.obj"}],
      "ability": "modeling", "abilityLevel": 1
    },
    "outputs": [
      {"repository":"art","file":"Source/Cube.blend"},
      {"repository":"art","file":"Exports/Cube.obj"}
    ],
    "human": true,
    "dependsOn": []
  }]
}
```

- 空制作输入表示新建。outputs 第一项指定 Save 的目标，后续项才是导出目标。已有源时 executionRequirement.file 第一项是可编辑源，outputs 全部为独立导出目标。未填版本的制作输入必须由 task_create.inputs 明确补齐。再次制作时，task_create.inputs 可以显式指定首次 Save 目标的已有版本，或为各导出目标提供已有版本作为基线。只有已声明的文件可作为输入，覆盖已有导出时必须在 service_export 给出与请求相同的 base。
- 验收需求中的未固定条目须与全部导出目标一一对应。允许附加明确固定版本的对照文件。提交后才将导出的精确版本填入请求。决策者可以按实际需要选择有权读取同一仓库的服务，不能以本机路径、工具名或编辑器句柄替换版本。
- Project 的仓库授权在 project_start 明确，Plan 可在该集合中修订。单个 Task 承接一个 Checkpoint。依赖要求明确指定同项目同 Plan 的已通过 Task，不能自动从别的项目推断资格。

## 请求与流转

1. 规划端调用 `pipeline_create(pipeline,plan)` → `project_start(pipeline,project,goal,repositories)` → `task_create(project,checkpoint,version,inputs,prerequisites)`。返回 Task ID。初始版本为 1。用 `project_get(project,version?)` 查看选择的计划和任务历史，用 `studio_workbench_open(project)` 打开只读工作台。
2. 调用 `task_request(project,task,mode="work")`。外部调度者查看 `service_describe()` 的能力、等级、文件类型和可用状态，选择服务商。工作请求使用统一 `service_open(request, execution)`；Self 显式携带 agent / session 引用，返回临时租约 instance、revision、workspace。Agent 交由已配置的独立 Harness 工作，状态与结果按同一 request 查询，详见 [Self / Agent](self-agent.md)。后续每步传最新 revision。无资源时明确拒绝。
3. 示例通过 `service_call(instance,revision,action={"kind":"add_cube","name":"Cube","size":2.0})` 编辑。用 `service_save` 生成可继续修改的 saved 引用。以 `service_export` 指定 output，生成独立交付 exported 与 proof。用 `service_release` 释放，retire 可显式回收。后续任务只能以版本引用续作。
4. `task_submit(project,task,proofs)` 验证签名、请求、同一源版本和完整导出顺序。提交固定当时的 Plan。提交前遇到计划变化，应基于新计划明确创建后续任务。提交后计划即使修改，原审核继续使用原标准。
5. 用 `task_request` 取得 validation 请求。只读 Service 执行 open、inspect、release，返回含测量值的签名 receipt。外部审核者把 receipt 与逐条 `{criterion,passed,reason}` 一起交给 `task_review`。验收侧核验授权公钥、提交标识、测量范围和交付摘要。签名证明服务观察了哪些文件，主观判断仍由外部完成。
6. 未通过会退回，下一请求绑定上一次保存的源和导出基线。人工门槛只能由操作员在本机交互终端运行 `python mcp/review_local.py <数据库> <项目ID> --task <任务ID>`。核对事实、填写理由并确认提交 ID。终端交互需要可信本机和独立数据库权限，不提供操作系统账号隔离。
7. `plan_replace(project,expected,plan)` 按版本更新，`plan_promote(project,version,pipeline)` 保存为新模板。受保护门槛的调整需操作员通过 `review_local.py <数据库> <项目ID> --replace-plan <计划JSON>` 确认。某些旧自动规则不能直接在当前服务执行，必须由操作者完成新的验收设计后才能解除阻断。关闭 Project 用 `project_close(project,expected)`，只结束业务活动。

## 异常恢复

调度者若在提交时断线，先读取 `project_get` 核对 Task 当前状态、提交 ID 和输出版本，避免重复执行。若 Save 或 Export 后丢失了响应，在受信任的副本上用 `git log refs/heads/studio-deliveries -- <仓库相对文件名>` 核实精确版本与内容。不要把当前分支顶端当成原交付。签名凭据丢失时，显式选择已保存版本作为新任务的源，已有导出作为基线，按受保护的流程重新导出并送验。没有保存的编辑无法通过重启恢复。

## 验证

[跨进程样例](../tests/test_split_mcp.py)包含完整可运行调用顺序、临时密钥、独立仓库复制和拒绝用例。设置 STUDIO_TEST_BLENDER 为本机可执行文件路径可增加原生验收。测试目录、令牌和端口均为临时值。迁移仅通过[离线命令](../mcp/transition/README.md)，不在运行中解释旧协议。
