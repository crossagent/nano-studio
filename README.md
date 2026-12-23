# Nano Studio

Nano Studio 是一个通用工作流适配器，将项目的流程定义、交付要求与执行工具连接起来。各项目可按需选择流程，绑定本机工具、远程服务或外部 Agent。

## 目录结构

[MCP Schema](mcp/Schema/) 统一定义协议字段与能力约束。[业务配置](pipelines/) 按 `video`（影视）和 `metahuman`（角色制作）分开存放，共用配置由 `shared/` 显式提供。`platform/` 提供共享工具。项目根目录由本机配置；项目 ID 就是该目录下的项目文件夹名，例如 `starcraft`。Nano Studio 管理项目中的 `References/` 和 `Tasks/`，文件版本由各项目 Git 管理。旧项目的已采用文件按原清单只读查阅，不把旧目录或名称当成新建任务的规范。详见[目录与归档规则](DIRECTORY.md)。

## 软件架构

Nano Studio 采用[四层架构](docs/studio-design.md#四层架构设计原则)。表现层包括 [MCP 工具](mcp/tools/)和[工作台](mcp/ui/)。[应用层](mcp/application/)负责工程管理和任务调度，协调另外两层完成操作。[生产领域层](mcp/domain/)判断生产状态和操作权限，[基础设施层](mcp/infrastructure/)提供存储、服务接入、原生渲染和测量。生产领域层与基础设施层互不导入。

开发前可查阅[一级模块的划分标准](docs/studio-design.md#一级模块的划分标准)、[依赖方向](docs/studio-design.md#运行时依赖方向)、[扩展生产能力](docs/studio-design.md#扩展生产能力)、[并发边界](docs/studio-design.md#耗时操作与并发边界)和[模块索引](docs/studio-design.md#模块索引)。

[Project Manifest](docs/studio-design.md#editable-source-与-service-workspace) 保存工程事实。Task 用 Editable Source 声明编辑起点。调用 `studio_task_get` 查看 `editableSources[]`，已绑定的任务以 `fileId` 和 `gitCommit` 引用登记源。Service 管理 Workspace，Adapter 按需准备环境。Editor View 展示源文件和可用操作。详见 [Task 协议字段](docs/pipeline.md#task-协议字段)和[显式升级到 V7](docs/pipeline.md#显式升级到-v7)。

Service 选择 Endpoint，由 Adapter 准备执行环境。本机 UE Creator 和 Blender 使用独立的 [Git 工作副本](docs/service-configuration.md#本机工作副本的回收与恢复)，无需逐任务建分支或合并。远端服务自行准备环境。保存候选后由人或外部调度者决定是否采用，交付仍走核验和发布流程。Run 和 Session 是 Service 按需使用的内部机制。见[调用关系](docs/studio-design.md#taskservicerun-与-session)和[Service 二级模块图](architecture/generated/services.md)。

## 制作流程和服务

设计资产类型、划分检查点或调整工具权限前，先读[协议设计总纲](docs/protocol-design.md)。总纲说明 Pipeline、AssetType、Task、Artifact 的职责，以及文件依赖和成品注册的归属。

[Pipeline 结构审核](docs/pipeline.md) · [MetaHuman 流程](pipelines/metahuman/pipeline.json) · [Video 流程](pipelines/video/pipeline.json)

新建项目依赖 Git。每个项目使用独立目录与独立 Git 仓库。通过 `studio_project_init` 创建时，项目将全局模板复制到 `project.json` 的 `pipeline` 字段，任务、参考和失效记录初始化为空数组。业务目录下的 [资产类型](pipelines/README.md) 定义原生资源适配器、物理组件与导出能力。V7 模板通过 `assetTypes[]` 引用类型，在类型及组件上声明检查点和验收要求，实际文件输入由任务选择，单独列出交付要求。调用 `studio_pipeline_get` 可读取完整模板。在项目「交付标准」查看该工程自己的实例。在工作台「进度」页可检查各目标的依赖、待核验事实和按类型与文件汇总的状态，查看关联任务和已发布产物。Agent 可通过 [studio_pipeline_update 修改共享交付标准](docs/pipeline.md#agent-修改交付标准)，只影响未来创建的工程。当前工程由 Agent 直接编辑工程根目录 `project.json` 的 `pipeline` 字段，不提供工程实例读写接口。视频和数字人模板、工程实例及任务均须符合 [MCP 当前 Schema](mcp/Schema/)（Pipeline V7）。旧协议须显式迁移后才能继续生产。`studio_project_list` 的 `errors` 列出不符合规范的模板和工程。模板经验更新不会覆盖工程定制。

**检查点推进资产，交付规则选择产物。** `AssetType.exports` 声明导出能力，`Pipeline.deliverables` 选择导出项、必验检查点和终审人。同一个资产可多次独立核验，也可以按不同交付要求导出多个版本。完成制作后直接调用 `studio_task_validate`，系统将依据和结论写在同一次验收记录中。详见[任务与验收](docs/pipeline.md#任务与验收)。

只有业务目录或共享目录中的 `editable/` 可以声明制作槽 `serviceSlots` 和必填的独立预览槽 `previewSlot`。具体提供者由项目 `services` 绑定。预览读取明确指定的工作源，导出、验收和发布各自独立。

### Preview Service 原生渲染约定

MetaHumanCharacter 单角色静帧只读取 MetaHuman Creator 资产编辑器的原生视口。服务在独立 UE 编辑器进程中打开角色，按请求设置 Creator 环境、灯光、质量和机位，曝光交给 Creator，开启已用纹理完整加载。返回的 telemetry.capturePath 为 `creator_viewport`。需要可运行 Slate 和 GPU 渲染的桌面会话。无法加载模块、打开视口或读帧时直接报错，禁止改走 SceneCapture。拟合双网格、Save Pose 基准、动画及关卡和蓝图预览各用独立的 UE 场景流程。

首次部署或切换 UE 版本时，使用服务配置中的 UnrealEditor.exe 路径运行 `./platform/preview/StudioViewportBuild/Build.ps1 -UnrealEditor <路径>`。需要匹配的 Win64 C++ 构建工具。模块由预览进程按命令行加载，无需安装到角色工程。

制作中的角色可用 [Creator 常驻精修服务](platform/unreal/README.md)。通过 `engine_action` 的 `status` 探测视口，`begin` 打开或复用任务工作副本，`capture` 直接读取未保存的当前画面。工作帧仅供调整时对照。关闭 UE 前用 `save` 保留候选，或用 `discard` 放弃修改。服务不接管手动打开的 UE。

检查点验收先读 `studio_task_get.previews`。工作台和 MCP 按同一 View 选择两种入口。实时查看登记源或可编辑候选用 `studio_editable_preview`，读取任务文件、留证或指定历史验收版本用 `studio_artifact_preview`。缺少执行配置、输入或留证时说明原因，不用另一种来源补位。详见[检查点预览协议](docs/pipeline.md#检查点预览协议)。


MetaHuman 全身三视图验收统一使用 UE 原生预览的 Body 档。读取当前角色，固定姿态、材质、画幅和相对光照，按角色轴取正面 0°、侧面 90°、背面 180°，俯仰角为 0°。三视图只调整相机 yaw，Creator 默认由灯架父节点跟随相机，子灯架手动偏移 lightRotation 固定为 0°。转身前按 Creator 的头身合并包围盒、默认视场角和取景半径计算机距，统一后退 4% 留出脚尖空间。检查头顶与脚底完整可见。三张图保持同尺度，不逐张裁切放大。Far 用于补充远景，Face、Hands、Feet 用于局部检查。初始拟合和 Save Pose 对照仍按各自专用规则取景。

视频剪辑任务使用 `preview_timeline_edit` 槽和 `video_preview` 协议。打开任务后点击「查看候选视频」，按取回时间和运行 ID 选择版本，再点「预览候选视频」。列表按文件修改时间倒序排列。候选文件需要先通过生成服务取回到任务的 `Work/<run_id>/candidate.mp4`。预览不会登记源、核验或发布。

### MCP 读取白模原片和镜头候选

调用 `studio_video_candidates(project, task_id)`，传入视频所属任务的 ID。检查 `candidates`，按 `source` 选中一项，将该项的 `preview.arguments` 原样传给 `preview.tool` 指定的工具。列表为空时查看 `previewHelp`。视频读取无需调用 `studio_artifact_preview`。

| 目标 | 传入的任务 | 选中后如何读取 |
|---|---|---|
| 白模原片 | 已发布的 previs 任务 | `preview.tool` 直接指向 `studio_preview_media_read`，读取经校验的 `Output/video_clip/*.mp4` 发布快照 |
| 镜头候选 | 已取回候选的 shot 任务 | `preview.tool` 指向 `studio_editable_preview`。再将返回的 `next.arguments` 传给 `next.tool` 指定的 `studio_preview_media_read` |

每次将 `dataBase64` 单独解码为字节，按顺序追加到同一 MP4。若 `eof=false`，沿用本次读取的 token，将 `offset` 设为响应中的 `offset + length`，继续调用 `studio_preview_media_read`。当 `eof=true` 时，核对累计字节数与 `totalBytes` 一致。token 过期后重新查询并选中同一原片，从头读取。播放依赖宿主支持原视频编码。

剪辑任务也可用 `studio_editable_preview` 直接预览当前任务的 `Source/*.mp4`，传入项目、资产 ID、任务 ID、`source_type="timeline_edit"` 和源文件相对路径。

所有制作工程的预览必须由源工具原生渲染。工作台提交明确的源文件引用、视图模板及渲染参数。服务在本机解析已授权路径，使用服务配置保存的工具路径调用对应工具，并返回原生画面与来源记录。工作台只展示结果。禁止将工程导出后改用第三方渲染器、网页重建或外部拟合来替代原生预览。缺少工具、源或原生渲染能力时明确报告不可用。现成图片、音视频和文本可直接解码展示，传输转码不得改变场景内容。

UE 自动拟合对照使用 preview_ue_project 的 still 模式。角色与 fitTarget 均须登记在同任务同工程中。fitLayer 选择 both、external 或 fitted。UE 在共同世界坐标中以双色材质做深度遮挡，保留源文件摘要与组件变换。不得为制造穿插效果而移动模型。

初始拟合姿态 View 默认读取已验收任务 Evidence/SolveUE/frames/ 的五张 UE 原生正交帧。Save Pose 基准网格 View 读取 Evidence/AnchorUE/frames/ 和 save_pose.txt。两组帧按 -90、-45、0、45、90 度排序。实时预览使用 poseView=initial，在生成预览角色后按原目标网格键调用 SetEvaluateBodyPose 和 SetToTargetPosedState，再应用 Creator 的 Topology、Skin 或 Clay。该模式需要工程启用匹配 UE 版本的 PoseBridge。缺少缓存姿态或插件时停止，禁止回退到普通重开角色。poseView=baseline 仅用于由原生 DNA 生成的基准骨骼网格。

## Nano Studio MCP App

`mcp/server.py` 是仓库内唯一的 MCP 服务与工作台入口，流程、源文件和交付配置位于 `pipelines/<pipelineId>/`。修改前可按需求查阅 [模块索引](docs/studio-design.md) 和 [Editor 与 View 开发示例](mcp/ui/README.md)。复制 `studio.example.json` 为 `studio.local.json` 并配置本机项目根目录后，注册 MCP：

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item studio.example.json studio.local.json
./Studio.ps1 start
codex mcp add studio --url http://127.0.0.1:14659/mcp
```

Nano Studio 通过 Streamable HTTP 独立运行。Codex 只需注册一次 URL。更新代码后执行 `./Studio.ps1 restart`，用 `./Studio.ps1 status` 查看监听，`./Studio.ps1 stop` 停止。电脑重启后需要再次 start。已有安装的 `serviceManagerPort` 仅用于执行已登记的旧管理器服务。新的服务目录不从其他管理器导入配置。

**同时变更 Schema 和业务配置时，应一起切换版本。** 运行中的 MCP 会重新读取资产类型文件，旧进程可能拒绝新增字段。开发和测试使用独立工作树。部署前保存或放弃活动的编辑会话，停止 Studio MCP，切换整套代码与配置后再启动，用 `studio_project_list` 核对 `errors` 和工程清单。

### 管理接入点和 API Key

**Endpoint、Service、Credential 和工程绑定统一通过 Studio 自己的 MCP API 管理。** Agent 用 `studio_service_list` 查询，用 `studio_service_manage` 登记配置及凭证引用，用 `studio_service_bind` 绑定工程。字段见 [MCP 服务配置协议](docs/service-configuration.md)。所有获准客户端共用管理员 `owner`，仅向可信管理员开放。

录入或更换 API Key 时，Agent 调用 `studio_workbench_open`，参数只含凭证和接入点 ID。例如已配置 fal 队列的工程可以传 `{"credential_form":{"credential":"fal-queue","endpoint":"fal-queue"}}`。用户核对 HTTPS 地址后直接在 Studio MCP App 表单输入。也可以从工作台首页进入「凭证管理」。

密钥明文不进入聊天或模型参数。工作台在客户端加密后通过 MCP 提交，Studio 在运行 MCP 的机器上用 Windows DPAPI 加密保存。环境变量型凭证也在该表单核对当前值，只保存引用和地址授权。宿主必须支持安全的 Web Crypto 环境。不要把密钥写入命令、普通配置、项目文件或 URL。

云端镜头生成使用[单次运行绑定](docs/cloud-video.md)。预检、授权、上传排队与下载分开执行。每个请求独立核对输入、预算与服务，项目已有 H3 绑定保持不变。

### 网络访问白名单

在 `studio.local.json` 的 `studioListeners` 中维护白名单。左侧是台式机监听地址，右侧是允许从该入口连接的客户端 IPv4 地址或 CIDR 网段。默认包含 `127.0.0.1`，无需填写。省略此配置或设为 `{}` 时仅允许本机访问。

```json
{
  "studioListeners": {
    "192.168.1.10": ["192.168.1.0/24"],
    "100.100.10.20": ["100.100.10.21", "100.100.10.22"]
  }
}
```

示例允许整个物理局域网和两台指定的 Tailscale 设备。按实际地址配置，删除某行或清空对应数组即可关闭该远程入口。兼容旧版单个字符串。修改后运行 `./Studio.ps1 restart`。启动时所有启用的监听地址均须可用，Windows 防火墙也需要允许对应入站连接。

**白名单内的设备可以写入项目并运行 Blender 脚本。** 仅填写可信来源，避免将端口公开到互联网。客户端使用 `codex mcp add studio --url http://<台式机地址>:14659/mcp`。

在 Codex 中调用 `studio` → `studio_workbench_open` 打开项目工作台（留空显示项目列表，或传入项目标识直达）。不要启动已退役的独立网页或旧版 v1/v2 服务。

## 项目创建、任务与发布

根目录配置项只包含 `path`、`default`（对应 `pipelines/` 中的流程 ID）。各根目录之间的项目目录名须唯一；旧目录前缀不是项目 ID 的一部分。由 Agent 给 `studio_project_init` 的 `root` 传入项目目录清单提供的根目录键。新任务由 Agent 通过 `studio_task_create` 创建，候选文件、验收证据和发布快照按[正式目录规则](DIRECTORY.md)登记；工具仓库不提交本机项目媒体。

## 专业工种协同

故事创作、编剧、美术风格、角色设计、场景设计、分镜（含 3D 预演）作为核心工种，均可独立接单、并行工作并双向迭代。

## 标准制作流程

| 制作方式 | 交付物 | 下游用途 |
| --- | --- | --- |
| 文生图 | 角色、场景和美术风格设定 | 为分镜和视频生成提供统一的视觉参考。 |
| 文生图 | 分镜参考帧 | 按镜头生成首帧或关键帧，交给视频生成模型。 |
| 文生白模 | 白模视频 | 根据文字镜头需求搭建白模、设置动作和运镜，再渲染视频，供空间和运动审阅或下游参考。 |
| 图生视频 | 剪辑片段 | 依据分镜参考帧生成独立镜头。工作流需要运动参考时引用白模视频。经采用的片段归入「镜头素材」。 |
| 剪辑 | 剪辑成品 | 组接已采用的镜头素材和音轨，交付剪辑时间线、可恢复工程及成片。 |

## CapCut 桌面剪辑

使用本机 CapCut 国际版和 `capcut_local` stdio MCP 操作本地草稿，不使用 CapCut Web 或云端草稿。服务代码及上游说明位于 `platform/capcut-local/`；本机草稿目录为 `D:/CapCut Drafts`。调用前确认草稿版本和锁定状态，先备份，关闭目标草稿后再写入，并在桌面版重新打开验证。文字等素材可能需要已有草稿模板；MCP 的本地列表可用不代表所有剪辑和导出能力已验证。

迁移已发布素材、镜头输入和本机验收，参见 [镜头素材与审核](docs/mcp-shot-sources.md)。

### 按需新增工程资产

创建任务用 `file_id` 指定登记的可编辑源，用 `input_task_ids` 选择上游发布版本，见[登记和任务示例](docs/pipeline.md#登记可编辑源)。先从 `studio_project_get` 的 `assetTypes[]` 选择类型，检查 `sourceFiles[]` 是否已有所需文件。首次在工程 `Source/` 下创建原生文件后，调用 `studio_source_register(project, asset_type_id, file_id, path)`。每个文件使用工程内唯一、稳定的 ID 和相对路径。沿用原登记修改，进度和发布版本按类型与可选文件独立汇总。

远程 Agent 可通过 `studio_task_read_source` 读取任务绑定的注册源，共享源仍与任务版本一致时，用 `studio_task_update_source` 携带旧摘要原位修订。源文件、交付候选和证据共用 `upload_chunk` 分块上传，见[远程文件上传和修订](docs/pipeline.md#远程文件上传和修订)。

登记时，MCP 仅对通过校验且尚未跟踪的指定源文件执行 `git add -f -- <path>`，即使该文件被忽略也会暂存。已跟踪文件的暂存内容保持不变。提交版本时将登记信息所在的 `project.json` 与资产修改一并提交。任务通过 `studio_task_link_native_source` 关联同类型登记文件。旧工程可按需登记原路径，历史快照保持原样。任务内的候选文件、证据与输出沿用原有归档流程。
