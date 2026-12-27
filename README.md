# Nano Studio

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

Nano 保存生产标准和交付事实。总调度 Agent 在 Nano 外决定谁来做、何时做、在哪个环境执行。规划端只提供 Streamable HTTP MCP 和只读工作台，工作端使用独立授权的本机工具。

- Project 引用已有 Repository。Activity 有明确目的，可选关联原生讨论 Thread，只保存引用。
- Activity 启动一个或多个独立版本的 Plan。每个 Checkpoint 声明目标、能力、文件用途、制作标准、验收标准与依赖。
- Task 对齐一个 Checkpoint，绑定实际仓库、文件版本、交付目标和上游结果。提交记录保留当时的 Plan 版本，验收读取指定提交。通过验收的 Plan 可由人或调用者选为 Pipeline。
- Working Agent 与 Validation Agent 共用静态 Profile。Settings 通过角色筛选同一份配置，声明 Preferred / Allowed / Forbidden 使用规则。上下文和资源由外部总调度安排。

MCP App 工作台入口为 `studio_workbench_open()`，也可指定 `project`。Settings 由操作员在私有配置中手工维护，应用只读。同服务提供[管理员全局首页、单项目查看与既有产物验收](docs/native-validation.md)。

从 3badae69 升级前，请先核查[未结任务、历史签名和外置验收器](docs/protocol-design.md#从-3badae69-切换先做离线检查)。

**从 16afa3f 切换**请先做[只读检查](docs/protocol-design.md#上线范围)。已归档历史无需改写。更早的单 Plan 数据库须停在原版本。详见[上线前的数据选择](docs/activity-cutover.md)。

- [领域架构](docs/studio-design.md) · [工具与调用示例](docs/protocol-design.md) · [Settings 范本](docs/profile-settings.md)
- [角色与签名](docs/protocol-design.md#签名与执行) · [工作端能力](mcp/working/README.md) · [架构检查](architecture/README.md)
- [发布与回滚](docs/working-agent-release.md) · [规划端部署](docs/cloud-planning.md)

运行环境为 Python 3.13、独立的 [requirements.txt](requirements.txt) 依赖和 PostgreSQL。配置端点专用令牌和私有 DSN 后用 `python -B mcp/server.py --config <私有配置> --port <本机高端口>` 启动对应端点。仓库不包含用户工程、模型账号或服务凭据。

## Runtime source map

[本机 Git 制作与 UE 验收的同版安装和配置](docs/local-providers.md)

| Role | Source | Owns |
| --- | --- | --- |
| Planning MCP | `mcp/planning/` | Plans, lifecycle, registry, PostgreSQL, workbench and planner-only assembly |
| Working MCP | [mcp/working](mcp/working/README.md) | Work lifecycle and local workspace/editor provider |
| Validation MCP | [mcp/validation](mcp/validation/README.md) | Review lifecycle, immutable artifact provider, external provider boundary |

`mcp/server.py` remains the CLI; `transport.py` provides shared MCP/HTTP enforcement, `exchange.py` the signed wire contracts. Local execution roles share `delivery.py` and the pinned `spatial/repository.py` Git adapter. No planner code calls an execution provider. Cloud packaging excludes both local roles.
