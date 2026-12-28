# Nano Studio 架构检查

[运行架构](../docs/studio-design.md)说明规划、工作、验收的职责。[依赖白名单](dependencies.toml)约束入口、跨包导入、同层导入和外部 SDK 的使用。[顶层依赖图](generated/layers.md)和[一级模块图](generated/modules.md)记录源码实际使用的显式导入。[部署图](workspace.dsl)描述进程和数据边界。

在仓库根运行：

```powershell
python -B -m architecture
python -B -m unittest discover -s tests -p test_architecture.py -v
python -B -m unittest discover -s tests -p test_process_boundaries.py -v
```

变更权限需独立评审。仅在确认新依赖后运行 `python -B -m architecture --write`，复核生成图。函数内和相对导入也会检查；原生程序、运行时启动路径和人工交互另由集成测试覆盖。完整旧图表和 V8 参考见[历史版本](../docs/activity-cutover.md)。

### Comparing role surfaces to the pinned baseline

Use the exact local `97618e2ddee4e904354dce2bec4dbba6059875d1` Git objects, the pinned requirements, and a **disposable private PostgreSQL** database (never the deployed DSN). Set `STUDIO_TEST_POSTGRES_DSN` for that database, `PYTHONPATH=tests` and `STUDIO_TEST_ROLE_PARITY=1`, then run `python -B -m unittest -v test_role_surfaces test_split_mcp.Split.test_text test_native_validation`. The parity test extracts the old source into a temporary directory and compares every serialized MCP Tool field in order (apart from the added task_update) over real loopback HTTP for planner, writable workspace, read-only workspace and artifact reviewer. The operation tests separately exercise real signed deliveries and review.
