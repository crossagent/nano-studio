# 业务配置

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
- 预览文件名对应 [MCP 预览能力](../mcp/Schema/previews/) 中的同名文件。能力定义参数名、类型、范围与载荷。业务配置仅声明 `label` 和 `defaults`。View 可按检查点选择机位与显示参数。服务提供者由工程 `services` 绑定。

## 查看与修改

`studio_project_list` 列出模板、工程及配置错误。用 `studio_pipeline_get` 查看该业务的编译结果和类型，传 `source=true` 读取原始模板。通过 `studio_pipeline_update` 修改模板前会校验当前业务引用。已建工程使用自身的 `project.json.pipeline`，查询 `studio_project_get` 可查看工程生效的类型。

模板调整只影响新建工程。类型文件由引用它们的工程实时读取，变更共享配置前应检查全部引用方。已有实例在 `pipelineId` 和短 ID 不变时无需重新写入。运行 `.venv/Scripts/python.exe -m unittest discover -s tests -p 'test_*.py'` 可覆盖业务隔离、模板与工程校验。
