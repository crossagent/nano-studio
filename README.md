# Nano Studio

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

Nano 保存生产标准和交付事实。总调度 Agent 在 Nano 外决定谁来做、何时做、在哪个环境执行。规划端只提供 Streamable HTTP MCP 和只读工作台；本机采用 **标准流程底座 + 按需挂载能力模块**：

- **Working Tools（MCP）**（`tool: "working"`）：标准 Git 交付流程底座（Init → Save → Deliver / Cancel，签 `DeliveryProof`）。Git 是底座流程的一部分，不是能力集条目。具体制作能力由外部 Worker Harness 直接使用的 Editor MCP（如 Blender、Unreal）及原生专业工具提供；Working Tools 不接管这些工具。
- **Validation Tools（MCP）**（`tool: "validation"`）：只读查验固定产物，签发 `Inspection` 并释放验收空间。通过后可显式尝试合入制作差异，确认收尾后由外部调度汇报。按 `request.ability` 路由到进程内挂载的能力模块（目前内置 `ue_level_validation`）。没有嵌套 MCP。

- Project 引用已有 Repository。Activity 有明确目的，可选关联原生讨论 Thread，只保存引用。
- Activity 可暂时没有 Plan，也可启动多个独立版本的 Plan。每个 Checkpoint 只声明目标、文件用途、制作标准、验收标准与依赖，不指定工具或等级。
- Task 对齐一个 Checkpoint，绑定实际仓库、文件版本、交付目标和上游结果。提交记录保留当时的 Plan 版本，验收读取指定提交。通过验收的 Plan 可由人或调用者选为 Pipeline。
- Working 与 Validation 是阶段职能。同一 Agent 可在同一会话、同一工作空间依次承担两者，也可按固定交付物交给另一 Agent 验收。两种职能共用静态 Profile。Settings 通过角色筛选同一份配置，声明 Preferred / Allowed / Forbidden 使用规则。调用者按需选取工具，Init 拒绝时可重新选择，不向规划端登记活跃执行。现有库升级见[Checkpoint 离线切换](docs/checkpoint-cutover.md)。

MCP App 工作台入口为 `studio_workbench_open()`，也可指定 `project`。工作台独立四页：Project（项目目标）、Activity（沟通背景及授权的原生 Thread 引用）、Plan（研发计划及 Checkpoint DAG）、Task（已登记执行结果）。可逐级进入下一级，也可直接打开各页；不把待处理状态称为正在运行的 Agent。Settings 由操作员在私有配置中手工维护，应用只读。同服务提供[管理员全局首页、单项目查看与既有产物验收](docs/native-validation.md)。

- [领域架构](docs/studio-design.md) · [工具与调用示例](docs/protocol-design.md) · [Settings 范本](docs/profile-settings.md)
- [角色与签名](docs/protocol-design.md#签名与执行) · [Working Tools（MCP）](mcp/working/README.md) · [Validation Tools（MCP）](mcp/validation/README.md)
- [本机 Working 与 Validation Tools 配置](docs/local-tools.md) · [架构检查](architecture/README.md)
- [发布与回滚](docs/working-agent-release.md) · [规划端部署](docs/cloud-planning.md)

运行环境为 Python 3.13、独立的 [requirements.txt](requirements.txt) 依赖和 PostgreSQL。配置端点专用令牌和私有 DSN 后用 `python -B mcp/server.py --config <私有配置> --port <本机高端口>` 启动规划端；本机 Working / Validation Tools（MCP）使用 `--stdio --config <私有配置>` 启动。仓库不包含用户工程、模型账号或服务凭据。

## Runtime source map

| Role | Source | Owns |
| --- | --- | --- |
| Planning MCP | `mcp/planning/` | Plans, lifecycle, registry, PostgreSQL, workbench and planner-only assembly |
| Working Tools (MCP) | [mcp/working](mcp/working/README.md) | Standard Git work spine (`tool: "working"`), temporary worktree, signed `DeliveryProof` |
| Validation Tools (MCP) | [mcp/validation](mcp/validation/README.md) | Standard observation/report spine (`tool: "validation"`), pluggable in-process capability modules (`ue_level_validation`), signed `Inspection` |

`mcp/server.py` remains the CLI; `transport.py` provides shared MCP/HTTP enforcement, `exchange.py` the signed wire contracts. Local execution roles share `delivery.py` and the pinned `spatial/repository.py` Git adapter. No planner code calls local tools. Cloud packaging excludes both local roles.
