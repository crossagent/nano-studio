> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# Pipeline 结构与验收

资产与检查点如何划分、工具操作范围如何限定，见[协议设计总纲](protocol-design-v8.md)。

在 MCP App 用 `studio_workbench_open` 进入项目。打开「交付标准」查阅工程实例和验收规则。打开「进度」查看当前工程的核验和发布状态。展开 UE 数字人下的「服装」，可看到目标、前置条件、检查项、待核验事实和各登记文件的核验状态。节点可直接查看相关任务和产物。新建、核验和发布由 Agent 通过 MCP 工具执行，人工终审仍遵循原有规则。无项目时用 `studio_pipeline_get(pipeline="metahuman")` 查阅含可选交付的完整模板。

## Agent 修改交付标准

可以先在工程内验证制作方案，无须先改共享模板。流程跑通后，如需让新工程复用这套经验，可直接取 `project.json` 中的 `pipeline` 完整对象作为下方第 2 步的 `template`。回填前核对项目专用设置，例如联调时临时改为 Agent 的人工终审。任务、文件登记和服务绑定留在工程内。

1. 用 `studio_pipeline_get(pipeline="metahuman", source=true)` 读取原始模板。默认查询返回的 `targets`、`types` 和资产契约等派生字段不能写回。
2. 修改目标、检查项、待核验事实或交付定义。将完整对象作为 `template` 调用 `studio_pipeline_update(pipeline="metahuman", template=...)`。模板名必须与已有文件及 `pipelineId` 一致。
3. 默认查询可复核编译结果。已有工程刷新后仍使用各自的实例。

写入前按 [当前 Pipeline Schema](../mcp/Schema/pipeline.py) 校验结构、依赖关系和契约引用，通过后原子替换共享模板。仅影响以后基于此模板创建的新工程。并发更新以后一次写入为准。保存时不读取工程，不检查历史兼容性，不改写任务或发布结果。服务启动与 `studio_project_list` 会检查工程和模板。查看 `errors` 中的文件、工程及字段路径，迁移后重新检查。

## 视频与数字人模板 V8

工程创建时复制完整模板，包含方法库和验收视图定义。仅在用户明确要求对齐指定工程时才迁移工程。跨版本时同时检查任务版本、目标 ID、依赖和既有证据，不直接覆盖有历史任务的工程清单。

- `checkpointId` 是全局稳定身份。目标文字保存在 `goal.description`，直接前置通过 `goal.prerequisiteCheckpointIds` 指定。交付的前置仍由该交付自身声明。
- `workEnvironment.sourceFile.types` 声明可编辑源类型；Task 才选择实际文件和固定版本。制作与验收分别用 `workEnvironment.resource`、`validation.resource` 描述可选资源要求。需求不是租约，不推导定价、调度或自动分配。
- `validation.criteria` 列出可核验的事实、判断方式和审核权限。检查点不指定 Service 或工具，不存在独立的 Validation Environment。Plan 级 Skill 与 View 以检查点及检查项限定适用范围，可操作能力仍由 Service 和资产授权共同限定。
- 执行前读取任务返回的 `checkpoints`。未通过时按检查 ID 和 `when` 选择修正方法，记录操作和参数，复验对应检查。嘴部偏差先核对描线与投影，再尝试 Custom Key Points，保留对照。方法不自动执行。
- 任务接口沿用 `target_goal_ids`，传入 Checkpoint ID。任务可以重复关联同一 Checkpoint，在任务中记录实际输入、操作、候选和验收，不增加 Attempt。编译时为工作台和任务生成 goals、checks 和交付图，仅原始模板用于回写。

### 检查点预览协议

Plan 在 View 的适用范围内关联 Checkpoint 和检查项。制作视图投影可读取授权的制作源；验证视图投影只接受已提交交付及 Evidence。两者可以共享同一视图说明，但不会互相回退，验收不保留制作预览绑定。任务查询返回实际可用的预览。

若同一检查点有多个可执行视图，调用方必须指定 `view_id`。两个工具的预览选项只能放在 `params` 对象中。省略该对象表示使用声明的默认值。工具注册时从已安装的能力定义生成固定 JSON Schema，`tools/list` 声明字段、类型和取值范围，拒绝额外字段。每个检查点的 `studio_task_get.previews[].paramsSchema` 进一步限定可用选项。自由预览还须符合所选源的 `paramsSchema`。

**旧调用方须升级**。将顶层 `angle` 和 `candidate` 移入 `params`，将 `camera_frame`、`skin_mode` 改为 `params.cameraFrame`、`params.skinMode`。旧字段、顶层选项、字符串化的 JSON 和未经声明的值都会报错。以下是一个已声明候选和显示模式的实时检查请求。

```json
{
  "project": "demo",
  "task_id": "T-0123456789abcdef",
  "view_id": "body_compare",
  "params": {"angle": 90, "candidate": "A", "cameraFrame": "body", "skinMode": "clay"}
}
```

- **实时源**。`studio_editable_preview` 使用 `project, task_id, checkpoint_id, view_id`。View 的 `sourceType` 必须属于当前目标。通常读取任务唯一登记源，也可以为没有登记源的任务在 View 中固定 `source: "Source/story.md"`。业务可用 `options` 对协议参数逐项限定可选值，默认值须在列表内。自由预览使用 `project, task_id, source_type, source, params`，不能与 View 选择混用。
- **UE 专业检查**。Auto Solve 通过 `referenceFileId` 指定同一 UE 工程中的登记参考头模。Creator Body 的 `bodyReview` 限定 `params.cameraFrame` 和 `params.skinMode`。可从任务的 `candidatesByType.ue_project` 选择 `params.candidate`。索引 `Work/editableCandidates.json` 保存如 `{"A":"Work/Study/Content/A/MHC.uasset"}` 的映射。每个候选使用任务内独立 UE 工程的 Content 目录。
- **文件与留证**。`studio_artifact_preview` 接受 `project, task_id, path`。制作中读取任务的 `Evidence/` 或 `Output/`。改用 `checkpoint_id, view_id` 时，`artifactPreview.layout` 选择证据读取方式。`file` 从 `Evidence/` 或其下指定的 `evidenceFolder` 读取固定文件名，支持 Markdown、TXT、PNG、JPEG、WebP、MP4、WAV 和 MP3。音视频用返回的 token 调用 `studio_preview_media_read` 分块读取。双图使用 `compareFilename` 指定第二张图。
- **历史回看**。从 `studio_task_get.validationHistory` 选择历史验收的 `id`，或使用当前 `validation.id`。将其作为 `validation_id` 传给 `studio_artifact_preview`。服务按 `viewSnapshot` 解析当时的视图和 Git 文件。历史记录没有视图快照时，直接指定其中的 `path`。证据缺失时不触发实时渲染。
- **原生留证**。`fit_pair` 从 `Evidence/<evidenceFolder>/result.json` 确认角度和姿态，读取对应 `frames/frame_NNNN.png`。身体对照使用 `body_compare`。
- 身体对照制作时在 `Evidence/<evidenceFolder>/index.json` 写入有序候选名数组，首项为默认展示项。候选名使用 1 至 64 位英文字母、数字、下划线或短横线。每个同名子目录保存 Creator 的 `measurements.json`（参数名映射到 actual、pinned、target）、原生服务返回的 `<角度>.webp` 和对应 `<角度>.json`（params、telemetry）。以 `candidate` 从返回的 `candidates` 选择留证。同机位对照分别读取两项，工作台可调叠图透明度。叠图仅比较画面轮廓，不代表世界坐标或绝对尺寸。

[Video 模板](../pipelines/video/pipeline.json)的四个示例可直接用于新建工程。约定的留证文件可以用 `studio_task_attach_evidence` 写入，缺少文件时视图报告缺失。文件名供预览定位，验收条件仍按检查项和交付契约判断。对验收后才导出的文件，在终审前用 `path` 读取当前候选。终审通过后用 `validation_id` 回看对应版本。

| View | 实时预览的登记源 | 任务留证 |
| --- | --- | --- |
| `outline` | Markdown 文稿 | `Evidence/outline.md` |
| `character` | 角色设定图 | `Evidence/character.png` 与 `Evidence/reference.png` |
| `voice` | 仅留证 | `Evidence/voice.wav` |
| `edit` | 剪辑源中的 MP4 原片 | `Evidence/edit.mp4` |

#### 独立审核文件和严格留证

同一个 View 可用 `editablePreview.reviewFile` 指定任务内的 `Work/Review/<文件名>`。审核文件只能使用当前 Pipeline 已声明并绑定服务的源类型。它供指定 View 预览，不授予该资产新的生产权限，也不会作为第二份注册源提交。工作文件随主源同步更新。独立审核文件不能和 `source`、候选、拟合参考或身体检查组合。媒体协议的 `playOriginal=true` 直接回放原始 MP4，界面显示「回放当前实录」。

按需在 `artifactPreview` 设置 `requiredOnPass=true`。核验通过前，服务按 View 的已声明机位从本次 Git 快照逐项读取默认留证。缺文件、文件不可读或专业读帧器校验失败时中止。单张三视图的留证必须与核验源字节一致。此项校验不代替人工对内容和版本的确认。既有历史验收使用各自的冻结配置。人工确认三视图时记录对应 EditView 源图的 Git 对象 ID。若换图，即使重新预览并更新留证，也须重新人工确认。

UE 可选严格预览参数如下。

- `requireCreator` 要求指定 MetaHumanCharacter 的原生编辑器视口。用于身体留证时校验 `capturePath`。
- `reviewCapture` 读取 UE 专用标记关卡中同名且唯一的原生 SceneCapture2D。标记、可见图层、画幅和机位由当前关卡提供。只适用于求解前的描线与双头配对，不用于角色静帧。
- `requireSequence` 使用已登记的 `.umap`、关卡灯光、唯一角色和有效 Level Sequence。PIE 中按实际播放器定位，帧率须匹配。缺失时不得调用预设动作或转台。视频可另设 `requireAudio` 要求可读取的序列原声音源。音轨起点、剪辑和播放范围仍需人工复核。

### 登记可编辑源

在工程 `Source/` 下维护原生文件。使用 `studio_source_register(project, asset_type_id, file_id, path)` 登记实际文件。可在 `studio_project_get.sourceFiles` 查询记录。已有登记沿用同一 `fileId` 与路径。在 `studio_task_create` 中传 `file_id` 选择起点，MCP 创建任务时固定 Git 版本。

同类型已有登记文件时，新任务必须明确选择一个。尚无登记文件时可以从空任务开始，首次验收前可用 `studio_task_link_native_source` 关联已登记的源并固定版本。绑定后不能追加任务源副本。显式修改用 `studio_task_update_source`。原生预览使用该任务的源引用，如 `native:Source/...`。实际 Workspace 由 Service 和 Adapter 准备。

### 视频任务的实际输入

V8 的检查点关系表达质量依赖。任务创建时可另传有序的 `input_task_ids` 选择本项目已发布的具体版本，包含跨类型输入或同类不同文件。以一个镜头为例，先登记实际存在的工程源，再分别调用以下工具。示例中的上游任务 ID 要替换为实际发布记录。

1. `studio_source_register`

   ```json
   {"project":"demo","asset_type_id":"shot","file_id":"shot-010","path":"Source/shot-010.draft"}
   ```

2. `studio_task_create`

   ```json
   {
     "project":"demo",
     "target_id":"shot",
     "file_id":"shot-010",
     "input_task_ids":["T-1111111111111111","T-2222222222222222"],
     "issue":"核对白模运动、首帧与候选选段"
   }
   ```

3. 以返回的任务 ID 调用 `studio_task_pull_inputs`。核对 `prepared_inputs`，在 `Inputs/<上游任务 ID>/` 读取冻结的交付文件。重复提取只恢复相同版本。需要换版时新建任务。检查点连线不会隐式选择最新版本。
4. 交付任务选中对应交付的检查点。只核验某个状态时使用 `target_id="type:shot"` 和 `target_goal_ids=["shot_motion_ready"]`。同一资产可分别做独立核验与正式交付。

### 登记项目参考资料

调用 `studio_reference_register` 将原著、设定或其他参考文件登记到工程。必填 `project`、`reference_id` 和非空 `title`。标识以 `R-` 开头，后接 1–64 个英文字母、数字、短横线或下划线。可选 `category`、`origin` 和 `description` 用于记录分类、来源和用途。

| 文件所在位置 | 传入的参数 |
|---|---|
| 已在本工程 References 目录 | `path="References/novels/chapter-01.txt"`，按现有路径登记，不移动文件 |
| MCP 服务器本机 | `source_path="D:/Books/chapter-01.txt"`，复制到 References，可用 `target_name` 指定文件名 |
| 远程文本 | `target_name` 和 `content`，UTF-8 最多 256 KiB |
| 远程二进制或长文本 | `target_name` 和 `content_base64`，每次最多 2.75 MiB 原始字节 |

每次只选一种来源。`target_name` 只接受文件名。下面的示例从服务器本机导入一份原著。

```json
{
  "project": "film",
  "reference_id": "R-novel",
  "title": "小说原文",
  "category": "novel",
  "source_path": "D:/Books/novel.txt",
  "target_name": "novel.txt"
}
```

远程大文件按原始字节分块，每块独立编码，并附上 `upload_chunk={offset,total,sha256}`。初始偏移为 0，总长不超过 2 GiB，摘要为完整文件的小写 SHA-256。各块使用相同的参考资料字段。返回 `uploading` 时从 `next_offset` 继续。收到 `registered=true`、`path`、`size` 和 `sha256` 后才算完成。丢失最后一块的回执时可以重发该块。

重复登记同一资料不会新增记录。ID 和路径按不区分大小写查重，不能借登记改名、修改元数据或覆盖已有文件。用 `studio_project_get` 查看 `references`，用 `studio_reference_preview` 预览支持的内容。登记时不提交 Git。创建任务时传 `reference_ids=["R-novel"]` 才会为该任务锁定参考快照。

### 远程文件上传和修订

先用 `studio_task_get` 确认任务处于制作中或已退回。按目标选择工具。表中各调用均需 `project` 和 `task_id`。

| 目标 | MCP 工具 | 目标参数 |
| --- | --- | --- |
| 尚未绑定登记文件的任务源 | `studio_task_register_source` | `target_name` |
| 任务已绑定的工程注册源 | `studio_task_update_source` | `file_id` 和当前文件的 `expected_sha256` |
| 交付候选 | `studio_task_stage_output` | `asset_kind` 和 `target_name` |
| 验收证据 | `studio_task_attach_evidence` | `target_name` |

四个入口共用同一种上传方式。短文本可传 `content`（UTF-8，最多 256 KiB），所有合规文件都可以传 `content_base64`。两者只能选一个。Base64 使用标准编码，不带空白或 data URL 前缀。每次最多传 2.75 MiB 原始字节。前三类文件遵循工程声明的源类型和交付类型。证据可上传报告、静态图片、音视频或 PDF。静态 PNG、JPEG、WebP 限 1600 万像素。音频校验实际解码，视频检查首帧能否解码，原生工程文件仍需使用相应制作工具和检查点验收。

大文件按以下步骤传输，音频、视频和原生工程沿用同一套字段。

1. 计算完整文件的字节数 `total`（上限 2 GiB）和小写十六进制 SHA-256。按原始字节切块，例如每块 256 KiB，每块单独做 Base64 编码。
2. 每次附 `upload_chunk={"offset":0,"total":3145728,"sha256":"<完整新文件的64位摘要>"}`，数字为示例。首块偏移为 0。覆盖已有文件时每块还要传相同的顶层 `expected_sha256`，它是旧文件的摘要。
3. 收到 `status="uploading"` 就将下一块的 `offset` 设为 `next_offset`。超时可重发相同的块。未完成的分块留在任务 `Work/.uploads/`，不参与验收。完整性校验失败后从头重传。
4. 收到 `path` 并核对 `sha256` 后才算写入成功。例如音乐用 `asset_kind="audio_track"` 和 `target_name="score.wav"`，镜头视频用 `asset_kind="video_clip"` 和 `target_name="shot.mp4"`。后续照常检查、验收和终审。

### Task 协议字段

持久化协议以 [TaskBinding](../mcp/Schema/project.py) 为准。工程清单的 `tasks[]` 按创建时间从新到旧排列。下表区分任务事实和查询时计算的内容。

| 职责 | 保存的任务字段 | 约束 |
|---|---|---|
| 身份与状态 | `id`、`issue`、`state`、`record_updated_utc`、`updated_at` | 任务 ID、制作说明、流转状态与更新时间 |
| 所属流程和类型 | `pipeline`、`pipelineVersion`、`assetTypeId` | 从所选目标解析类型和检查点 |
| 目标与交付 | `targetGoalIds`、`extraGoalIds`、`deliverableId` | 独立核验没有交付 ID。交付任务可以附加检查点 |
| 可编辑源 | `fileId`、`gitCommit` | 成对出现，分别指向登记文件、绑定时的 Git 提交。路径和原生工程信息由 `sourceFiles[]` 解析 |
| 上游与参考 | `input_task_ids`、`inputs`、`prepared_inputs`、`reference_inputs` | 选定的发布任务、输入映射、已提取的输入和参考快照 |
| 检查和验收 | `checkResults`、`files`、`validation`、`validation_history` | 自动检查、冻结文件、当次结论和历次验收。文件版本保存在各自的 `gitCommit` 中 |
| 终审与发布 | `reviews`、`review_note`、`version` | 通过、退回、发布事件及交付序号。`version` 与 Git 提交分开计量 |

`studio_task_create` 接收 `target_id`、`issue` 和相应的可选参数。MCP 解析目标并保存类型与检查点。当前协议还保留 `requiredDeliverableIds=[]` 和 `inputMode=null`，实际输入通过 `input_task_ids` 选择。存量工程可以保留迁移来源、原生成员和旧修订日志。没有登记源的新建任务允许先使用任务内的 `Source/`，此时没有可固定的 `fileId`。

`studio_task_get` 返回的 `step`、`editableSources`、`editableResources`、`checkpoints`、`criteria`、`previews`、候选列表和可用操作来自查询。目录中的工作产物归任务。Service 和 Adapter 负责 Workspace、Endpoint 选择、Run、Session 和本机工作副本。

#### 登记源的版本

1. 创建任务用 `file_id` 选择已登记的 `fileId`。MCP 读取工作文件的实际字节，忽略暂存版本与行尾转换。空任务首次调用 `studio_task_link_native_source` 时执行同样的固定操作，重复绑定不换版。
2. `editableSources[]` 里的 `gitCommit` 与任务顶层的 `gitCommit` 一样，始终表示创建或绑定时的基线。相同路径和内容可共享提交。Git 通过 `refs/studio/sources/` 保留基线。找不到固定版本时报错。
3. 任务读源、使用登记源执行、预览与验收都从这份内容开始。若本任务已经显式修订，使用本任务在 `refs/studio/edits/<任务ID>` 下的最新提交。查询实际版本用 `studio_task_read_source`。选择候选通过各自的服务契约完成，不会推进登记源版本。
4. 只固定入口文件。Blender 的外链、UE 的其他包和执行环境沿用工具自身的解析方式。UE 的共享包与任务版本不同时，直接预览会报告冲突，可以使用 Creator 会话读帧或预览已保存的候选。

#### 远程修改已注册的 Source

1. 若 `studio_task_get` 返回 `fileId`，使用它的 `readSource.tool` 和 `readSource.arguments`，或直接调用 `studio_task_read_source(project, task_id, file_id)`。默认只返回元数据，保存返回的 `sha256`。已发布的任务需先用同一 `file_id` 创建新任务。
2. 要取完整内容，首次传 `offset=0`。每次将返回的 `content_base64` 解码后按顺序拼接，再用 `offset=next_offset` 和 `expected_sha256=旧摘要` 续读。每块最多 256 KiB，直到 `next_offset` 为空。
3. 用 `studio_task_update_source` 上传修改后的完整文件。以下为替换大纲的参数示意，任务 ID 和摘要需换成实际值。

   ```json
   {
     "project": "demo",
     "task_id": "T-1111111111111111",
     "file_id": "outline-main",
     "expected_sha256": "<read_source 返回的旧摘要>",
     "content": "# 第一幕\n修改后的大纲正文"
   }
   ```

4. 只有共享文件仍与任务工作版本一致时可以原位更新。相同内容重试返回 `changed=false`。更新成功后 Git 记录修订，清除本任务的检查结果，其他任务继续使用自己的版本。若共享文件已被其他人改写，请另存候选，或从当前共享版本新建任务。写入不改变用户分支或暂存区，也不重做 Output。

### 镜头生成服务的作用域

项目默认 H3 继续使用原有参数。需要云端生成单个镜头时，在 `generate_video` 的 `runChoices` 中选择服务并按[云视频执行协议](cloud-video.md)预检和单次授权。两条路径没有自动回退。云端提交的图片是参考图，首帧一致性仍由镜头任务复核。

### H3 诊断

使用 `studio_service_dispatch(project=工程标识, key="generate_video", inputs=...)`。以下示例中的任务 ID 和路径换成真实值。宽高分别为 32 的倍数，帧数满足 17n+5。

#### 先检查依赖

用 `studio_task_pull_inputs` 提取已选择的发布产物，再传以下 `inputs`。预检不上传文件、不创建运行、不排队。

```json
{
  "task_id": "T-0000000000000001",
  "video": "Inputs/T-0000000000000002/video_clip/previs.mp4",
  "first_frame": "Inputs/T-0000000000000003/image_single/first.png",
  "preflight": true,
  "width": 608,
  "height": 256,
  "frames": 73
}
```

检查选定上游的发布状态、输入锁定记录和 Git 快照。直接输入副本须与快照一致。[镜头授权](../pipelines/video/asset-types/shot.json)中的 `inputRoles` 指定发布白模取自 previs，首帧取自 key。沿实际依赖递归检查历史输出，发现空文件、解码失败的图像、全透明或纯色图、跨资产类型复用同一图像字节时，查看 `blocked` 返回的 `dependencies.problems` 并修正上游。未锁定、篡改、路径错误和媒体损坏会直接报错。不要改写历史快照。

`ready` 提供实际媒体尺寸、视频帧数、帧率、SHA-256 和依赖清单。白模须能全程解码且有画面变化。使用任务内 Work 文件或固定参考时会给出来源警告，不能当作已发布的交付。检查无法证明内容与镜头语义一致，仍需核对画面、运动和时序。

#### 提交一次，断线后按 ID 恢复

移除 `preflight`，加入 `prompt` 和新生成的 `request_id`（32 位小写十六进制，建议 UUID 去掉连字符）。提交前保存这个值，同一任务内它也是 `run_id`。提交会重复执行素材检查。同一 ID 和参数的并发或重复请求只认一个运行目录，修改参数须用新 ID。服务在发送生成请求前保存 ComfyUI 的 UUID，避免丢失回执后盲目重投。

- 仅传 `{"task_id":"T-0000000000000001"}` 列出本任务本地运行，按创建时间倒序。不访问 ComfyUI。没有保存 ID 时先查这里。
- 传 `{"task_id":"T-0000000000000001","run_id":"原运行ID"}` 续查，成功后自动取回 MP4。即使已修改源文件或上游存在旧占位图，也能查原运行。不要把提示词或源路径再传给轮询。

| status | 含义与操作 |
|---|---|
| initializing / unsubmitted | 正在建立本地记录或上传尚未完成。先等待原调用返回，确认上传已中断且未排队后再用新请求 |
| submitted | 已取得提交回执，继续查该运行 |
| queued | 正在排队，`queuePosition` 从 1 开始，`queueLength` 为等待总数 |
| running | 已在执行。查看 `progress.step.value`、`progress.step.total` 和 `progress.lastEventUtc` |
| disconnected | 连接中断或未收到可靠回执。稍后用同一个运行 ID 重查 |
| unknown | 历史与队列均未找到。核实后端是否清空记录，勿自动重投 |
| completed | 已在本地取得候选，使用 `studio_video_candidates` 预览 |

进度来自 ComfyUI WebSocket，仅记录匹配本次 prompt 的事件。续查使用 Studio 的 `run_id`。提供者的 `prompt_id`、工作流节点和原始事件详情由 Service 在本地维护。首次连接、服务重启或模型加载时可能没有步数。`step` 表示最近报告进度的节点，不能换算为全片完成百分比。15 分钟无轮询后监听可停止，下一次查询活动运行会重新连接。队列和历史决定运行状态。

运行保存在 `Work/<run_id>/`。临时断线会自动重试一次查询或下载，不重复发送生成请求。成功和失败历史均保留在 `history.json`，下载中断后可从历史重新下载，不依赖后端仍保留历史记录，但远端输出文件须仍可访问。执行失败时查看错误中的节点、异常类型与摘要。

### 视频模板的验收

白模分成工程机位和运动遮挡两个检查点，镜头分成选段规格和运动可信度，剪辑分成画面衔接和整场声画。每个检查点的 Skill 写明可以改动的范围及退回路径。操作范围由执行者遵守，服务端不会逐句检查脚本。具体工具仍由项目绑定。

交付任务在暂存实际产物后执行 `studio_task_check_run`。图像用 `inputs.image`，视频用 `inputs.video`，例如 `{"video":"Output/video_clip/shot-010.mp4"}`。独立核验可用 Evidence 中的样本。视频检查使用 PyAV 解码现成媒体，不渲染源工程。它记录尺寸、帧率、帧数、估计时长、音轨数和最长低对比度区间。检测采用 160×68 灰度缩样和标准差小于 3 的筛查条件。连续 12 帧为白模人工复核提示，设计黑场与意外遮挡须结合实际画面判断。镜头计划时长、表演、剪接和声音仍需单独核对。

用 `studio_task_check_get` 查询结果。白模遮挡、镜头运动、整场声音和成片交付各有一项制作期人工检查。完成本地人工记录后再验收。验收会核对已测量的实际交付文件摘要，文件发生变化需复测。Validation 仅填写当前清单中未由代码或本地人工记录的项。成片另需人工终审。

### 生产核验和 Agent 联调

全程由 Agent 运行的联调使用独立工程、独立 Git 仓库和独立的输入副本。只在测试工程实例中将指定人工的主观项和交付终审改为 `agent`，保留自动检查、核验、审核和发布步骤。用 `studio_project_get` 确认工程名和实例规则。共享模板、正式工程及历史验收仍使用各自的原规则。测试结果只证明工具流程可执行，不得当作生产质量结论。

- 制作期遇到人工必检项时，`studio_task_check_get` 的 `humanHandoff` 列出待处理的检查 ID 和本机命令参数。交给操作员确认后再验收，Agent 不代填。已有验收未覆盖当前标准时，`historyNote` 提醒复验。
- V8 视频主观核验允许多项引用同一份报告，但每项通过理由应写出该项实际观察。若理由和证据内容集合同时重复，系统拒绝本次核验。此规则只能发现机械重复，无法判定描述本身是否真实。
- `audio_track` 在核验候选、终审和发布时检查冻结文件的真实内容。仅接受可解码、有采样的单音轨 WAV、FLAC 或 MP3，拒绝把视频改名成音频。此项属于文件校验，不需要调用额外的检查工具。台词、节奏、声画同步和素材用途仍由听审判断。

## V8 自动检查与主观检查

一个 Checkpoint 共用一份 `validation.criteria`。每项定义 `checkId`、`criteria`，可用 `facts` 描述需要核实的事实或观察要点。Skill 与 View 通过检查项 ID 关联。具体文件、截图或测量数据由本次任务记录。未指定 `mode` 时由核验者填写结论。

| 字段 | 约定 |
| --- | --- |
| `mode: automatic` | 必须给出 `validator`。检查器读取制作数据，服务端按全部断言判定。 |
| `mode: subjective` | 默认由 Agent 记录看图或查阅记录的结论。指定 `reviewer: human` 时由操作员在制作期运行 `.venv/Scripts/python.exe mcp/review_local.py <项目> <任务> check`，与交付终审分开。 |
| `severity` | 默认 `blocking`，影响通过结论。`warning` 只提示。每个检查点至少有一项必检。 |
| `validator` | `validatorId` 引用工程 `validators` 目录。v1 支持数值断言 `eq`、`gte`、`lte`。注册表限定可用指标和执行程序。模板不接受脚本或命令路径。 |

烘焙时在任务目录准备 Blender 工作场景和实际底色图。场景内保留已应用变换和修改器的独立网格。源头为带妆原头，目标仅含 MetaHuman 皮肤，基准为按相同步骤分离、保留原 UV 的独立副本。原始工程引用沿用登记路径。本检查不重做资产登记、快照或版本管理。

调用 `studio_task_check_run`，参数示例如下。省略 `check_ids` 执行全部自动项，需要复查时可指定检查 ID 数组。

```json
{
  "project": "Tripo",
  "task_id": "<实际任务 ID>",
  "inputs": {
    "scene": "Work/bake.blend",
    "source": "SourceHead",
    "target": "TargetSkin",
    "reference": "BaselineSkin",
    "image": "Source/BaseColor.png"
  }
}
```

| 检查器 | 数据和限制 |
| --- | --- |
| `mesh_transform` | 世界矩阵元素最大绝对差，平移按 Blender 场景内部单位。形状偏差另看原生叠图。 |
| `mesh_uv` | 要求目标和基准共享面、顶点顺序，比较活动 UV 每个面角的最大坐标距离。 |
| `image_spec` | 解码任务内图像，测量宽、高、通道数和 RGB/RGBA 模式。色彩空间与实际烘焙设置查阅原始记录。 |
| `projection_coverage` | 读场景的挤出量和最远射线距离，从目标每个三角面中心沿反法线采样。输出未命中数量及前 20 个面号与世界坐标。99.9% 是诊断提示线，不能用作像素覆盖率。暂不支持自定义笼。 |

通过 `studio_task_check_get` 读取任务的 `results`。未检查为 `pending`，已测量为 `passed` 或 `failed`，运行异常为 `error`，标准变化为 `stale`。报告在 `Evidence/Checks/<runId>/`。直接在制作软件中更改工作文件后应主动重跑受影响项。

验收使用已有的测量和本机人工记录，不重新运行检查器。自动项和指定本机人工的必检项须先通过才能给出通过结论。调用 `studio_task_validate` 时，在 `results` 中只填写其余检查项，无剩余项则传 `{}`。不可手填覆盖测量或本机人工结果。

## 工程实例

创建工程统一使用现有 MCP 工具 `studio_project_init(name, template, root, enabled, description)`。其中 `root` 使用 `studio_project_list` 返回的根目录键，`enabled` 和 `description` 可省略。

创建成功时工程目录只有 `.git/` 和 `project.json`。工程按以下字段组织。

| 字段 | 内容 |
| --- | --- |
| `pipeline` | 初始化时校验过的完整模板原文，包含资产类型、目标、依赖、检查项和交付要求 |
| `enabled`、`services` | 可选交付和服务绑定 |
| `references` | 参考资料清单，文件路径相对工程根目录 |
| `tasks` | 按创建时间从新到旧排列，包含输入、逐次验收结果、终审和发布记录 |
| `invalidations` | 按类型和可选文件记录的检查失效事件 |
| `sourceFiles` | 登记的可编辑源，首次登记时创建 |

初始参考、任务、失效记录为空。通过 `studio_project_get` 读取工程时即可生成目标与交付图。无须创建占位任务或单独保存进度。任务文件按需放到 `Tasks/<任务 ID>/`，验收版本的文件保存在项目 Git 的 `studio-versions` 分支。迁移、备份及跨机同步需要包含该分支及当前工程清单。预览按任务及相对路径定位，调用方无需计算文件摘要。媒体检查记录使用 Git 在验收时已生成的 blob 标识判断被测输出是否改动，不额外读回或重跑检查。

旧工程按项目逐个迁移。先运行 `.venv/Scripts/python.exe mcp/migrate_git_history.py prepare <工程目录> <同盘工程外的新备份目录>`，准备阶段写入本地版本分支并逐文件核对，保留原工作树。检查 `report.json` 后用相同路径运行 `install`。安装只切换该工程，原目录移至备份下的 `retired`。旧文件已被 Git 跟踪时，安装会在当前工程分支生成迁移提交。存在旧文件或清单的暂存改动时安装会停止。未切换工程保留旧记录，迁移前暂停写入和旧版本预览。

工程内标准由 Agent 直接编辑 `project.json` 的 `pipeline` 字段，不提供专用接口。保留其他字段，避免与正在执行的任务写入并发。工程读取时只编译自身实例，根据实例的 `pipelineId` 解析 [业务目录](../pipelines/README.md) 及显式共享引用。旧工程应先将分散的元数据显式合并，保留任务 ID、锁定输入、时间与审核历史。

## 工程进度

进度按 `assetTypeId` 和可选的 `fileId` 汇总。已登记的文件即使尚无任务也会列出。未绑定文件的任务在所属类型下单列。只有类型声明时不生成占位记录。图中箭头连接前置与后续检查点，交付要求位于末端。选择节点可查看依赖、核验证据与发布版本。已发布版本保留历史交付事实，新增检查或复核可能使当前目标仍未通过。

后续如需显示工程完成率，先明确计划交付范围、可选目标和未登记文件的计入规则。当前不将目标通过比例作为工程完成率。

## 从哪里开始看

| 层次 | 定义与职责 | 实例 |
| --- | --- | --- |
| [资产类型](../pipelines/metahuman/asset-types/character.json) | `assetTypeId` 定义可编辑资产。列出允许的原生资源适配器、物理组件和导出能力 | `character` 包含头部网格、身体网格、面部绑定、面部材质、毛发和服装 |
| [资源适配器](../pipelines/metahuman/editable/ue_project.json) | `adapterId` 引用文件格式、操作槽、必填的预览槽（通过 `previewTypeId` 引用预览协议）。提供者在项目中绑定 | `ue_project` |
| [预览协议](../mcp/Schema/previews/shared/viewport_3d_preview.json) | `previewTypeId` 定义预览输入参数 Schema 与返回载荷类型，不含前端组件名；UI 在 `mcp/ui/previews/bindings.json` 单独映射 | `image_preview`、`viewport_3d_preview` |
| [Pipeline](../pipelines/metahuman/pipeline.json) | `assetTypes[]` 直接引用资产类型。在类型或组件中定义 checkpoints | 服装贴合属于服装组件，整体组装质量属于资产 |
| 交付要求 | `deliverables[]` 选择必要目标、导出能力和终审人 | 同一数字人可交付角色包、表演序列及可选的独立程序 |
| [产物契约](../pipelines/metahuman/artifacts/) | `artifactTypeId` 约束导出文件格式、数量、组合 | `ue_asset_bundle` |
| [检查点](../mcp/domain/checkpoints/) | `checkpointId` 标识可独立核验的质量状态，关联前置检查点、Checklist、Skill 和 View | 可以只复核角色面部材质 |
| [检查点进度](../mcp/domain/checkpoints/progress.py) | 按类型和可选文件汇集检查结果、目标状态和发布版本 | 两个角色包可分别核验、发布 |
| [任务](../mcp/application/tasks/lifecycle.py) | 记录实际投入、操作结果和证据，冻结输入版本 | 一个任务可以核验多个组件，也可以交付一个结果 |

组件依据工艺和底层数据划分。组件没有单独的执行顺序或指定 Operator。原始参考照片登记在项目 References，创建任务时通过 `reference_ids` 显式选择。V8 声明制作源类型，不绑定实际的输入输出文件。任务引用的文件与版本由可编辑源、原生工程和任务记录管理。工作台不会推断参考照片是否已经选好。

## 前置检查点与有向无环图

以下是 MetaHuman 模板的检查点图。箭头从前置目标指向依赖它的目标。

```mermaid
graph LR
  likeness[双版身份一致] & hairless[去毛发达标] --> shape[头部形体] & texture_quality[源贴图与 UV]
  shape --> alignment[空间对齐]
  likeness & hairless --> attachment_source[可选附件分离]
  alignment & texture_quality --> facial_trace
  facial_trace[面部特征标定] --> identity[头部形体拟合]
  identity --> dna_anchor[锁存校准快照]
  body_fit --> face_texture_bake[面部贴图UV烘焙]
  face_texture_bake --> skin[UE覆写与肤色衔接]
  dna_anchor --> head_attachment_fit[头部附件刚性绑定]
  identity --> rig[绑定可驱动并复位]
  rig --> expression[表情自然]
  identity --> groom_fit[毛发适配]
  dna_anchor --> body_fit[调整原生身体并核对比例与四肢] --> outfit_fit[服装贴合]
  rig --> appearance[外观与组装质量达标]
  skin --> appearance
  groom_fit --> appearance
  outfit_fit --> appearance
  expression --> performance[连续表演自然]
  appearance --> performance
  performance --> standalone[目标平台运行正常]
```

V8 模板只维护一张检查点图。编译器检查全局 ID、缺失引用、自环和跨资产循环，返回拓扑顺序 `checkpointOrder`。进度页按直接关系画箭头，交付物只连接所属资产的检查点。点击节点可查看前置检查点、后续检查点与交付、检查项、证据及相关任务。

例如 `facial_trace` 的前置检查点是 `alignment` 和 `texture_quality`。进度页分别显示它们自己的检查结论，未开始的节点可提示等待前置条件。已有核验结果的节点保留自身结论。前置关系仅供查看，不触发任务、不改变操作权限、不使下游证据自动失效。需要复核时，由操作者明确选择要复核的检查项。审核和发布仍使用已有流程。

任务中的 `inputs` 记录文件来源。V8 的检查点连线不会自动复制文件或锁定交付版本。

## ID 与引用范围

| 字段 | 唯一性与用途 |
| --- | --- |
| `pipelineId` | 模板文件名，当前有 metahuman 和 video |
| `assetTypeId` | 资产契约文件名，每套模板中同一类型只声明一次 |
| `componentId`、`exportId` | 在资产类型内各自唯一。由模板选择需要的组件和导出能力 |
| `goalId`、`inputId`、`checkId` | 每个集合在同一类型及其组件之间共用一个命名空间。跨组件引用无需创建第二份定义 |
| `deliverableId` | 模板内唯一，作为上游输入和导出筛选的稳定标识 |
| `fileId` | 工程内唯一的登记文件 ID。路径也唯一。与类型 ID 属于不同字段，允许同名 |
| `target_id` | 创建任务时取 `targets[].id`，值是交付 ID 或 `type:<assetTypeId>` |
| `task_id`、`validation_id` | 任务的 `id` 与一次核验的 `validation.id`。每次重新核验产生新的验收 ID |

## 任务与验收

假设已在 `character` 类型下登记了 `hero-blueprint`。调用 `studio_task_create` 核验服装时可传入以下参数。

```json
{
  "project": "NativeLab",
  "target_id": "type:character",
  "file_id": "hero-blueprint",
  "target_goal_ids": ["outfit_fit"],
  "issue": "核对肩带贴合和转身时的穿插"
}
```

任务只核验选中的检查点。交付任务用 `target_id="character_bundle"` 等交付 ID，覆盖交付声明的必验目标，可用 `extra_goal_ids` 补验本资产的前置目标。检查点由资产或组件定义，交付由 `Pipeline.deliverables` 通过 `AssetType.exports` 选择产物。两类任务使用相同的核验操作。

1. 用 `studio_task_get` 读取 `criteria`、`checkResults` 和 `previews`，完成自动检查及指定本机人工的检查。对实际媒体的测量要先用 `studio_task_stage_output` 暂存候选。
2. 直接调用 `studio_task_validate(project, task_id, decision, note, results)`。每个手填项用检查 ID 作键，值包含 `outcome`、`reason`、`evidence`。如观察已写在理由中且无需附件，传 `evidence: []`。附件须引用本任务非空的 `Evidence/` 文件。总体结论必须与所有阻断项一致。
3. 一次验收同时记录适用标准、View、文件版本和判断，返回 `validation.id`。失败进入「已退回」，可修改后复验。独立核验通过即「已完成」，不需要 Output 或终审。资产的各检查点按自己的检查项更新，无须等交付发布。
4. 交付任务核验通过进入「待终审」。若核验时没有候选，可在此时导出并暂存 Output，终审将比对源文件版本。若已有候选，终审和发布只使用当时核验过的版本。文件数量、格式或内容不符时不能通过终审。
5. Agent 终审调用 `studio_task_review`，传 `validation_id`、`decision` 和 `note`。人工终审使用本机 `mcp/review_local.py`。批准后以同一个 `validation_id` 调用 `studio_task_publish`。终审退回只退回交付，需要撤销某项质量结论时显式标记失效。

例如一个单独核验 `hairless` 的任务可以传入以下参数。多项核验需一次填全所有手填项。

```json
{
  "project": "NativeLab",
  "task_id": "T-0123456789abcdef",
  "decision": "fail",
  "note": "去发复核未通过",
  "results": {
    "hairless_1": {"outcome": "fail", "reason": "右眉弓仍有残余发丝", "evidence": ["Evidence/detail.png"]}
  }
}
```

`studio_project_get` 返回 `assetTypes[]`、`sourceFiles[]` 和 `progress[]`。每条进度记录含 `assetTypeId`、可选的 `fileId` 和 `taskIds[]`。

- `studio_task_get` 的 `editableSources[]` 按可编辑源返回 `ref`、`path` 和原生文档 `nativeDocument`。多个源可以共用一个原生工程。查看时不会自动生成工作副本。
- `checkResults[checkId]` 关联最近的核验结论、证据与任务。用 `studio_check_invalidate(project, asset_type_id, check_ids, reason, file_id)` 指定复核范围。省略 `file_id` 时只影响未绑定文件的任务。过期的验收结果不能用于新发布，已有发布保留。
- `goalStatuses[goalId]` 返回 unknown、passed、failed 或 stale，并列出 `blockedByGoalIds`。模板标准变化或显式失效可使旧证据变为 stale。系统不会自动解析 Blender 或 UE 内部的组件差异，制作方需要说明受影响的检查项。
- `published[deliverableId]` 记录这个范围最近发布的任务、版本和锁定输入。采用其他输入版本要建立新任务。

新建和修订的模板、当前 Plan 只接受 V8。已存 V7 Task 与历史 Validation、Plan Git 对象不重新序列化；指定 Plan commit 总是返回原版本定义。当前 V7 工程需按下文显式迁移，不能通过改版本号代替。

## 预览接口

在本机配置中声明预览提供者，例如

```json
{
  "previewProviders": {
    "local-image": {"renderer":"image","slots":["preview_image_source"]},
    "local-text": {"renderer":"text","slots":["preview_markdown_source"]},
    "local-blender": {
      "renderer":"blender",
      "slots":["preview_blender_scene"],
      "executable":"C:/Program Files/Blender Foundation/Blender 5.1/blender.exe"
    }
  }
}
```

Agent 通过 `studio_service_bind` 分别绑定操作槽与预览槽。提供者 ID 可以相同。调用 `studio_editable_preview` 时指定项目、资产 ID、任务 ID、源类型、源文件路径和可选 `params` 对象（按 `mcp/Schema/previews/<owner>/<previewTypeId>.json` 中的 `paramsSchema` 校验，例如三维视口支持 `{"yaw": 45}`）。工作副本用 `Source/文件`，登记的原生源用 `native:Source/文件`。只读预览返回协议标识、载荷类型、本次源摘要及画面或文本，不会自动进入 Evidence 或改变审核状态。工作台支持内嵌预览和独立 Preview View。UE 角色使用 `metahuman/ue_character_preview`，Blender 视口使用 `shared/viewport_3d_preview`。

### 头模对齐预览

外部模型的 alignment 任务默认选择 head_alignment。Blender 工程以米为单位，保留两个可渲染网格，包括外部头模和 UE 默认参考头（名称以 _LOD0 结尾，33,845 顶点）。参考头内部零件可预设透明材质 Hidden internal parts。模板在临时进程里统一正交机位、法线照明和橙蓝材质，不移动网格，也不保存源文件。模型位置偏离标准空间时可能出画，应检查源坐标。前端显示世界 Pivot 和缩放；零点和单位缩放不能替代视觉验收。其他拓扑需单独核实参考规格。通用灰模模式使用 yaw，工程相机模式保留活动相机和工程材质。



## V7 → V8：明确迁移当前 Plan

在独立副本上预演，确认结果后停写。默认命令不改工程；只有指定此前不存在、位于工程之外的备份目录才会改动：

```powershell
.venv/Scripts/python.exe -B mcp/migrate_checkpoints.py D:/Copies/Demo
.venv/Scripts/python.exe -B mcp/migrate_checkpoints.py D:/Copies/Demo --backup D:/Backups/Demo-before-v8
```

迁移从该业务已部署的原生资产契约取得源类型，不为旧工程猜测新授权。自定义注册表必须使用对应版本；若使用 `--catalog`，提供 `{pipelineId:{assetTypeId:[sourceType,...]}}`，未知引用应阻止迁移。保持原有工程 Service 绑定与资产操作许可。共享 Skill/View 的 `uses` 声明作用的检查点与检查项；`position` 保留每个旧检查点中的指导、视图顺序。Skill 不调度工具，View 不授予编辑权限。新提交的 ViewSnapshot 只留验收证据视图，已有历史原样读取。

V8 当前 Plan 产生新 revision；旧 Plan Git、Task、人工终审、证据和发布记录不重写。重复迁移 V8 是只读空操作。迁移命令不是部署工具；备份除了清单，还应覆盖原私有 Git refs 和对象，以便恢复。多工程应用分工程写入，失败后核对每个工程的实际 revision，再决定回滚。非当前 V7 的记录先使用对应的显式历史迁移路径；禁止直接改版本号。

## 历史：显式升级到 V7

先更新调用方和共享模板，在停写期间预检。V7 服务拒绝旧字段、旧目标 ID 和旧版本。正常启动和查询不会改写工程。

| V6 | V7 |
| --- | --- |
| `pipeline.assets[]` | `pipeline.assetTypes[]`，只引用类型和配置检查点 |
| `assetFiles[]`、`studio_asset_register` | `sourceFiles[]`、`studio_source_register` |
| Task 的 `assetId`、创建参数 `asset_id` | 删除实例标识，创建时用 `file_id` 选登记源，保留 `assetTypeId` |
| `asset:<assetTypeId>` | `type:<assetTypeId>`，交付 ID 不变 |
| `assets[].instances` | `progress[]`，按类型和可选文件汇总 |
| `studio_asset_invalidate` | `studio_check_invalidate`，明确传入类型和可选文件 |
| `studio_editable_preview` 的 `asset_id` | 删除该参数，从 Task 解析授权范围 |
| `taskWorkspace.sources[].entry` 和 `taskWorkspace.resources[]` | `editableSources[].nativeDocument` 和 `editableResources[]` |
| 执行特性 `requiresTaskWorkspace`、授权条件 `assetOnly` | `requiresWorkspace`、`registeredAssessmentOnly` |

### 登记源旧任务升级

- V6 使用 `.venv/Scripts/python.exe mcp/migrate_editable_sources.py <工程目录> ...`。V5 使用 `mcp/migrate_validation.py`，先转换已有验收记录，再执行同一套 V7 升级。缺少对应验收结论时停止。
- 默认只预检。加 `--backup <新的工程外目录>` 后，为全部指定工程备份原始清单，再固定缺失的版本并校验，最后写入清单。保留原有流程定制、任务 ID、输入、审核和发布记录。
- 已固定的 Git 版本不动。缺少版本时，制作中和已退回任务以升级时的登记文件为起点，无法还原未留存的创建时内容。其他任务沿用已验收的源文件字节，无法唯一还原时停止。
- 如果旧类型名与文件 ID 相同，原失效事件对两组任务均生效，迁移时按实际涉及的范围拆分。新的失效事件只影响指定范围。各文件后续发布从已有最大版本号递增。
- 备份工程要包含 `project.json`、工作文件、Git 对象、`studio-versions` 和 `refs/studio/` 下的引用。只复制用户分支不足以恢复这些版本。
