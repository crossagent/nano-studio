# Pipeline v3 结构审核

在 MCP App 用 `studio_workbench_open` 进入项目的「流程」页。展开 UE 数字人下的「服装」，可看到目标、前置条件、检查项、证据要求和每个实例的核验状态。选择「核验此目标」可直接发起独立任务。无项目时用 `studio_pipeline_get(pipeline="metahuman")` 查阅含可选交付的完整模板。

## 从哪里开始看

| 层次 | 定义与职责 | 实例 |
| --- | --- | --- |
| [资产类型](../contracts/asset-types/character.json) | `assetTypeId` 定义可编辑资产。列出允许的原生资源适配器、物理组件和导出能力 | `character` 包含头部网格、身体网格、面部绑定、面部材质、毛发和服装 |
| [资源适配器](../contracts/editable/ue_project.json) | `adapterId` 引用文件格式、操作槽、必填的预览槽（通过 `previewTypeId` 引用预览协议）。提供者在项目中绑定 | `ue_project` |
| [预览协议](../contracts/previews/viewport_3d_preview.json) | `previewTypeId` 定义预览输入参数 Schema 与返回载荷类型，不含前端组件名；UI 在 `mcp/ui/previews/bindings.json` 单独映射 | `image_preview`、`viewport_3d_preview` |
| [Pipeline](../pipelines/metahuman.json) | `assets[]` 直接引用资产类型。在资产整体或组件中定义 inputs、goals、checks | 服装贴合属于服装组件，整体组装质量属于资产 |
| 交付要求 | `deliverables[]` 选择必要目标、导出能力和终审人 | 同一数字人可交付角色包、表演序列及可选的独立程序 |
| [产物契约](../contracts/artifacts/) | `artifactTypeId` 约束导出文件格式、数量、组合 | `ue_asset_bundle` |
| [项目资产实例](../mcp/core/editors/assets.py) | `assetId` 汇集跨任务的原生资源引用、检查结果、目标状态和已发布版本 | 同一实例可同时满足多个目标 |
| [任务](../mcp/core/tasks/lifecycle.py) | 记录实际投入、操作结果和证据，冻结输入版本 | 一个任务可以核验多个组件，也可以交付一个结果 |

组件依据工艺和底层数据划分。组件没有单独的执行顺序或指定 Operator。原始参考照片登记在项目 References，创建任务时通过 `reference_ids` 显式选择。模板中的 `inputs` 专指所需的已发布交付。工作台不会推断参考照片是否已经选好。

## 两种依赖

以下是 MetaHuman 的 UE 目标图。箭头从前置目标指向依赖它的目标。

```mermaid
graph LR
  identity[头部身份贴合] --> rig[绑定可驱动并复位]
  rig --> expression[表情自然]
  identity --> groom_fit[毛发适配]
  body_fit[身体比例符合参考] --> outfit_fit[服装贴合]
  identity --> appearance[外观与组装质量达标]
  body_fit --> appearance
  rig --> appearance
  skin[贴图与妆容符合参考] --> appearance
  groom_fit --> appearance
  outfit_fit --> appearance
  expression --> performance[连续表演自然]
  appearance --> performance
  performance --> standalone[目标平台运行正常]
```

- **目标依赖**用 `requiredGoalIds` 表达成立条件。肤色与妆容可独立核验。服装依赖身体贴合，毛发依赖头部贴合。AI 或制作人员选择怎样实现及何时取证。
- **数据依赖**由 `goal.inputIds → input.deliverableId` 表达。面部材质的 skin 需要 views，头部和身体需要 model。交付连续表演时汇总所有前置目标涉及的输入，锁定 views 和 model。角色包与表演序列均从同一 UE 资产导出。
- [编译器](../mcp/core/workflow/model.py) 分别对这两张图做引用校验和环检测。列表顺序用于展示。交付自动包含所有前置目标，重复检查只验一次。模板不指定制作动作及工具调用顺序。

## ID 与引用范围

| 字段 | 唯一性与用途 |
| --- | --- |
| `pipelineId` | 模板文件名，当前有 metahuman 和 video |
| `assetTypeId` | 资产契约文件名，每套模板中同一类型只声明一次 |
| `componentId`、`exportId` | 在资产类型内各自唯一。由模板选择需要的组件和导出能力 |
| `goalId`、`inputId`、`checkId` | 每个集合在同一资产整体及其组件之间共用一个命名空间。跨组件引用无需创建第二份定义 |
| `deliverableId` | 模板内唯一，作为上游输入和导出筛选的稳定标识 |
| `assetId` | 项目内唯一。通常为类型 ID，镜头表或单镜头另加其范围。尚未开放同类型同范围下任意创建多个实例 |
| `target_id` | 创建任务时取 `targets[].id`，值是交付 ID 或 `asset:<assetTypeId>` |
| `task_id`、`submission_id` | 分别取任务的 `id` 和冻结提交的 `submission.id`。重新提交会分配新的提交 ID |

## 任务与验收

调用 `studio_task_create` 核验服装时可传入以下参数。

```json
{
  "project": "NativeLab",
  "target_id": "asset:character",
  "target_goal_ids": ["outfit_fit"],
  "issue": "核对肩带贴合和转身时的穿插"
}
```

任务只收集所选目标的直接输入、检查和证据。即使前置目标尚未通过，也可以先记录观察结果。所有检查通过且前置目标成立后，目标才通过。独立核验无须 Output，核验完成后任务状态为「已完成」，核验结论可以是失败。此类任务没有终审和发布。

交付任务用 `target_id="character_bundle"` 等交付 ID，不能覆盖必选目标，但可通过可选 `extra_goal_ids` 顺手补验指定前置目标。交付任务默认聚焦自身整体目标的检查项（如 `appearance_1~5`），并在提交快照的 `prerequisiteGoals` 中冻结所有前置目标的当前核验状态与历史引用（复用独立目标核验结果）。未通过或已失效的前置目标会在任务与审核区醒目标注风险，由终审人结合实际情况判断是否放行。每次提交冻结标准、文件、证据、前置目标快照及审核角色。核验失败退回制作，通过后需要终审，再单独发布。人工终审由本机操作员执行。

`studio_project_get` 的 `assets[].instances[assetId]` 提供以下投影。

- `nativeResources[]` 保存任务 ID、实际文件引用，原生工程成员可带 workspace。工作源不会随查看操作自动复制或导出。
- `checkResults[checkId]` 关联当前各任务提交中最近核验的结论、证据与任务。通过 `studio_asset_invalidate(project, asset_id, check_ids, reason)` 显式标记需要复核的检查项。失效记录保存在项目中，阻止旧证据通过或发布，已发布版本保留。
- `goalStatuses[goalId]` 返回 unknown、passed、failed 或 stale，并列出 `blockedByGoalIds`。模板标准变化或显式失效可使旧证据变为 stale。系统不会自动解析 Blender 或 UE 内部的组件差异，制作方需要说明受影响的检查项。
- `published[deliverableId]` 记录该实例最近发布的任务、版本和锁定输入。采用其他输入版本要建立新任务。

模板和任务格式均为 v3。任务存档按稳定身份解析，响应中的 `step` 只是当前列表序号。旧存档必须显式迁移并复核，不自动推断目标或沿用旧验收结论。外部执行交接使用[契约 v2](external-execution-contract.md)。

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

项目设置中分别绑定操作槽与预览槽。提供者 ID 可以相同。调用 `studio_editable_preview` 时指定项目、资产 ID、任务 ID、源类型、源文件路径和可选 `params` 对象（按 `contracts/previews/<previewTypeId>.json` 中的 `paramsSchema` 校验，例如三维视口支持 `{"yaw": 45}`）。工作副本用 `Source/文件`，登记的原生源用 `native:Source/文件`。只读预览返回协议标识、载荷类型、本次源摘要及画面或文本，不会自动进入 Evidence 或改变审核状态。工作台采用内嵌预览 + 独立 Preview View 双模式，当前先提供图片预览组件与通用壳子。UE 已声明预览槽与 `viewport_3d_preview` 协议，渲染器留待后续接入。
