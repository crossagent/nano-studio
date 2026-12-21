# Nano Studio 设计概念与执行边界

Nano Studio 把「要交付什么」和「由谁、在哪里执行」分开管理，用稳定的类型 ID 连接可独立维护的流程、编辑器、产物与视图。制作人员在项目里选择关卡，按照强类型产物契约与验收标准判断交付；维护人员在设置里管理可调用的服务，给可编辑类型声明的服务槽绑定执行方式。

## 0. 业务术语：数据类别、呈现模式、卡片与详情分开

| 概念 | 定义与边界 |
|---|---|
| **Reference · 参考** | 项目中可独立查阅、可被任务引作输入的参考资料；存在不代表已用于某个任务，更不代表验收或发布。 |
| **Task · 任务** | 一次实际制作或修改活动，拥有输入、可编辑源、候选交付、验收证据和状态。 |
| **Artifact · 产物** | 已正式发布的交付结果；读取已发布版本，不显示制作中的最新工作文件。 |
| **Gallery / List · 画廊 / 列表** | 同一数据集合的两种呈现模式，不是两套数据，也不是详情页。默认 Reference、Artifact 使用 Gallery，Task 使用 List。三个集合可以独立切换，保持同一组条目、顺序、过滤条件及详情入口；宿主支持时记忆偏好。 |
| **Card Preview · 卡片预览** | 进入详情前直接显示在卡片上、源自该实体的实际内容（如缩略图、短文摘录、受支持预览帧）。原则适用于三种实体；没有实际可读内容就不显示预览。标题、文件数、状态和格式图标是元信息，不算预览，更不叫 View。画廊只对视口内需要预览的卡片懒加载；列表不请求预览。 |
| **Reference View · 参考查看** | 从参考条目打开的独立只读详情，读取 Reference 自身内容与元信息；不读取任务源，不提供任务编辑、验收或产物发布。 |
| **Editor View · 任务编辑** | 打开选定 Task 后进入的详情；展示该任务的可编辑源、工具、候选与证据，并按服务器许可提供制作与验收操作。不是单个文件的编辑器组件，创建任务也不是一个已存在任务的 Editor View。 |
| **Artifact View · 产物查看** | 打开已发布产物后的独立只读详情，读取发布时冻结的数据。可以查看或下载支持的文件，不跳到 Editor View，也不开放修改和审核操作。 |

工作台入口仍为同级「参考｜任务｜产物」，初次进入项目选中任务。各详情可复用图像、文稿或模型展示组件；复用展示技术不改变数据归属和权限。

### 命名映射与接口边界

- 集合：`renderReferenceCollection`、`renderTaskCollection`、`renderArtifactCollection`。使用 Collection 而不是把 Gallery 写成数据类型。
- 详情：`renderReferenceView`、`renderEditorView`、`renderArtifactView`。只给实际详情入口用 View 名称；创建任务的表单不是 Editor View。
- 卡片：`gallery-card` 是卡片样式，不承诺该卡片含 Card Preview；只在实际返回图像内容后展示。
- 展示绑定 `editorView` / `artifactView` 是现有项目查询中的**组件 ID**，不是详情路由。路径、键及类型 ID 不因术语调整而改名。
- `studio_reference_preview` 和 `studio_artifact_preview` 返回受权限限制的媒体数据，不打开 View，未来也可由 Card Preview 复用；沿用已有名称与参数。`studio_workbench_open` 仍打开工作台资源，不代表某一种详情。`studio_card_preview` 是只读 App 工具，按项目和实体 ID 取得派生的缩略内容；详情保留原接口。


## 一张图看懂两个方向

```mermaid
flowchart LR
  TR[contracts 业务契约] -->|定义| ET[EditableType 可编辑源类型]
  TR -->|定义| AT[ArtifactType 交付产物类型]
  P[Project 项目] -->|选择| L[Pipeline 流程]
  L --> C[Checkpoint 关卡 · 零 UI 字段]
  C -->|editable| ET
  C -->|exports| AT
  ET -.->|UI 按 ID 选择| EV[可编辑源白名单组件]
  ET -->|声明| SL[serviceSlots 服务槽]
  SL -->|project.json 的 services 静态绑定| S[Service 制作服务]
  S -->|归属| EP[Endpoint 接入点]
  EP -->|默认| K[Credential 凭证]
  S -->|可覆盖| K
  AOwner[Account 管理员] -->|拥有| K
  K -->|属于| T
  AT -->|定义形状与校验| SH[single / pair / set]
  AT -.->|UI 按 ID 选择| AV[交付物白名单组件]
  C -->|发起| J[Task 任务]
  J --> E[Editable Source 可编辑源]
  ET -->|约束| E
  S -->|制作或修改| E
  E -->|Export 导出| W[候选交付文件]
  AT -->|约束| W
  W --> R{核验与验收}
  R -->|退回| J
  R -->|通过| A[已通过]
  A -->|单独发布| D[已发布版本]
  D -->|按依赖提取| N[下游关卡]
```

## 1. 按修改目的查找模块

**改双图对比时，只打开 [双图组件](../mcp/ui/views/image_pair_compare/) 和 [组件测试](../tests/test_components.mjs)。** 本地执行 `node --test --test-name-pattern=image_pair_compare tests/test_components.mjs` 即可验证并排、叠图和透明度滑块。组件不需要项目目录、服务管理器或 MCP 连接。

| 需求 | 修改入口 | 该模块拥有的决定 |
|---|---|---|
| 增加关卡或调整依赖 | [pipelines/](../pipelines/) | 关卡引用的类型 ID、上游、验收说明、可选项 |
| 改上游选择、镜号和剪辑顺序 | [workflow/dependencies.py](../mcp/core/workflow/dependencies.py) | 从已发布任务中解析输入版本 |
| 修改单个源类型 | [contracts/editable/](../contracts/editable/) | 源文件扩展名和服务槽。通用规则在 [sources.py](../mcp/core/editors/sources.py) |
| 修改单个交付要求 | [contracts/artifacts/](../contracts/artifacts/) | 文件数量和扩展名。通用形状规则在 [validation.py](../mcp/core/artifacts/validation.py) |
| 修改现有 Editor 或 View | [editors/](../mcp/ui/editors/) 或 [views/](../mcp/ui/views/) 下对应目录 | 组件私有的 render.js 和可选 style.css |
| 为类型换展示组件或调整展示选项 | [Editor 绑定](../mcp/ui/editors/bindings.json)、[View 绑定](../mcp/ui/views/bindings.json) | 一个类型只选一个默认组件，多个类型可以复用同一个组件 |
| 修改审核证据、权限、意见要求 | [review/policy.py](../mcp/core/review/policy.py) | 审核授权、说明、证据与审计记录 |
| 修改任务状态及允许的操作 | [tasks/transitions.py](../mcp/core/tasks/transitions.py) | 合法流转和可用操作。执行编排在 [lifecycle.py](../mcp/core/tasks/lifecycle.py) |
| 修改存储实现 | [files.py](../mcp/core/files.py)、[resources.py](../mcp/core/resources.py) | 路径、原子写入、哈希、快照 |
| 修改项目绑定、接入点、凭证或 MCP 参数 | [services.py](../mcp/core/services.py)、[service_registry.py](../mcp/core/service_registry.py)、[service_vault.py](../mcp/core/service_vault.py)、[tools/](../mcp/tools/) | 解析项目配置、传输、工具签名与参数适配 |

### 模块间的约定

- 类型文件名去掉 `.json` 后就是类型 ID。流程用 `editable` 和 `exports` 引用类型，禁止关卡覆盖 UI。源和产物均使用小写扩展名。产物的空扩展名列表允许任意后缀。
- 工作流和任务执行只读取业务契约。项目读取接口通过 [bindings.py](../mcp/ui/bindings.py) 给返回副本增加展示信息，维持 `types.editableTypes` 与 `types.artifactTypes` 的结构。工作台按类型 ID 查找数据，不依赖注册表顺序。无效绑定降级为普通文件列表或通用编辑器。
- [审核面板](../mcp/ui/components/actions.js) 读取每个任务的 `availableActions`。每项包含 `id`、`label`、`disabled`，审核操作另有 `localOnly` 和 `requiresNote`。例如要强制 API 退回时填写理由，只需将 `reject` 加入审核策略的 `REQUIRE_NOTE`。前端据此展示输入框，后端独立校验。任务文件中不保存这些运行时权限。
- 新模块直接引用职责所属模块。`core/pipeline.py` 仅为旧脚本保留常用导入。业务层不能引用工作台、工具、MCP SDK 或兼容入口。
- 改变接口语义时要单独考虑存量任务。例如更改节点 ID、类型 ID 或将六张图改为两张图，需要迁移或采用新的流程版本。当前实现不会改写旧任务。

## 2. 项目和生产流程

| 概念 | 职责 | 存放位置或标识 |
|---|---|---|
| Type Registry · 类型注册表 | 按类型 ID 定义源文件和产物的业务规则 | [contracts/](../contracts/) |
| Project · 项目 | 隔离一个制作对象的源文件、任务、证据与版本。MetaHuman 中一个项目对应一个人，Video 中可以对应一部影片 | 配置根目录下的一级目录；目录名就是项目 ID，所有根目录之间不得同名 |
| Pipeline · 流程 | 定义可复用的制作顺序、依赖和可选环节 | [pipelines](../pipelines) 下的 JSON 文件，使用稳定的流程 ID |
| Checkpoint · 关卡 | 在一类错误还容易定位和返工时独立验收，明确下游可以依赖什么（零 UI 字段） | 流程内唯一的节点 ID，通过 `editable` 与 `exports` 引用强类型 ID |
| Task · 任务 | 记录为完成该关而进行的一次具体工作 | 项目内的任务 ID、上游版本、工作源、候选和状态 |
| Artifact · 产物 | 可供下游引用的已发布交付结果及其版本 | 交付清单记录强类型 ID、来源和内容标识，共享内容可复用 |
| Evidence · 验收证据 | 说明产物在何种条件下通过了哪些检查 | 截图、对照图、录屏、测量报告等 |

**目录负责发现，项目声明负责选择流程。** 在独立 Nano Studio 中，扫描配置根目录即可发现项目，无需另建项目登记表。项目目录中的 `project.json` 用 `pipeline` 选择流程，`enabled` 启用可选节点。声明不完整时应显示修复提示。目录中已有文件不代表履行过验收和发布手续。

### 每个 Checkpoint 必须回答的问题

| 页面内容 | 定义时要回答的问题 |
|---|---|
| 节点目的 | 这一步消除什么不确定性？失败时应回到哪一关？ |
| 上游输入 | 使用哪些已发布版本？哪些照片、参考头或台词由外部提供？ |
| 可编辑源类型 (`editable`) | 退回后使用哪些 `editableTypes` 继续修改？对应哪些服务槽？ |
| 返工说明 (`tools`) | 没有自动化执行器时怎样人工返工？ |
| 验收标准与验证方式 (`checks`) | 用哪个工具、在什么机位或条件下检查，留下什么证据？ |
| 通过后发布 (`exports`) | 交付哪些 `artifactTypes`（`single` / `pair` / `set`）供下游依赖？ |

`checkpoints` 决定页面顺序，`requires` 引用直接上游 ID，允许跨关依赖。变更流程时保留已有节点的 ID 和序号。需要改变历史任务语义时，新建流程版本并制定迁移方案。

## 3. 账户、凭证、接入点与服务

项目列表的设置管理全局注册表。项目内的“制作服务”只修改当前项目绑定。

| 概念 | 保存内容 |
|---|---|
| Account · 账户 | 固定管理员 owner。所有允许访问 Nano Studio 的客户端共用此身份，无注册、角色和登录流程 |
| Credential · 凭证 | 管理员拥有的 Windows DPAPI 密文或环境变量引用，绑定授权的 HTTPS Base URL |
| Endpoint · 接入点 | HTTP API、CLI、MCP Stdio、MCP HTTP 或外部 Agent，保存连接地址或程序路径、可选默认凭证 |
| Service · 服务 | 所属接入点、工具能力、操作、输入 Schema、可选模型 ID、可选覆盖凭证、启用状态 |

`studio_service_list` 返回 account、credentials、endpoints、services。统一管理入口 `studio_service_manage` 的 endpoint、credential、service 操作按 ID 新建或完整更新，remove_endpoint、remove_credential、remove_service 删除定义。启停作用于服务。存在引用时禁止删除。执行位置不参与项目绑定。

注册表保存在配置文件同目录的同名 SQLite 文件（默认 `studio.local.db`），不入库。首次读取时按 `serviceManagerPort` 一次性导入原服务 ID 和凭证引用。原管理器离线时导入失败可重试。内置适配器保留原执行通道，旧管理器后续配置不再自动同步。新建 CLI、MCP 定义不自动执行任意命令。外部 Agent 仍只参与绑定。

通用 HTTPS 适配器支持 Bearer 认证、JSON POST、可选固定 model 和 JSON 响应（最多 8 MiB），不跟随重定向。探测只连接 TLS，不校验密钥。流式、轮询、签名鉴权和媒体下载需专用适配器。

工作台凭证页通过 app 可见的 `studio_credential_begin` 申请 120 秒一次性公钥，浏览器用 Web Crypto 加密，`studio_credential_save` 接收密文并校验凭证与地址后用 Windows 当前用户 DPAPI 保存。工具可见性不提供访问鉴权。可信宿主和加密传输是前提，白名单客户端均有管理员权限。同一 Windows 用户下的任意代码（包括 Blender 脚本）不在密钥隔离范围内。操作步骤见 [README](../README.md#管理接入点和-api-key)。

### Service 只服务于 Editable Source

**只有可编辑源契约可以声明 `serviceSlots`。** Service 用于制作或修改 Editable Source。Export 将可编辑源导出为候选文件。通过验收并发布后，Artifact 供下游引用。

| 层级 | 负责的内容 |
|---|---|
| Pipeline | 关卡通过 `editable` 引用可编辑源类型，通过 `exports` 引用交付类型。关卡不指定服务 ID 或接入点。 |
| Editable Source | 在 `contracts/editable/` 声明源文件格式和所需工具能力。特殊制作需求通过新增或细分可编辑源类型表达。 |
| Project | 在 `project.json` 中将工具能力 ID 静态绑定到服务 ID。同一能力在本项目各关卡复用。 |
| Artifact | 在 `contracts/artifacts/` 声明导出文件的格式、数量和组合规则。禁止声明服务槽或绑定服务。 |

例如，白模预演编辑 `blender_scene`，项目将其中的 `blender` 能力绑定到 `blender-mcp`。剪辑使用 `timeline_edit` 的 `edit_timeline` 能力。两者都能导出 `video_clip`。无需根据 MP4 文件反推服务，也无需为更换服务而拆分交付类型。

### 绑定的粒度

可编辑类型的 `serviceSlots[].id` 在同一项目中共用一个含义。文稿和图像生成分别使用 `generate_text` 与 `generate_image`。项目根目录的 `project.json` 可增加如下字段，省略时所有工具均未绑定。

```json
{"services": {"blender": "blender-mcp", "generate_text": "muse", "generate_image": "codex"}}
```

1. 调用 `studio_service_list(project)` 查询项目的 `slots`、各工具可选的 `choices` 和当前 `bindings`。不传项目时只查询全局注册表。旧管理器返回的流程级槽位不参与 Nano Studio 解析。
2. 调用 `studio_service_bind(project, slot, service_key)` 写入单个工具绑定。传 `unbound` 解绑。修改或移除服务定义前，先在引用它的项目中解绑。
3. 调用 `studio_service_dispatch(project=..., key="blender", inputs=...)`。只有全局探测允许省略项目并指定服务 ID。每次只读取一个静态目标，不自动选机或回退。

### Agent 服务提供者

Codex、Muse 等 Agent 可在全局设置中注册，能力可填工具 ID 列表或 `*`。项目按相同规则选择提供者。绑定仅记录该工具能力由谁提供。Nano Studio 不会因绑定而启动 Agent 或改变任务状态。

### 本机 Blender MCP

适配器使用 [社区 MCP](https://github.com/ahujasid/mcp-for-blender/tree/4cae3ff6fd797c89a04a954a27f837d7dbcebc78) 2.6.7。将该版本检出到本机，`studio.local.json` 的 `blenderMcp.source` 指向检出目录，`blenderMcp.executable` 指向 Blender 可执行文件。全局注册 `blender-mcp`，使用内置 Blender MCP 接入点，能力 `blender`，操作 `execute_blender_code`，输入为 `task_id` 和 `code` 两个字符串。探测会实际启动一个临时 Blender 进程检查版本。

每次脚本在独立后台进程中运行，需自行 `import bpy`。将结果保存到注入的 `STUDIO_WORK` 目录，再通过返回的文件路径登记。脚本和结果保留在任务的 `Work/<运行ID>/` 中，不自动提交。后台模式由适配器轮询社区插件的主线程队列，插件端口只监听回环。社区安全模式已开启，仍应只向可信执行者授权。Blender 执行沿用 Nano Studio 的网络入口校验。允许本机回环和 studioListeners 中各监听地址对应的可信来源网段，包括物理局域网和 Tailscale。获准设备可在所有已绑定 Blender 的项目中执行脚本，无需额外令牌。请在网络层隔离访客设备。项目绑定、任务状态和工具能力检查仍然生效。

**已定义、已绑定、已接入、当前在线分别判断。** 保存服务定义不会安装执行器。连通性检查成功只说明检查操作可用。派发前应验证服务启用状态、操作兼容性、输入 Schema 和目标会话。停用、解绑或离线时保留人工路径，不应静默切换到其他服务。

## 4. 一次修改怎样成为交付

1. 在关卡创建任务，记录要改什么和预期验证结果。首关使用原始参考，后续任务记录上游发布版本。
2. 提取输入，按需调用服务槽或人工制作。通过 `studio_task_register_source` 登记符合 `editableTypes` 扩展名契约的可编辑源。
3. 导出候选交付物，通过 `studio_task_stage_output` 放入 `Output/<artifact_type_id>/`（校验类型 ID 与扩展名）。
4. 提交整关候选（`studio_task_submit`）。后端按 `artifactTypes` 校验所有声明的产物形状（`single` 恰好 1 个、`pair` 恰好 2 个、`set` 满足最小/最大数量）与扩展名，确认 `Evidence/` 非空后按 SHA-256 冻结到 `Objects/`，进入人工验收。
5. 通过后单独发布（`studio_task_publish`）。直接上游在制作期间更新时，核对新版本并重新验收。历史发布保留原有引用。
6. 下游提取已发布产物。后续对工作源的修改不应改变已经发布的内容。

| 项目内路径 | 作用 |
|---|---|
| `Source/` | 共享原生工程文件；只有任务明确登记的成员才属于该任务的可编辑源 |
| `Pipeline/<任务ID>/Inputs/` | 从上游已发布版本取回的工作副本 |
| `Pipeline/<任务ID>/Source/` | 当前任务可编辑文件 |
| `Pipeline/<任务ID>/Output/<artifact_type_id>/` | 按强类型 ID 分目录存放的候选交付文件 |
| `Pipeline/<任务ID>/Evidence/` | 验收材料 |
| `Objects/` | 按内容标识保存的项目内快照 |

## 5. 两条流程如何复用这套设计

### [MetaHuman 数字人](../pipelines/metahuman.json)

| 关卡 | 可编辑源类型 (`editable`) | 交付产物类型 (`exports`) | 形状与视图 |
|---|---|---|---|
| ① 双版三视图 (`mh1`) | `image_source` | `turnaround_pair` | `pair` → `image_pair_compare` |
| ② 无毛发 3D 头模 (`mh2`) | `blender_scene`, `texture_source` | `mesh_bundle` | `set` → `static_glb` |
| ③ Blender 尺寸与对位 (`mh3`) | `blender_scene` | `mesh_bundle` | `set` → `static_glb` |
| ④ UE 中立脸贴合 (`mh4`) | `ue_project` | `ue_asset_bundle` | `set` → `file_bundle_preview` |
| ⑤ 面部绑定与表情校正 (`mh5`) | `ue_project` | `ue_asset_bundle` | `set` → `file_bundle_preview` |
| ⑥ 皮肤、妆容与毛发 (`mh6`) | `ue_project`, `texture_source`, `groom_source` | `look_pair`, `groom_bundle` | `pair` → `image_pair_compare`, `set` → `file_bundle_preview` |
| ⑦ UE Assembly (`mh7`) | `ue_project` | `ue_asset_bundle` | `set` → `file_bundle_preview` |
| ⑧ 连续表演验收 (`mh8`) | `level_sequence_source` | `sequence_bundle` | `set` → `file_bundle_preview` |
| ⑨ Packaging (`mh9`) | `ue_project` | `packaged_build` | `set` → `file_bundle_preview` |

### [Video 影视制作](../pipelines/video.json)

故事大纲（`markdown_source` → `markdown_doc`）分别供文字分镜和剧本使用；角色/场景/风格/分镜图/关键帧复用 `image_source` → `image_single`；白模预演复用 `blender_scene` → `video_clip`；配音/配乐/音效复用 `audio_project` → `audio_track`；镜头视频/剪辑时间线/成片复用 `timeline_edit` → `video_clip` / `timeline_bundle`。依赖以流程文件为准，不能从页面顺序推断输入。

## 6. 验证修改

在仓库根目录运行。Python 测试使用临时项目。安装 Node.js 后，测试还会执行组装后的 MCP App，使用模拟宿主核对交互。

```powershell
# 仅测前端组件，不需要 Python
node --test tests/test_components.mjs

# 仅测模块边界与工作台组装，不需要本机项目配置
.venv/Scripts/python.exe -B -m unittest discover -s tests -p test_boundaries.py -v

# 全量测试，含 Streamable HTTP MCP 工具、资源读取和两条流程
.venv/Scripts/python.exe -B -m unittest discover -s tests -v
```

前端开发示例和组件参数见 [UI 维护指南](../mcp/ui/README.md)。`tests/test_ui.py` 是另行配置官方 Host 后运行的浏览器回归，不包含在上述单元测试里。


### 项目参考资料、输入快照与任务源

项目工作台仅根据 Task 状态展示进度。「参考」与「产物」是项目下两个相互独立的类别：登记参考不代表已使用、验收或发布。Editor View 只显示当前 Task 归属的源文件。未迁移的 project.json.sources 被忽略，不充当 Reference、进度或可编辑源。Nano 既有带凭据的已发布媒体采纳路径不属于本机制。

项目操作员先在 References/ 内放置资料，在 References/index.json 明确登记：

```json
{"version":1,"items":[{"id":"R-front","title":"人物正面","path":"References/photos/front.png","origin":"拍摄资料","category":"人物","description":"正面中性表情"}]}
```

Task 创建时可显式提供 reference_ids。每份选中的原件在当时冻结到本项目 Objects 并复制到本任务 Inputs/References/<id>/。task.json.reference_inputs 记录来源、原路径、不可变对象键、任务内输入路径。原件后续修改不会污染旧任务。参考输入不能替代关卡要求的上游已发布 Artifact。大文件仍能选择和核验；内嵌预览仅限支持的类型与大小。

对于不能搬散的 UE 包，可由迁移程序在具体 Task 显式登记 source_members，每项为 {path,workspace?}。path 是完整原生工程中、项目 Source/ 下的相对文件，workspace 是其可选 .uproject。仍只有该 Task 的 Editor 展示这些成员，同一原生工程可被多个任务使用；发布只包括 Output 的冻结文件，不发布可编辑源。孤立原生包不是独立可运行的 UE 工程。没有可靠依赖或验收记录的任务保留待补齐状态。

任务编辑工具 `studio_task_link_native_source` 可把既有工程成员关联到本任务而不移动任何文件；未登记的项目文件不会自动出现。项目参考失联时仅标为不可用，不影响历史任务浏览；资料已选入任务后，参考原文件删除或更名也不影响已冻结任务输入。

### 列表列与时间来源

List 是真正的表格，Gallery 仍是画廊卡片。名称、稳定 ID、时间及适用的状态可分别排序；没有日期的条目始终排在日期末尾。窄窗口只横向滚动表格本身。时间按设备时区显示；悬停可查原 UTC，排序使用同一个可校验的时间值。列表仍不发起 Card Preview 请求。

- Task 列表按任务 ID、任务名称、任务记录更新、状态、操作排列。「制作阶段」只在列表上方筛选，不另占一列；实际关卡约束仍可在 Editor View 查阅。Task 的「任务记录更新」是任务记录文件 `task.json` 的最后写入时间；不代表制作发生的时间，也不会从历史补录倒推日期。
- Reference 的「文件更新」是该登记文件的真实修改时间；不能当作拍摄、上传或采纳时间。
- Artifact 的「发布时间」只采信原生任务已发布状态和确切的发布审核记录。没有可信发布时间的产物（包括目前的已采用历史成果）显示「—」；不借用文件修改时间。


### Checkpoint 审查边界

同类型项目共享 pipelines/video.json 或 pipelines/metahuman.json；暂不生成 Project Pipeline Instance。checks 定义可观察、可逐条判断的 Validation 标准，finalReviewer 定义最终验收职责：agent 或 human。只有 video.final（成片）及 metahuman.mh8（连续数字人表演）是 human。旧全局/项目 review_policy 不参与授权。

1. **提交**作文件/依赖契约检查，冻结 Source、Output、Evidence，分配提交 ID、固定此版标准及角色。提交本身不作质量判断。
2. **Validation**：通过 studio_task_validate，逐条给出通过/失败、理由、对应冻结证据路径；服务核验路径、快照完整性和提交 ID，不替代对内容的专业判断。失败退回制作；重提分配新的提交 ID，旧检查保留历史但不能沿用。通过仍然待最终验收。
3. **Final Review**：按关卡由 Agent 走 MCP 或交互式本机操作员作正式决定，须给理由。人工角色不能从 MCP 验收；正在审查时角色收紧，本次提交取更严格的角色。两步分开记录，但 Agent 关卡不声称验证者与最终验收者具有独立认证的主体身份。
4. **发布**是单独操作，要求同一提交通过上述两项，重验输入依赖与冻结快照。人工关卡完成本机最终批准后，可以由 Agent 独立操作发布。已发布历史只读；历史待验收记录首次显式 Validation 绑定现有快照和届时标准，历史已通过但未发布须退回重提，不会捏造核验或验收。

## 单任务查询与 Video 输入契约

提交成功后可直接用 `studio_task_submit` 返回的 `submission.id`、`submission.criteria` 和冻结证据进行 Validation。断线恢复时，`studio_task_get(project, task_id)` 只读取单个任务及其流程定义，返回输入记录、当前提交、证据相对路径、核验结果、最终审核人及当前状态允许的操作。操作提示不保证上游可用，执行时仍须通过流程校验。制作中或退回待修改的任务没有可审核的当前提交。

Video 风格以已发布剧本为输入；构图分镜图只依赖文字分镜；首帧（关键帧）须同时提取同镜头分镜图与项目的已发布风格。工作依据保存在任务中，不回写旧发布历史。旧风格/首帧仍可查阅，但若缺少新依赖，生产链须按新契约重做候选与验收，不补造历史。显式采纳、成对指认的历史镜头输入仍沿用原只读规则。

创建任务时记录候选输入。首次提取时锁定具体上游发布版本与剪辑顺序，重复提取只核对或恢复原版本。上游发布新版不影响已锁定任务。需要换版时新建任务。提交、核验、通过和发布时，Nano Studio 复核锁定版本的依赖链，并校验直接输入的文件内容。项目查询中的 `current_inputs` 对已锁任务展示锁定输入，对未锁任务展示当前可选上游。
