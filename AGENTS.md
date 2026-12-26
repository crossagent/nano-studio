当前运行时为独立规划 MCP 与 Working Agent MCP。开发和部署以 docs/protocol-design.md、docs/studio-design.md、docs/working-agent-release.md 为准。只读工作台入口是规划端 studio_workbench_open；不得将 V8 归档的 Service 工具或路由挂回生产。以下旧项目结构仅约束相应档案与迁移。

# 项目 Agent 指南

设计或修改生产协议、流程模板、资产类型、检查点及工具操作范围时，在 README.md 后阅读 [协议设计总纲](docs/protocol-design.md)。

项目技能位于 ".agents/skills/<skill-name>/SKILL.md"，执行相关任务时读取对应技能。全部路径以项目根目录为基准，先阅读 README.md 了解资产与任务结构。

技能统一描述以下内容：产物与用途、输入与依赖、生产软件、制作流程、格式与验收、存放与归档。新增或更新技能时保留 YAML frontmatter 中的 name 和 description；名称使用小写字母、数字和连字符，description 说明实际能力与适用任务。

技能用于说明产物如何制作与交付；实际任务的目标、参数、执行日志和候选结果放在 project/<项目名>/tasks/，正式采用资产放在 project/<项目名>/assets/，软件调用接口放在 platform/。不把单次任务记录写进通用技能。

按任务类型使用 storytelling、scripting、art-style、character-design、scene-design 或 storyboarding；任务档案与正式交付分别参考 task-management、asset-management。Blender 任务使用 project/<项目名>/tasks/blender/<task-id>/。

目录路径和定稿入库按 README.md 与 DIRECTORY.md 执行。任务放在 project/<项目名>/tasks/<主工具>/<task-id>/，按 project/<项目名>/tasks/README.md 查找。project/<项目名>/assets/ 中每项资产只保留供后续流程使用的当前定稿，历史版本保留在任务档案。

所有 Preview Service 必须调用源工具原生渲染，由服务管理工具路径和渲染参数模板。禁止第三方替代渲染及外部重建，原生预览不可用时报告原因。详见 README.md。

仓库的唯一工作台入口是根目录下的 `studio` MCP App（`mcp/server.py`）。打开制作、浏览或审核页面时调用 `studio.studio_workbench_open`，不打开独立网页、不启动旧版 Web/HTTP 或 v1/v2 服务。若 MCP App 侧栏入口未显示，说明当前宿主状态，不得回退到旧网页。
