# Nano Studio 目录与归档规则

每个项目在操作员配置的一个根目录下有且仅有一个项目目录。**项目 ID 就是这个目录名**，所有根目录之间不得有同名目录（不区分大小写）；例如 `project/starcraft/` 的项目 ID 是 `starcraft`。根目录路径不是 ID。通过 MCP App 选择根目录创建项目，或调用 `studio_project_init` 传目录清单中的 `root` 键。不要在 ID 前拼目录名、分类名或流程名。

## 新项目的结构

| 位置 | 职责 |
| --- | --- |
| `project.json` | 项目清单：`name`、`description`、`pipeline` 和可选交付。影视流程使用 `video`，角色制作使用 `metahuman`。 |
| `References/` | 已登记的参考资料，由 `index.json` 明确列出；不是任务，也不是已发布产物。 |
| `Source/` | 项目共享的原生工程，任务只关联显式登记的成员。 |
| `check-invalidations.json` | 按资产 ID 和检查项 ID 保存显式失效事件及原因。 |
| `Pipeline/<任务 ID>/task.json` | 记录 pipelineVersion、assetTypeId、assetId、targetGoalIds、可空的 deliverableId、锁定输入及验收记录。任务列表序号不入档。 |
| `Pipeline/<任务 ID>/Inputs/` | 任务从已登记参考和上游已发布快照取回的输入副本。 |
| `Pipeline/<任务 ID>/Source/` | 该 Task 的可编辑源文件。需要保留在共享原生工程中的文件可按任务明确登记，不靠目录猜测。 |
| `Pipeline/<任务 ID>/Output/<产物类型>/` | 候选交付文件；不把候选目录当成已发布库。 |
| `Pipeline/<任务 ID>/Evidence/` | 对比图、检查记录等验收证据。 |
| `Objects/` | Nano Studio 冻结的文件快照，由原有审核/发布过程引用；不从文件名判断采用或发布。 |

生产目标模板统一位于仓库 `pipelines/`，可编辑源与交付类型位于 `contracts/`。共享运行器与模板在 `platform/`，通用规则在 `.agents/skills/`；它们不混入项目目录。源文件和交付结果是不同职责，历史变化由项目独立 Git 追溯，不通过另建一套平行目录或加版本名来表示它们的区别。新任务在 Nano Studio 发起、制作、验收和发布。

## 保留历史，但不再沿用旧布局

既有项目里可能留下原著、旧工程、工作脚本，或存放在原 `assets/` 下的已采用媒体。这些历史文件不是新任务目录规范，更不构成项目 ID 或流程的兼容入口。已采用媒体仍可按真实发布清单和固定相对路径读取；不移动媒体、不改原收据、不因为更换流程 ID 而补造历史发布。原有项目文件、Git 历史和工程内部路径原样保留。

Git 管理由项目自己决定，工具仓库不会因此跟踪本地项目媒体。缓存、模型下载、账号凭据和机器配置不随项目产物发布。Story/Video 的目标与验收要求见 [Nano Studio 设计](docs/studio-design.md)。
