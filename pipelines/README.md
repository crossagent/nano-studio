> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# 业务配置

V8 的 `pipeline.json` 用 `assetTypes[]` 列出类型引用以及类型和组件的检查点。具体文件由工程登记。Task 以 `fileId` 和 `gitCommit` 引用登记源，Checkpoint 仅声明制作源类型及 Resource 需求，Service 选择实际 Tools，运行状态由 Instance 管理。详见[协议设计总纲](../docs/protocol-design-v8.md#1-生产信息的归属)。

每个业务目录完整描述一条生产流程。[影视](video/pipeline.json) 和 [数字人](metahuman/pipeline.json) 共用 [MCP Schema](../mcp/Schema/) 及[引用校验](../mcp/domain/contracts.py)。新增流程可在现有能力范围内创建一个目录，目录名须与 `pipelineId` 相同。项目列表发现含 `pipeline.json` 的业务目录，保留名 `shared` 只存放公共配置。

| 位置 | 业务决定什么 | 例子 |
| --- | --- | --- |
| `pipeline.json` | 资产、组件、检查点、Skill、View、检查标准和交付 | [视频白模预演](video/pipeline.json) |
| `asset-types/` | 资产可用的原生资源、物理组件和导出类型 | [白模资产](video/asset-types/previs.json) |
| `editable/` | 文件扩展名、制作服务槽、预览槽 | [UE 工程](metahuman/editable/ue_project.json) |
| `artifacts/` | 交付文件的格式、数量和组合 | [视频片段](video/artifacts/video_clip.json) |
| `previews/` | 预览显示名和默认参数 | [UE 数字人](metahuman/previews/ue_character_preview.json) |

## 引用和隔离

- 资产类型在当前业务内解析。资源的 `adapterId`、导出的 `artifactTypeId` 和预览槽的 `previewTypeId` 使用短 ID 引用本地配置，使用 `shared/<id>` 显式引用共享配置。共享的可编辑源也必须指向共享预览。
- [白模资产](video/asset-types/previs.json) 用 `shared/blender_scene` 引用 [Blender 源](shared/editable/blender_scene.json)，该源用 `shared/viewport_3d_preview` 引用 [视口配置](shared/previews/viewport_3d_preview.json)。两条线均可采用此组合。
- 不跨业务查找，不按同名回退。不同业务可独立使用同一短 ID。同一业务内同一类别的短 ID 只能有一个来源，否则编译失败。编译后的任务、服务槽和预览调用继续使用短 ID。
- 预览文件对应 [MCP 预览能力](../mcp/Schema/previews/) 下的 `<owner>/<previewTypeId>.json`。本地类型的 owner 为业务名，共享类型的 owner 为 `shared`。能力定义参数名、类型、范围与载荷。业务配置仅声明 `label` 和 `defaults`。View 可按检查点选择机位与显示参数。服务提供者由工程 `services` 绑定。

- UI 的三份 `bindings.json` 分别映射可编辑源、交付类型和预览协议，键为 `<owner>/<id>`。复制其他业务的同名配置不会继承它的展示组件或参数 Schema。使用共享能力时直接引用 `shared/<id>`。
- 本机 `previewProviders.*.slots` 可限定为 `video/preview_markdown_source`。制作服务的 capability 也可以写作 `video/generate_text`。旧式短槽名继续对声明该槽的业务开放，服务仍需在各工程单独绑定。服务列表会返回槽的 `qualifiedId`。
- 可编辑源可声明 `"candidateIndex":{"path":"Work/editableCandidates.json","extensions":[".md"]}`。扩展名须属于该源类型。同一节点不同源使用不同索引，内容如 `{"A":"Work/alternate.md"}`。需要开放切换的实时 View 声明 `allowCandidates: true`。任务查询按 `candidatesByType[源类型]` 返回候选名。UE 的既有 Body View 保留候选切换。

## 任务操作权限

`editable/*.json` 声明服务槽。资产类型的 `nativeResources[].serviceAccess` 在该资源已有的槽内，声明哪些显式目标允许哪些操作。这是服务可暴露操作的授权上限，不是 Checkpoint 所需或绑定的工具清单。以[数字人](metahuman/asset-types/character.json)的面部编辑为例。

```json
{"slot":"engine_action","operation":"face","checkpointIds":["identity"],"registeredAssessmentOnly":true}
```

- `slot` 必须属于该资源的 `serviceSlots`。同一资源的 `slot` 与 `operation` 组合唯一。`checkpointIds` 至少包含一个本资产的检查点，不能重复。编译时检查引用。
- 需要任务授权的适配器声明支持的操作。只有可编辑任务的 `targetGoalIds` 命中任一授权目标才可执行，前置目标不会自动获得权限。`registeredAssessmentOnly` 为真时还必须有已登记的 `fileId`，并且不能是交付任务。缺少匹配规则时拒绝。
- 可选的 `inputRoles` 将输入字段映射到本流程中的上游资产类型。[镜头](video/asset-types/shot.json)的 H3 核验用它区分已发布的白模和首帧。工作文件与固定参考按各自来源核对。
- 工程实例引用仓库中的资产类型。修改授权会影响引用该资产类型的已有工程。变更检查点 ID 时同步核对这些工程。新增服务绑定、修改权限、选择交付产物是独立操作。

## 检查与验收配置

产物类型可选用两种相互独立的检查。配置引用[已有能力](../mcp/Schema/validators.py)，新增实现见[扩展生产能力](../docs/studio-design-v8.md#扩展生产能力)。

- `measuredBy` 指定检查器从实际交付文件取样。例如[单张图像](video/artifacts/image_single.json)声明 `image_spec`。检查点仍需声明相应自动检查及阈值。任务运行该检查时必须传入对应 `Output/<类型>/<文件>`，用证据图代替会被拒绝。核验时检查 Git 对象 ID，缺少对应版本的旧记录需要复测。
- `contentValidator` 指定冻结文件的内容校验。例如[音频成品](video/artifacts/audio_track.json)使用 `audio`。核验候选、终审和发布时分别解码所选快照，无需为每种音频交付物修改任务流程。

可选的业务文件 [acceptance.json](video/acceptance.json) 设置 `distinctSubjectiveObservations`。启用后，同一次核验中由执行者填写且结论为通过的主观项，不能同时复用相同理由和相同内容的证据。缺省关闭。新提交冻结当时的策略，尚未包含策略的历史提交按所属业务当前配置核验。

## 查看与修改

`studio_project_list` 列出模板、工程及配置错误。用 `studio_pipeline_get` 查看该业务的编译结果和类型，传 `source=true` 读取原始模板。通过 `studio_pipeline_update` 修改模板前会校验当前业务引用。已建工程使用自身的 `project.json.pipeline`，查询 `studio_project_get` 可查看工程生效的类型。

模板调整只影响新建工程。类型文件由引用它们的工程实时读取，变更共享配置前应检查全部引用方。已有实例在 `pipelineId` 和短 ID 不变时无需重新写入。运行 `.venv/Scripts/python.exe -m unittest discover -s tests -p 'test_*.py'` 可覆盖业务隔离、模板与工程校验。
