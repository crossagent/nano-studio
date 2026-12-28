# Nano Studio

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

Task Agent 从 Planner 读取当前阶段的目标、标准和文件，在本机使用一个 **Task Workflow**。同一连接可完成制作、提交、验收、拒绝返工和最终收尾。也可在独立环境打开固定提交。Task 只使用 working、validating、success、fail、cancelled 五个状态。

- **Planner** 管理标准、绑定与签名结果，提供 Streamable HTTP MCP 和只读工作台。
- **Task Workflow** 统一管理 Workspace Instance、阶段切换、签名、合并和清理。Working Tools 提供编辑能力，Validation Tools 只读检查固定版本、生成证据。

- Project 引用已有 Repository。Activity 有明确目的，可选关联原生讨论 Thread，只保存引用。
- Activity 可暂时没有 Plan，也可启动多个独立版本的 Plan。每个 Checkpoint 只声明目标、文件用途、制作标准、验收标准与依赖，不指定工具或等级。
- Task 对齐一个 Checkpoint，绑定实际仓库、文件版本、交付目标和上游结果。提交记录保留当时的 Plan 版本，验收读取指定提交。通过验收的 Plan 可由人或调用者选为 Pipeline。
- Settings 按阶段筛选同一份静态 Profile。会话、资源与实际执行安排留在 Nano 外。现有库升级见[Checkpoint 离线切换](docs/checkpoint-cutover.md)。

MCP App 工作台入口为 `studio_workbench_open()`，也可指定 `project`。工作台独立四页：Project（项目目标）、Activity（沟通背景及授权的原生 Thread 引用）、Plan（研发计划及 Checkpoint DAG）、Task（已登记执行结果）。可逐级进入下一级，也可直接打开各页；不把待处理状态称为正在运行的 Agent。Settings 由操作员在私有配置中手工维护，应用只读。同服务提供[管理员全局首页、单项目查看与既有产物验收](docs/native-validation.md)。

- [领域架构](docs/studio-design.md) · [工具与调用示例](docs/protocol-design.md) · [Settings 范本](docs/profile-settings.md)
- [工具与签名](docs/protocol-design.md#签名与执行) · [Working Tools](mcp/working/README.md) · [Validation Tools](mcp/validation/README.md)
- [本机 Task Workflow 配置](docs/local-tools.md) · [架构检查](architecture/README.md)
- [发布与回滚](docs/task-workflow-release.md) · [规划端部署](docs/cloud-planning.md)

运行环境为 Python 3.13、独立的 [requirements.txt](requirements.txt) 依赖和 PostgreSQL。配置端点专用令牌和私有 DSN 后用 `python -B mcp/server.py --config <私有配置> --port <本机高端口>` 启动规划端；本机 Working / Validation Tools使用 `--stdio --config <私有配置>` 启动。仓库不包含用户工程、模型账号或服务凭据。

## 运行入口

| 位置 | 职责 |
| --- | --- |
| [server.py](mcp/server.py) | 选择 Planning 或 Task Workflow，云端仅包含 Planning |
| [planning](mcp/planning/) | 标准、文件绑定、阶段与最终结果、工作台 |
| [workflow](mcp/workflow/) | 同一套 stdio / 回环工具、当前阶段、工作空间和收尾 |
| [working](mcp/working/) · [validation](mcp/validation/) | 按阶段调用的编辑与验收能力 |
| [repository.py](mcp/spatial/repository.py) | Git / LFS 固定版本和受控操作 |
