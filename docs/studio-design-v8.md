> **V8 历史资料**　本文只用于查阅原工程设计及迁移依据。[双 MCP 现行设计](studio-design.md)

# Nano Studio 设计概念与执行边界

生产对象、工作流、文件依赖和成品注册的职责划分见[协议设计总纲](protocol-design-v8.md)。

Nano Studio 把「要交付什么」和「由谁、在哪里执行」分开管理，用稳定的类型 ID 连接可独立维护的流程、编辑器、产物与视图。制作人员在项目里选择生产目标或交付，按照强类型产物契约与验收标准判断交付；维护人员在设置里管理可调用的服务，给可编辑类型声明的服务槽绑定执行方式。

## 0. 业务术语：数据类别、呈现模式、卡片与详情分开

| 概念 | 定义与边界 |
|---|---|
| **Reference · 参考** | 项目中可独立查阅、可被任务引作输入的参考资料；存在不代表已用于某个任务，更不代表验收或发布。 |
| **Project Manifest · 工程清单** | `project.json` 中的工程事实，包括流程实例、服务绑定、可编辑源登记、任务记录和失效记录。由 [application.project_manifest](../mcp/application/project_manifest.py) 校验与读写。 |
| **AssetType · 资产类型** | 声明可编辑资源、组件和允许的导出项。Pipeline 在类型和组件上配置检查点。 |
| **Editable Source · 可编辑源** | 任务继续制作的起点。登记文件使用 `fileId` 与 `gitCommit` 固定身份和版本。 |
| **Workspace · 工作区** | 工具执行所需环境的定义，不是 Task 的所有物。 |
| **Workspace Instance · 运行实例** | 当前的编辑现场：持 Task 的临时租约、实际资源占用、源版本和脏状态。Task 不反向持实例 ID。 |
| **Resource · 执行资源** | 真实可占用的执行单元；容量按 Resource 而非连接地址或 Task 计。 |
| **Task · 任务** | 一次实际制作或修改活动，拥有输入、可编辑源、候选交付、验收证据和状态。 |
| **Artifact · 产物** | 已正式发布的交付结果；读取已发布版本，不显示制作中的最新工作文件。 |
| **Gallery / List · 画廊 / 列表** | 同一数据集合的两种呈现模式，不是两套数据，也不是详情页。默认 Reference、Artifact 使用 Gallery，Task 使用 List。三个集合可以独立切换，保持同一组条目、顺序、过滤条件及详情入口；宿主支持时记忆偏好。 |
| **Card Preview · 卡片预览** | 进入详情前直接显示在卡片上、源自该实体的实际内容（如缩略图、短文摘录、受支持预览帧）。原则适用于三种实体；没有实际可读内容就不显示预览。标题、文件数、状态和格式图标是元信息，不算预览，更不叫 View。画廊只对视口内需要预览的卡片懒加载；列表不请求预览。 |
| **Reference View · 参考查看** | 从参考条目打开的独立只读详情，读取 Reference 自身内容与元信息；不读取任务源，不提供任务编辑、验收或产物发布。 |
| **Editor View · 任务编辑** | 展示 Task 的可编辑源、候选和核验信息。Agent 可通过 MCP 读取相同的任务数据。 |
| **Artifact View · 产物查看** | 打开已发布产物后的独立只读详情，读取发布时冻结的数据。可以查看或下载支持的文件，不跳到 Editor View，也不开放修改和审核操作。 |

工作台入口仍为同级「参考｜流程｜任务｜产物」，初次进入项目选中任务。各详情可复用图像、文稿或模型展示组件；复用展示技术不改变数据归属和权限。

### 命名映射与接口边界

- 集合：`renderReferenceCollection`、`renderTaskCollection`、`renderArtifactCollection`。使用 Collection 而不是把 Gallery 写成数据类型。
- 详情：`renderReferenceView`、`renderEditorView`、`renderArtifactView`。只给实际详情入口用 View 名称；创建任务的表单不是 Editor View。
- 卡片：`gallery-card` 是卡片样式，不承诺该卡片含 Card Preview；只在实际返回图像内容后展示。
- 展示绑定 `editorView` / `artifactView` 是现有项目查询中的**组件 ID**，不是详情路由。路径、键及类型 ID 不因术语调整而改名。
- `studio_reference_preview` 和 `studio_artifact_preview` 返回受权限限制的媒体数据，不打开 View，未来也可由 Card Preview 复用；沿用已有名称与参数。`studio_workbench_open` 仍打开工作台资源，不代表某一种详情。`studio_card_preview` 是只读 App 工具，按项目和实体 ID 取得派生的缩略内容；详情保留原接口。


## 从资产到发布

```mermaid
graph TD
  T[资产类型] --> C[物理组件]
  T --> E[exports 导出能力]
  E --> K[ArtifactType 文件契约]
  T --> R[原生资源适配器]
  R --> S[操作槽与预览槽]
  R --> B[serviceAccess 操作授权]
  S -->|限定可用槽位| B
  P[Pipeline] -->|assetTypes| T
  T --> A[类型与组件要求]
  C --> A
  A --> G[Checkpoint 检查点与质量前置关系]
  G -->|限定操作的目标范围| B
  G --> V[检查与待核验事实]
  P --> D[交付要求]
  E -->|选择导出项| D
  G -->|引用必验检查点| D
  V --> Q[目标核验任务]
  D --> W[交付任务]
  W --> F[核验和终审]
  F --> O[已发布产物]
  O -->|下游任务显式选择| I[锁定的输入版本]
  Q --> X[按类型和可选文件汇总检查点状态]
  W -->|核验结果| X
```

## 1. 按修改目的查找模块

### 四层架构设计原则

**按变化的原因划分职责，让各模块能独立修改和验证。** 同一条生产规则可以用于任务执行、工程进度查询和工作台展示。规则只在一处定义，各用例向它提供事实并使用判断结果。协议保持稳定时，更换存储、接入工具或调整界面，都应能沿用原有的规则和测试。

| 层 | 负责回答的问题 | 以发布交付物为例 |
|---|---|---|
| 表现层 · [tools](../mcp/tools/) 和 [ui](../mcp/ui/) | 客户端如何发起请求、理解结果？ | MCP 工具适配请求与返回值，工作台展示审核记录和已发布版本 |
| 应用层 · [application](../mcp/application/) | 一次操作需要哪些数据，按什么顺序调用各模块？ | 收到明确的发布请求后，[任务流转](../mcp/application/tasks/lifecycle.py)取得写锁、读取任务、核对文件并保存结果 |
| 生产领域层 · [domain](../mcp/domain/) | 根据给定事实，生产状态如何计算、哪些操作允许执行？ | [验收规则](../mcp/domain/acceptance/policy.py)和[任务状态规则](../mcp/domain/tasks/transitions.py)核对验收版本、终审权限和批准记录 |
| 基础设施层 · [infrastructure](../mcp/infrastructure/) | 如何完成存储、外部服务调用、原生渲染和测量？ | [存储模块](../mcp/infrastructure/storage/)提供文件锁、读写和 Git 快照校验 |

**生产规则独立于执行环境。** 生产领域层依据输入版本、检查结果、失效事件和审批记录计算状态，校验操作的前置条件。工程查询和任务执行可以复用同一规则，也能直接用内存数据测试。

**工程管理与任务调度是应用层的两组用例。** [工程管理](../mcp/application/projects.py)负责建项和查询。[任务调度](../mcp/application/tasks/)负责执行外部发起的创建任务、准备输入、核验和发布等操作，编排一次请求内的调用顺序。两者共享[工程清单访问](../mcp/application/project_manifest.py)和[任务记录访问](../mcp/application/task_store.py)。工程查询无需启动任务执行，任务流转也无需读取工程页面的汇总结果。

[协议总纲](protocol-design-v8.md#1-生产信息的归属)说明 Pipeline、Task、Editable Source 和 Artifact 的职责。四层代码通过 [Schema](../mcp/Schema/) 约定数据结构，各流程的生产规则由[业务配置](../pipelines/README.md)及工程内的 Pipeline 提供。

### MCP 状态维护与外部生产决策

**MCP 负责维护可信的生产状态。非程序化决策由外部调度者、Agent 和人类按各自权限作出。** 模块设计要区分三个问题。

| 问题 | 责任方 | 例子 |
| --- | --- | --- |
| 发生了什么，当前状态是什么？ | MCP 记录事实并计算状态 | 记录测量值和验收结论，标明哪个检查点通过、失败或需要复核 |
| 这次请求是否符合协议？ | MCP 按显式规则校验 | 校验输入版本、阻断项、终审权限和批准记录，拒绝不满足约束的请求并给出原因 |
| 接下来应该做什么？ | 外部调度者和人类决定，按授权发起操作 | 选择候选和交付版本，决定是否复验、返工、交付或发布，以及下一项任务 |

客观质量条件集中到声明的自动验收规则。基础设施负责测量，领域层按规则判定，表现层展示依据。对于构图、节奏、表演和创作意图等主观问题，MCP 提供观察材料，记录指定 Agent 或人类的判断。服务适配器可以拒绝无法执行的输入，并说明技术原因。仅凭素材特征推测出的风险应随结果返回，是否采用由外部判断。

**验收通过后可以停在当前状态。** 即使界面显示可发布，外部仍可以继续打磨、暂缓交付或选择其他版本。未收到对应指令时，MCP 不自动选片、批准、发布、派发返工或创建后续任务。增加生产策略时，先检查能否由外部调度者使用现有状态和操作完成。具体的[验收与决策边界](protocol-design-v8.md#验收事实与生产决策)由协议总纲说明。

### 一级模块的划分标准

一级模块指某一层内直接承担一项职责的包或文件。划分时先问三个问题。它负责什么决定？调用方需要提供什么、能得到什么？能否单独验证其行为？

- 一组规则有独立的变化原因和明确的输入输出时，**在所属层独立成模块**。例如 [checkpoints](../mcp/domain/checkpoints/) 负责前置关系、核验范围和状态计算。即使定义保存在 Pipeline、核验记录保存在 Task，检查点规则仍能独立演进。
- 只服务于某个用例、随该用例一起变化的步骤，**保留在所属模块内**。例如[收集候选文件](../mcp/application/tasks/validation.py)属于任务验收过程，拆成独立文件即可。
- 同一概念跨层时，**按职责拆分**。例如[工程服务绑定](../mcp/application/services.py)读取外部为本项目选定的提供者，[服务接入](../mcp/infrastructure/services/)负责注册、凭证和调用。新增提供者时，沿用已有槽位和调用契约就可以保留原有任务规则。

### Editable Source 与 Service Workspace

**Task 只声明编辑起点。Service 和 Adapter 决定在哪里、怎样执行。** 例如两个角色蓝图可以属于同一 UE 工程。每个任务引用自己的角色包和版本，Adapter 根据工程线索准备实际环境。两个任务可以选择同一个源，能否同时执行取决于工具和可用资源。

```mermaid
flowchart LR
    T["Task · 源基线、目标、验收"] -->|"fileId + gitCommit"| V["Source File 版本"]
    S["Service · 工具能力"] -->|"本次请求"| I["Workspace Instance · 当前 Task 租约、脏状态"]
    I -->|"打开所选版本 / Save 固化新版本"| V
    I -->|"持有执行名额"| R["Resource · 独占或共享容量"]
    E["Endpoint · 连接、认证、路由"] -->|"接入"| R
    I -->|"导出至 Output"| O["交付候选"]
    O -->|"提交核验"| A["独立交付版本 + Validation"]
    A -->|"按当时 Plan 和 Checkpoint"| H["Review"]
```

工程详情和 `studio_task_get` 通过[任务查询](../mcp/application/task_store.py)返回[可编辑源](../mcp/domain/editable_sources/bindings.py)。查询不创建工作区。任务说明描述修改意图，操作权限取决于[显式目标](../mcp/domain/tasks/operations.py)。

| 查询字段 | 用途 |
| --- | --- |
| `editableSources[]` | `ref` 选择授权的源，`path` 是相对路径，`nativeDocument` 提示所属原生工程或文档。登记源还带 `fileId` 和 `gitCommit`。 |
| `editableResources[]` | 当前目标允许使用的资源类型和预览能力。 |
| `editable`、`outputTypes[]` | 当前状态是否允许编辑，以及目标的产物类型。 |

例如 `.uasset` 对应 `.uproject`，而 `.blend` 可以直接打开。这些线索无法保证环境中具备全部依赖。缺少资源时由 Adapter 返回原因，调用方决定下一步。

#### 文件身份、版本与副本

创建任务时，[任务应用层](../mcp/application/tasks/lifecycle.py)按 `fileId` 解析登记路径，由 [Git 存储](../mcp/infrastructure/storage/source_versions.py)固定该文件的当前字节。登记源的 Task 只保存 `fileId` 与 `gitCommit`。登记路径、可选的原生工程入口归工程登记表。未绑定任务第一次关联已登记文件时才固定版本。字段和修订规则见 [Task 协议](pipeline.md#task-协议字段)。

共享源的变化不会自动推进任务。显式修订用独立的 Git 引用记录本任务的修改，创建基线不变。验收与交付使用 `studio-versions` 中各自的 `gitCommit` 和文件路径。

本机 [Creator](../mcp/infrastructure/services/adapters/creator.py) 按原生 UE 工程约束准备工作副本；[Blender](../mcp/infrastructure/services/adapters/blender.py) 的常驻编辑使用临时目录与可复用实例。可恢复的工作副本使用 Git，但连接、临时计算、未保存的编辑内存不需要版本化。远端服务也可以直接处理输入。

Creator 保存所选角色包及附属文件的提交。Blender Save 固化可编辑源而非发布交付；已登记的源可在另一个任务创建时显式传入同一 file_id 和已保存的 source_commit。未指定 V2 不代表继承了其他实例的脏状态，原 Task 的 gitCommit 始终是原来固定的 Base。

[角色精修](../pipelines/metahuman/asset-types/character.json)的独立核验通过即可结束。需要交付时，制作方将选定结果导出到交付任务的 `Output/`，再按[交付流程](#4-一次修改怎样成为交付)核验、终审和发布。保存副本不会覆盖共享源或触发交付。见[架构决策 0003](../architecture/decisions/0003-editable-source.md)。

### Task、Service、Run 与 Session

**Task 描述生产目标，Service 提供执行能力。** 一个任务可以多次调用同一服务，也可以使用多种服务。是否采用结果、送验或交付由外部决定。一次调用成功、一次编辑保存、一次检查点通过是三个分别记录的事实。

下图展示运行时调用。实线表示请求或内部调用，虚线表示返回。对照[一级模块图](../architecture/generated/modules.md)和[Service 二级模块图](../architecture/generated/services.md)可以查看实际导入。

```mermaid
flowchart TD
  Caller["Agent 或人"] -->|"指定任务、工具和输入"| App["应用层 · services"]
  App -->|"核对目标、登记源与授权"| Task["Task · 任务与操作权限"]
  Task -.->|"允许的资源和操作"| App
  subgraph Service["基础设施 · services"]
    Registry["registry · 能力契约与接入点"] --> Dispatch["dispatch · 选择与占用"]
    Dispatch -->|"按声明顺序筛选"| EP["Endpoint · 接入点"]
    EP --> Adapter["Adapter · 原生协议"]
    Adapter -->|"可选工具环境"| Workspace["Workspace Instance · 临时运行状态"]
    Workspace -->|"租约"| Resource["Resource · 真实占用"]
    Adapter -->|"同步调用"| Direct["直接返回结果"]
    Adapter -->|"异步作业"| Runs["可选 Run · 去重和恢复"]
    Adapter -->|"连续编辑"| Sessions["Session token · 本次操作租约"]
  end
  App -->|"工程绑定或单次授权"| Dispatch
  Dispatch -.->|"结果、状态、必要标识"| App
```

| Service 内部模块 | 管理的事实 | 调用方需要知道的内容 |
|---|---|---|
| [Run](../mcp/infrastructure/services/runs/) | 一次执行的参数、单次授权、去重、提交状态与结果回收。H3 使用任务工作目录，云队列用本机账本记录授权及远端编号 | 以 `request_id` 或 `run_id` 续查，读取进度、错误、文件及规格 |
| [Session](../mcp/infrastructure/services/sessions/) | 按工程和任务隔离连接、健康探测、复用与释放。Creator 由适配器负责 UE 操作与候选校验 | 携带 `session` 与 `revision` 继续编辑，读取当前帧、修改结果和保存的候选 |

Run 和 Session 是 Service 内部可独立使用的二级模块。一次同步调用可以两者都不用。Creator 的多次编辑共享一个会话，无需为每次读帧创建持久运行。任务不维护进程、端口、提供者请求编号或重连逻辑。生产服务的调用入口是 `dispatch`，配置和凭证分别经 `registry`、`credentials` 管理。`vault` 是包内模块，仅供凭证保存和服务执行使用。详见[架构决策 0002](../architecture/decisions/0002-service-runtime.md)。

**执行位置和时间连续性分开表达。** Editable Source 指明编辑起点，Endpoint 标识服务接入位置。同一接入点可承载多个运行实例。持续编辑靠 `session` 定位会话，修改和读帧用 `revision` 检查版本。异步任务靠 `run_id` 或 `request_id` 续查。一次同步调用可以依赖特定任务资源而无需保留会话。详见[架构决策 0003](../architecture/decisions/0003-editable-source.md)。

### 运行时依赖方向

[架构检查](../architecture/README.md)使用[依赖规则](../architecture/dependencies.toml)限制导入方向。下图只展示主干。完整的[顶层依赖图](../architecture/generated/layers.md)和[一级模块图](../architecture/generated/modules.md)从源码生成。[Structurizr 工作区](../architecture/workspace.dsl)展示系统边界和设计允许的依赖。新增一级模块或调整依赖后运行 `python -B -m architecture --write`，将图与代码一起评审。

[server.py](../mcp/server.py) 组装 MCP 工具、工作台展示绑定和媒体读取入口。工具参数与返回格式在 [tools/](../mcp/tools/) 适配，工作台在 [ui/](../mcp/ui/) 展示结果。两者各自维护，工作台通过 MCP 调用应用能力。

以下箭头表示仓库内的主要 Python 导入方向。浏览器从工作台发起的 MCP 请求属于运行时通信。

```mermaid
graph TD
  Server[server.py] --> UI[ui 工作台]
  Server --> Tools[tools MCP 接口]
  Server --> Infra[infrastructure 基础设施]
  Tools --> App[application 应用编排]
  App --> Domain[domain 生产领域]
  App --> Infra
  App --> Compat[compat 旧工程只读适配]
  Compat --> Infra
  Domain --> Schema[Schema 协议]
  Infra --> Schema
  Tools --> Schema
  App --> Schema
```

生产领域层和基础设施层互不导入，二者都可以引用 Schema。应用层向领域模块传入数据或读取函数，按判断结果调用基础设施。旧工程的[只读查询](../mcp/compat/legacy_assets.py)由应用层显式调用，兼容代码只依赖基础设施中的存储模块。

### 扩展生产能力

业务配置只引用已注册的能力 ID。可执行实现由仓库代码显式注册，项目文件不能指定要加载的 Python 模块或脚本。增加能力时先看变更属于哪一类。

| 要增加的能力 | 在哪里声明和实现 | 应保持稳定的行为 |
|---|---|---|
| 自动测量 | 在 [Schema/validators.py](../mcp/Schema/validators.py) 声明输入、文件参数、可读目录和完整指标，在[测量注册表](../mcp/infrastructure/validators/measurements.py)登记实现 | 流程编译仅加载声明。指标、运算符和阈值仍由领域规则核对 |
| 交付文件内容检查 | 在 [Schema/validators.py](../mcp/Schema/validators.py) 注册内容校验 ID，在[内容检查表](../mcp/infrastructure/validators/content.py)绑定函数，由[产物契约](../pipelines/README.md#检查与验收配置)选用 | 验收和发布校验冻结文件。远程上传的格式检查仍单独执行 |
| 服务适配器 | 在 [services/adapters/](../mcp/infrastructure/services/adapters/) 实现 `attach` 和 `invoke`，加入[适配器注册表](../mcp/infrastructure/services/adapters/__init__.py) | `attach` 返回匹配的服务元数据，未匹配返回 `None`。多重匹配报错。探测和执行使用同一适配器。应用层继续校验工程绑定与任务权限 |
| 预览引擎 | 在 [renderers/](../mcp/infrastructure/renderers/) 实现渲染函数，在[注册表](../mcp/infrastructure/renderers/registry.py)声明扩展名、可执行程序要求和并发限制 | 一个提供者配置异常时，工程服务列表在 `previewErrors` 报告原因，其他有效提供者仍可用。指定的原生预览失败时直接报告错误 |

### 耗时操作与并发边界

[服务入口](../mcp/server.py)把同步工具交给工作线程运行，让 MCP 事件循环继续处理其他请求。Blender 和 Unreal 各自限制同时运行的原生预览数量。新增耗时工具时，用[隔离测试](../tests/test_extensions.py)验证其执行期间仍能查询工具列表。

[工程锁](../mcp/infrastructure/storage/locks.py)按工程根路径区分。修改记录时还要持有该工程的跨进程文件锁。建项单独串行检查各根目录之间的重名冲突。服务目录、外部执行器等共享资源各自负责并发控制。

同步派发和编辑实例对同一 Resource 竞争实际名额。不同连接指向同一资源不叠加容量；连接及凭证仍由选定 Endpoint 决定。独占 Resource 只允许一份租约；共享 Resource 有明确容量。常驻编辑的租约覆盖原生进程寿命，不能只覆盖一次 RPC。Blender 解除当前 Task 租约后可保留已清场的热实例；它仍占用运行名额，真正关闭进程才归还。

[自动检查](../mcp/application/tasks/checks.py)读取任务和标准后释放工程锁，再运行测量。写入证据前重新取得锁，复核任务、标准、交付契约与输入版本。交付文件比较 Git 对象 ID，其他输入比较文件标识、大小和修改时间。期间发生变化时丢弃本次结果，调用方应重新检查。

### 业务模块隔离

在新增业务前，先判断需要的是新的视图配置、专业规则，还是新的原生渲染能力。以 Video 和 MetaHuman 为例，前者可以直接读取 MP4，后者需要验证 UE 工程引用、投影和原生帧记录。两者共用任务授权、检查点选择、文件版本读取和 MCP 参数校验。

| 变化 | 归属和约束 |
| --- | --- |
| 同名源、交付或预览类型 | [类型解析](../mcp/domain/contracts.py)保留 `qualifiedId`。工程内继续用短 ID，组件注册按 `video/text_preview`、`shared/image_preview` 等完整 ID 查找。缺少绑定时使用通用组件。 |
| 新增文稿、图片或媒体检查 | 在[业务模板](../pipelines/README.md)配置 View。预览参数范围由 `mcp/Schema/previews/<owner>/<id>.json` 决定。[参数契约](../mcp/Schema/preview_params.py)生成固定的工具 Schema 和具体 View 的参数 Schema。变更能力定义后重启服务并刷新工具列表。 |
| 新增专业检查 | 在[视图协议](../mcp/Schema/views.py)注册协议规则和留证布局，在[应用注册表](../mcp/application/previews/registry.py)接入对应执行模块。业务 JSON 只能选择已注册能力，不能指定 Python 模块或脚本。 |
| 新增候选机制 | 简单候选由源类型声明任务内索引。特殊原生工程、生成记录和原片访问分别由 [UE](../mcp/application/previews/ue.py) 与 [Video](../mcp/application/previews/video.py) 模块处理。 |
| 变更验收视图 | [验收策略](../mcp/domain/acceptance/policy.py)为本次选中的检查点冻结 `viewSnapshot`，包括标题、说明、检查项 ID 和执行配置。[选择逻辑](../mcp/domain/previews/selection.py)使用快照解析验收时的绑定，文件来自同一次验收的 Git 清单。 |
| 可选模块不可用 | 原生渲染、专业视图、服务适配器和测量实现按注册项加载。导入失败时报告对应能力，其他能力仍可用。原生预览不切换引擎，不从其他模型补图。 |

[任务操作权限](../mcp/domain/tasks/operations.py)根据目标检查点和[资产契约](../pipelines/README.md#任务操作权限)解析操作。[应用服务](../mcp/application/services.py)核对任务、绑定和[输入版本](../mcp/application/task_inputs.py)，根据服务声明准备原生资源、媒体或需要逐项核验的输入。H3 适配器提供图像检查函数，已有运行的进度查询和恢复沿用原记录。

[业务隔离集成测试](../tests/test_business_isolation.py)只在临时目录创建 `sample`。它复用两条真实业务的短 ID，验证候选、服务槽、组件、协议和 Git 历史互不影响，并在独立进程中模拟适配器导入失败。

### 如何验证独立演进

- **流程编译**。应用将 [配置读取函数](../mcp/infrastructure/storage/catalog.py) 传给 [编译器](../mcp/domain/pipelines/compiler.py)。用内存中的资产类型和配置表即可测试编译、检查点选择与建任务，见 [领域测试](../tests/test_domain.py)。
- **自动核验**。[测量程序](../mcp/infrastructure/validators/measurements.py)读取媒体或运行 Blender，[断言规则](../mcp/domain/acceptance/assertions.py)处理测量值和阈值，[任务检查](../mcp/application/tasks/checks.py)记录输入版本和证据。调整阈值时用固定测量值验证通过与失败的边界。新增测量项时同步检查[指标声明](../mcp/Schema/validators.py)和测量实现。
- **工程与任务**。查询进度直接复用[检查结果计算](../mcp/domain/tasks/check_results.py)。分别加载工程查询与任务流转入口，验证它们不会相互加载，也不会提前加载测量程序或[原生渲染器](../mcp/infrastructure/renderers/render.py)。
- **工作台展示**。使用固定的工具返回数据运行[组件测试](../tests/test_components.mjs)。调整展示方式时应能保留原有 MCP 返回结构和生产规则。

[架构测试](../tests/test_boundaries.py)检查允许的跨层依赖、入口独立加载以及文件和包之间的静态导入环，包含相对导入和函数内导入。按 `domain`、`infrastructure` 和 `application` 下的一级模块统计，各层根目录的独立文件各算一个模块。旧脚本入口 `core.pipeline` 单独检查，仓库内的运行时代码不得导入它。

### 模块索引

**改双图对比时，只打开 [双图组件](../mcp/ui/views/image_pair_compare/) 和 [组件测试](../tests/test_components.mjs)。** 本地执行 `node --test --test-name-pattern=image_pair_compare tests/test_components.mjs` 即可验证并排、叠图和透明度滑块。组件不需要项目目录、服务管理器或 MCP 连接。

| 需求 | 修改入口 | 该模块拥有的决定 |
|---|---|---|
| 增加目标或交付或调整依赖 | [pipelines/](../pipelines/) | 资产引用的类型 ID、上游、验收说明、可选项 |
| 改上游选择和剪辑顺序 | [tasks/dependencies.py](../mcp/domain/tasks/dependencies.py) | 从已发布任务中解析输入版本，校验锁版记录 |
| 修改单个源类型 | [业务目录下的 editable/](../pipelines/README.md) | 源文件扩展名和服务槽。字段规则见 [file_types.py](../mcp/Schema/file_types.py) |
| 修改单个交付要求 | [业务目录下的 artifacts/](../pipelines/README.md) | 文件数量和扩展名。字段规则见 [file_types.py](../mcp/Schema/file_types.py)，文件验收见 [validation.py](../mcp/domain/artifacts/validation.py) |
| 修改现有 Editor、Preview 或 View | [editors/](../mcp/ui/editors/)、[previews/](../mcp/ui/previews/) 或 [views/](../mcp/ui/views/) 下对应目录 | 组件私有的 render.js 和可选 style.css |
| 修改预览协议 | [预览能力](../mcp/Schema/previews/) | 预览参数 JSON Schema 与载荷类型。通用规则在 [preview.py](../mcp/Schema/preview.py) |
| 为类型换展示组件或调整展示选项 | [Editor 绑定](../mcp/ui/editors/bindings.json)、[Preview 绑定](../mcp/ui/previews/bindings.json)、[View 绑定](../mcp/ui/views/bindings.json) | 一个类型只选一个默认组件，多个类型可以复用同一个组件 |
| 修改验收规则或测量方式 | [acceptance/policy.py](../mcp/domain/acceptance/policy.py)、[validators/measurements.py](../mcp/infrastructure/validators/measurements.py) | 证据校验、审核授权、终审条件、审计记录和自动测量 |
| 修改任务状态及允许的操作 | [tasks/transitions.py](../mcp/domain/tasks/transitions.py) | 合法流转和可用操作。执行编排在 [lifecycle.py](../mcp/application/tasks/lifecycle.py) |
| 修改工程管理 | [storage/roots.py](../mcp/infrastructure/storage/roots.py)、[application/projects.py](../mcp/application/projects.py)、[projects/manifest.py](../mcp/domain/projects/manifest.py)、[application/references.py](../mcp/application/references.py) | 工程目录、创建与查询、工程清单、参考资料 |
| 修改源登记 | [源登记规则](../mcp/domain/editable_sources/registration.py)、[应用编排](../mcp/application/editable_sources.py) | 维护文件身份与所属类型 |
| 标记检查需要复核 | [检查状态](../mcp/domain/checkpoints/status.py)、[任务核验](../mcp/application/tasks/checks.py) | 按类型与可选文件记录失效，保留原始验收结论 |
| 修改检查点视图或卡片缩略图 | [previews/selection.py](../mcp/domain/previews/selection.py)、[application/previews/](../mcp/application/previews/)、[renderers/model_card.py](../mcp/infrastructure/renderers/model_card.py) | 选择视图和卡片内容。可编辑源与产物的预览用例分别在 editable.py 和 artifact.py |
| 修改存储实现 | [storage/files.py](../mcp/infrastructure/storage/files.py)、[storage/resources.py](../mcp/infrastructure/storage/resources.py)、[storage/versions.py](../mcp/infrastructure/storage/versions.py) | 路径、原子写入、哈希、Git 快照 |
| 修改任务可用的工具操作 | [资产类型授权](../pipelines/README.md#任务操作权限)、[tasks/operations.py](../mcp/domain/tasks/operations.py) | 显式目标、已登记资产和操作范围 |
| 修改服务运行或持续编辑 | [runs](../mcp/infrastructure/services/runs/)、[sessions](../mcp/infrastructure/services/sessions/)、[adapters](../mcp/infrastructure/services/adapters/) | 执行恢复、会话生命周期和提供者协议 |
| 修改项目绑定、接入点、凭证或 MCP 参数 | [application/services.py](../mcp/application/services.py)、[services/registry.py](../mcp/infrastructure/services/registry.py)、[services/credentials.py](../mcp/infrastructure/services/credentials.py)、[配置 Schema](../mcp/Schema/services.py)、[tools/](../mcp/tools/) | 解析项目配置、传输、工具签名与参数适配 |

### 模块间的约定

- 类型文件名去掉 `.json` 后就是类型 ID。资产类型用 `adapterId` 和 `artifactTypeId` 引用契约，模板不覆盖 UI。源和产物均使用小写扩展名。产物的空扩展名列表允许任意后缀。
- 工作流和任务执行只读取业务契约。项目读取接口通过 [bindings.py](../mcp/ui/bindings.py) 给返回副本增加展示信息，维持 `types.editableTypes`、`types.artifactTypes` 与 `types.previewTypes` 的结构。工作台在工程内按短 ID 查找数据，展示绑定按 `qualifiedId` 解析，不依赖注册表顺序。无效绑定降级为普通文件列表或通用编辑器/预览壳子。
- 工作台只展示审核记录。Agent 通过 MCP 工具管理任务，后端校验状态和终审权限。Editor 中的创作工具接手按钮仅作预留。
- 新模块直接引用职责所属模块。`core/pipeline.py` 仅为旧脚本保留常用导入。业务层不能引用工作台、工具、MCP SDK 或兼容入口。
- 改变接口语义时要单独考虑存量任务。例如更改节点 ID、类型 ID 或将六张图改为两张图，需要按当前规范迁移。当前实现不会改写旧任务。

## 2. 项目和生产目标

创建项目时将模板原文复制到 `project.json` 的 `pipeline` 字段，`pipeline.pipelineId` 标明来源 ID。读取项目只编译工程实例。全局模板更新不覆盖已有实例。模板在类型及其组件下分别列出目标与检查条件，交付要求单独声明。组件反映工艺及保存形式。制作人员或 Agent 在当前检查点允许的范围内选择具体操作。

| 模块 | 职责 |
|---|---|
| [各业务的 asset-types](../pipelines/README.md) | 物理组件、原生资源适配器和导出能力 |
| [Schema/](../mcp/Schema/) | 当前协议的字段、嵌套结构和校验约束 |
| [pipelines/definition.py](../mcp/domain/pipelines/definition.py)、[compiler.py](../mcp/domain/pipelines/compiler.py) | 编译资产类型、组件和交付要求，选择启用的交付。共享模板读写由 [application/pipelines.py](../mcp/application/pipelines.py) 协调 |
| [pipelines/targets.py](../mcp/domain/pipelines/targets.py) | 将选中的检查点、可编辑源和交付要求组合为任务目标 |
| [checkpoints/graph.py](../mcp/domain/checkpoints/graph.py) | 校验全局检查点 ID、前置关系、测量指标和必检项，生成拓扑顺序 |
| [checkpoints/projection.py](../mcp/domain/checkpoints/projection.py) | 将 Skill 和 View 绑定到 Checklist，区分交付涉及的前置范围和本次实际核验范围 |
| [checkpoints/status.py](../mcp/domain/checkpoints/status.py) | 对照当前标准、验收时的待核验事实、核验结果和失效记录，计算各检查点的当前结论 |
| [checkpoints/progress.py](../mcp/domain/checkpoints/progress.py) | 根据登记文件和任务按类型与可选文件汇总检查点状态和已发布版本 |

Checkpoint 定义随 Pipeline 保存在类型或组件下。Task 保存实际核验记录。工程查询返回类型声明 `assetTypes[]` 和独立的只读汇总 `progress[]`。没有登记源的任务在所属类型下单列。检查点模块不读写工程清单，也不维护独立状态表。一次任务可以覆盖多个检查点，同一检查点也可以跨任务复核。

例如，交付要求核验运动，运动依赖机位。机位可出现在交付的前置范围中，只有明确选中才会进入本次核验清单。复核机位也不会自动抹去运动的已有结论。任务需要的上游文件另由任务输入指定。

详见 [Pipeline 结构审核](pipeline.md)，包括 ID 范围、源文件约束及建任务示例。

## 3. 账户、凭证、接入点与服务

外部 Agent 和工作台统一通过 [Studio MCP 服务配置 API](service-configuration.md) 管理配置。Agent 使用 `studio_service_manage` 登记全局定义，使用 `studio_service_bind` 修改当前工程绑定。用户直接在工作台加密表单填写凭证。密钥明文不经过 Agent。

| 概念 | 保存内容 |
|---|---|
| Account · 账户 | 固定管理员 owner。所有允许访问 Nano Studio 的客户端共用此身份，无注册、角色和登录流程 |
| Credential · 凭证 | 管理员拥有的 Windows DPAPI 密文或环境变量引用，绑定授权的 HTTPS Base URL |
| Endpoint · 接入点 | HTTP API、CLI、MCP Stdio、MCP HTTP 或外部 Agent，保存连接地址或程序路径、可选默认凭证 |
| Service · 服务 | 工具能力、操作、输入 Schema、主接入点、显式备选接入点、可选模型与凭证、启用状态 |

`studio_service_list` 返回 account、credentials、endpoints、services。统一管理入口 `studio_service_manage` 的 endpoint、credential、service 操作按 ID 新建或完整更新，remove_endpoint、remove_credential、remove_service 删除定义。启停作用于服务。存在引用时禁止删除。执行位置不参与项目绑定。

注册表保存在配置文件同目录的同名 SQLite 文件（默认 `studio.local.db`），不入库。新目录不从旧管理器导入定义或凭证。已配置的本机 Blender 可以提供内置能力。现有数据库保留已登记的服务。旧管理器的适配器只转发执行请求。新建 CLI、MCP 定义不自动执行任意命令。外部 Agent 仍只参与绑定。

通用 HTTPS 适配器支持 Bearer 认证、JSON POST、可选固定 model 和 JSON 响应（最多 8 MiB），不跟随重定向。探测只连接 TLS，不校验密钥。流式、轮询、签名鉴权和媒体下载需专用适配器。

凭证按 HTTPS 地址授权。调用 `studio_workbench_open` 并指定 `credential_form` 可直达表单。工作台读取服务目录、申请一次性票据并提交密文。[credentials](../mcp/infrastructure/services/credentials.py) 在同一事务中复核接入点与凭证关联并保存授权。环境变量凭证也通过加密表单核对。项目视图不提供服务管理、派发或生产写入。工具可见性不提供访问鉴权。可信宿主和加密传输是前提，白名单客户端均有管理员权限。同一 Windows 用户下的任意代码（包括 Blender 脚本）不在密钥隔离范围内。操作步骤见 [README](../README.md#管理接入点和-api-key)。

### Service 只服务于 Editable Source

可编辑源契约声明操作槽 `serviceSlots` 和独立的只读预览槽 `previewSlot`，两者可以共用提供者。Export 将可编辑源导出为候选文件。通过验收并发布后，Artifact 供下游引用。

| 层级 | 负责的内容 |
|---|---|
| Pipeline | 资产通过 `assetTypeId` 引用可编辑资产类型，交付通过 `exportIds` 选择导出能力。模板不指定服务 ID 或接入点。 |
| Asset Type | 在原生资源上用 `serviceAccess` 将槽位、操作、显式目标检查点和输入角色关联。服务适配器无需识别业务检查点 ID。 |
| Editable Source | 在 `pipelines/<业务>/editable/` 声明源文件格式和所需工具能力。特殊制作需求通过新增或细分可编辑源类型表达。 |
| Project | 在 `project.json` 中将工具能力 ID 静态绑定到服务 ID。同一能力在本项目各资产复用。 |
| Artifact | 在 `pipelines/<业务>/artifacts/` 声明导出文件的格式、数量和组合规则。禁止声明服务槽或绑定服务。 |

例如，白模预演编辑 `blender_scene`，项目将其中的 `blender` 能力绑定到 `blender-mcp`。剪辑使用 `timeline_edit` 的 `edit_timeline` 能力。两者都能导出 `video_clip`。无需根据 MP4 文件反推服务，也无需为更换服务而拆分交付类型。

### 绑定的粒度

可编辑类型的 `serviceSlots[].id` 在同一项目中共用一个含义。文稿和图像生成分别使用 `generate_text` 与 `generate_image`。项目根目录的 `project.json` 可增加如下字段，省略时所有工具均未绑定。

```json
{"services": {"blender": "blender-mcp", "generate_text": "muse", "generate_image": "codex"}}
```

1. 调用 `studio_service_list(project)` 查询项目的 `slots`、各工具可选的 `choices` 和当前 `bindings`。不传项目时只查询全局注册表。工具槽由当前工程的可编辑源契约提供。
2. 调用 `studio_service_bind(project, slot, service_key)` 写入单个工具绑定。传 `unbound` 解绑。修改或移除服务定义前，先在引用它的项目中解绑。
3. 调用 `studio_service_dispatch(project=..., key="blender", inputs=...)`。只有全局探测允许省略项目并指定服务 ID。工具槽绑定 Service。Service 在调用前从显式登记的接入点中选择，已派发的操作不会因失败被重放。

### 按请求授权的运行

`choices` 表示可写入项目的默认绑定。`runChoices` 表示只能逐次授权的服务。后者须显式指定任务、服务和请求 ID，由本机注册表记录预检计划摘要和预算上限。两种作用域不可互换。任务授权不改项目清单，与同一项目的另一幕或另一条运行独立。系统不会在本机生成失败后自动切换到收费服务。

领域层判断目标授权，应用层验证工具绑定、上游版本及可用输入。Service 内部的[队列运行](../mcp/infrastructure/services/runs/queued.py)和[账本](../mcp/infrastructure/services/runs/ledger.py)负责单次授权和状态变更，[云视频执行器](../mcp/infrastructure/services/adapters/cloud_video.py)负责核价、锁定实际字节和回收原片，[提供者适配器](../mcp/infrastructure/services/adapters/fal_queue.py)封装模型能力、凭证用途和远程协议。增加提供者应在执行器内登记模型和传输实现，保持应用层与 H3 不依赖特定云模型。

外部调度者决定是否提交、授权金额、裁切范围和最终采用。服务在提交前持久化状态，连接中断时宁可保留待核对记录也不重发。运行输出只进入任务 Work。详见[云视频执行协议](cloud-video.md)。

### Agent 服务提供者

Codex、Muse 等 Agent 可在全局设置中注册，能力可填工具 ID 列表或 `*`。项目按相同规则选择提供者。绑定仅记录该工具能力由谁提供。Nano Studio 不会因绑定而启动 Agent 或改变任务状态。

### 本机 Blender MCP

适配器使用 [社区 MCP](https://github.com/ahujasid/mcp-for-blender/tree/4cae3ff6fd797c89a04a954a27f837d7dbcebc78) 2.6.7。将该版本检出到本机，`studio.local.json` 的 `blenderMcp.source` 指向检出目录，`blenderMcp.executable` 指向 Blender 可执行文件。全局注册 `blender-mcp`，使用内置 Blender MCP 接入点，能力 `blender`，操作 `execute_blender_code`，单次脚本传 `task_id` 和 `code`，继续编辑时另传 `source`。连续操作按[常驻编辑协议](service-configuration.md#blender-常驻编辑)传 `action`。探测会实际启动一个临时 Blender 进程检查版本。

省略 `source` 时使用任务绑定的 `.blend`，没有绑定场景时从初始场景开始。继续编辑时从 `editableSources[].ref` 选择 `.blend`，或使用该任务已登记的 `candidate:名称`。适配器关闭自动执行，在原路径打开文档，通过原生另存将普通保存目标切换到 `Work/<调用ID>/working.blend`，保留相对引用关系。修改后脚本须显式保存。工作副本不自动登记为候选，不复制外部资源，也不承诺其他机器已具备全部依赖。

单次脚本在独立后台进程中运行，需自行 `import bpy`。将结果保存到注入的 `STUDIO_WORK` 目录，再通过返回的文件路径登记。脚本和结果保留在任务的 `Work/<调用ID>/` 中，不自动验收。后台模式由适配器轮询社区插件的主线程队列，插件端口只监听回环。社区安全模式已开启，仍应只向可信执行者授权。Blender 执行沿用 Nano Studio 的网络入口校验。允许本机回环和 studioListeners 中各监听地址对应的可信来源网段，包括物理局域网和 Tailscale。获准设备可在所有已绑定 Blender 的项目中执行脚本，无需额外令牌。请在网络层隔离访客设备。项目绑定、任务状态和工具能力检查仍然生效。

**已定义、已绑定、已接入、当前在线分别判断。** 保存服务定义不会安装执行器。连通性检查成功只说明检查操作可用。派发前应验证服务启用状态、操作兼容性、输入 Schema 和目标会话。停用、解绑或离线时保留人工路径，不应静默切换到其他服务。

## 4. 一次修改怎样成为交付

1. 通过 `studio_task_create` 选择交付 ID 或独立核验目标。选择需要冻结的参考，按需提取并锁定上游。
2. 制作方选择工具。用 `studio_task_register_source` 登记工作副本，或用 `studio_task_link_native_source` 引用原生工程成员。
3. 按需用 `studio_task_attach_evidence` 记录实际依据。需要测量导出文件时，先用 `studio_task_stage_output` 暂存候选。
4. 用 `studio_task_validate` 直接核验任务。独立核验通过后完成。交付任务可在验收通过后补齐导出，再由指定角色终审并发布。
5. 下游提取已发布版本。需要切换输入版本时新建任务。

| 项目内路径 | 作用 |
|---|---|
| `Source/` | 共享原生工程文件；只有任务明确登记的成员才属于该任务的可编辑源 |
| `Tasks/<任务ID>/Inputs/` | 从上游已发布版本取回的工作副本 |
| `Tasks/<任务ID>/Source/` | 当前任务可编辑文件 |
| `Tasks/<任务ID>/Work/` | 服务创建的任务副本和工作候选，保存时不会自动进入交付目录 |
| `Tasks/<任务ID>/Output/<artifact_type_id>/` | 按强类型 ID 分目录存放的候选交付文件 |
| `Tasks/<任务ID>/Evidence/` | 验收材料 |
| Git 分支 `studio-versions` | 通过提交和原路径追溯各版文件 |

## 5. 两条流程如何复用这套设计

### [MetaHuman 数字人](../pipelines/metahuman/pipeline.json)

| 资产类型 | 交付 ID | 目标 | 终审 |
|---|---|---|---|
| turnaround | views | likeness、hairless | Agent |
| aligned_model | model | alignment、texture_quality | Agent |
| character | character_bundle | appearance | Agent |
| character | performance_sequence | performance | 人工 |
| character | build（可选） | standalone | 人工 |

每项交付还会纳入所有前置目标。

### [Video 影视制作](../pipelines/video/pipeline.json)

故事大纲（`markdown_source` → `markdown_doc`）分别供文字分镜和剧本使用；角色/场景/风格/分镜图/关键帧复用 `image_source` → `image_single`；白模预演复用 `blender_scene` → `video_clip`；配音/配乐/音效复用 `audio_project` → `audio_track`；镜头视频/剪辑时间线/成片复用 `timeline_edit` → `video_clip` / `timeline_bundle`。依赖以流程文件为准，不能从页面顺序推断输入。

## 6. 验证修改

在仓库根目录运行。Python 测试使用临时项目。安装 Node.js 后，测试还会执行组装后的 MCP App，使用模拟宿主核对交互。

```powershell
# 仅测前端组件，不需要 Python
node --test tests/test_components.mjs

# 用内存数据验证生产规则，不需要工程目录或 Blender
.venv/Scripts/python.exe -B -m unittest discover -s tests -p test_domain.py -v

# 检查扩展能力、版本绑定和并发隔离
.venv/Scripts/python.exe -B -m unittest discover -s tests -p test_extensions.py -v

# 仅测模块边界与工作台组装，不需要本机项目配置
.venv/Scripts/python.exe -B -m unittest discover -s tests -p test_boundaries.py -v

# 全量测试，含 Streamable HTTP MCP 工具、资源读取和两条流程
.venv/Scripts/python.exe -B -m unittest discover -s tests -v
```

前端开发示例和组件参数见 [UI 维护指南](../mcp/ui/README.md)。`tests/test_ui.py` 是另行配置官方 Host 后运行的浏览器回归，不包含在上述单元测试里。


### 项目参考资料、输入快照与任务源

项目工作台根据目标依赖、核验状态和发布记录展示进度。「参考」与「产物」是项目下两个相互独立的类别：登记参考不代表已使用、验收或发布。Editor View 只显示当前 Task 归属的源文件。未迁移的 project.json.sources 被忽略，不充当 Reference、进度或可编辑源。Nano 既有带凭据的已发布媒体采纳路径不属于本机制。

项目操作员先在 References/ 内放置资料，在 project.json 的 references 数组登记。以下为文档片段。

```json
{"references":[{"id":"R-front","title":"人物正面","path":"References/photos/front.png","origin":"拍摄资料","category":"人物","description":"正面中性表情"}]}
```

Task 创建时可显式提供 reference_ids。每份选中的原件在当时提交到本项目 Git 并复制到本任务 Inputs/References/<id>/。project.json 中对应任务的 reference_inputs 记录来源、原路径、Git 提交、任务内输入路径。原件后续修改不会污染旧任务。参考输入不能替代目标要求的上游已发布 Artifact。大文件仍能选择和核验；内嵌预览仅限支持的类型与大小。

UE 包留在所属原生工程中。登记源可使用 `sourceFiles[].nativeProject` 指定 `.uproject`，任务查询以 `editableSources[].nativeDocument` 展示。未登记的原生成员保留在原任务范围内。发布仅包括已核验的交付文件。

任务工具 `studio_task_link_native_source` 用 `native_project` 指明可选的 UE 原生工程文件。关联原生工程成员时保留原路径；未登记的项目文件不会自动出现。项目参考失联时仅标为不可用，不影响历史任务浏览；资料已选入任务后，参考原文件删除或更名也不影响已冻结任务输入。

### 列表列与时间来源

List 是真正的表格，Gallery 仍是画廊卡片。名称、稳定 ID、时间及适用的状态可分别排序；没有日期的条目始终排在日期末尾。窄窗口只横向滚动表格本身。时间按设备时区显示；悬停可查原 UTC，排序使用同一个可校验的时间值。列表仍不发起 Card Preview 请求。

- Task 列表按任务 ID、任务名称、任务记录更新、状态、操作排列。「任务目标」只在列表上方筛选，不另占一列；目标或交付约束仍可在 Editor View 查阅。Task 的「任务记录更新」是任务自身的 `record_updated_utc`，由该任务最后一次保存时更新；不代表制作发生的时间，也不会从历史补录倒推日期。
- Reference 的「文件更新」是该登记文件的真实修改时间；不能当作拍摄、上传或采纳时间。
- Artifact 的「发布时间」只采信原生任务已发布状态和确切的发布审核记录。没有可信发布时间的产物（包括目前的已采用历史成果）显示「—」；不借用文件修改时间。


### 核验与终审

1. `studio_task_validate` 复核锁定输入与文件版本，将逐项判断、标准、视图和实际依据记入 `validation`。失败时退回制作，复验产生新 ID，历史结果保留在 `validation_history`。
2. Checkpoint 推进资产质量状态。Pipeline 的交付要求从 AssetType 选择导出能力。独立核验无需导出，交付任务核验通过后进入待终审，产物按约定检查数量、格式和内容。
3. 交付的 `finalReviewer` 规定终审权限。Video 成片、MetaHuman 表演序列及独立程序需要本机人工批准。角色调整后按更严格的要求执行。
4. 发布前核对同一验收版本的通过记录、终审、输入链和证据有效性。人工批准后也可由 Agent 发布。已发布文件保留历史快照。

## 单任务查询与 Video 输入契约

用 `studio_task_get(project, task_id)` 获取当前标准 `criteria`、已记录检查、输入、预览和状态操作。验收后用 `validation.id` 定位本次判断和文件版本。历史结果见 `validationHistory`。终审和发布必须指定对应的 `validation_id`。

Video 制作按当前工序选择所需的已发布任务。白模和关键帧等实际输入由创建者通过 `input_task_ids` 按顺序指定。历史采用文件可只读查阅，不能自动补作上游发布任务。

创建任务时记录候选输入。首次提取时锁定具体上游发布版本与剪辑顺序，重复提取只核对或恢复原版本。上游发布新版不影响已锁定任务。需要换版时新建任务。核验、终审和发布时，Nano Studio 复核锁定版本的依赖链，并校验直接输入的文件内容。项目查询中的 `current_inputs` 对已锁任务展示锁定输入，对未锁任务展示创建时选定的上游。

## 检查点、服务和运行实例

检查点只定义 **Goal**、**Work Environment**（Source File、Resource）和 **Validation**（Criteria、Resource）。两处 Resource 表达所需条件；不承诺已有容量，也不调度。无状态 Service 组织执行并提供工具，以工程绑定和既有操作许可为边界；Checkpoint 不指定 Service、Tools、Endpoint 或 Instance。

制作时，Task 固定所选源文件及版本；实例持有租约和脏状态。验收时按 Validation 的提交 ID 校对独立交付及证据，回读提交时的 Plan 与 Criteria，不获取制作实例。冻结的验收不要求重启编辑器，也不把旧环境永久存档。最新结构参见[Pipeline 契约](pipeline.md)。
