# Nano Studio

**规划与验收 MCP** 保存业务需求、历史计划、任务和验收。**Working Agent MCP** 公布能力、承接请求、管理自己的工作空间及工具并交付版本。外部调用 Agent 自己选择执行者。Self 只表示同一个调用者继续工作，不是另一种执行协议。

[架构与模块图](docs/studio-design.md) · [协议与启动](docs/protocol-design.md) · [Self 与独立会话](docs/self-agent.md) · [旧版本迁移与发布回滚](docs/working-agent-release.md) · [能力限制](mcp/spatial/README.md)

用 Python 3.12 和 [requirements.txt](requirements.txt)，在隔离环境运行 `python -B mcp/server.py --config <本机私有配置> --port <回环端口>`。各进程独立令牌和权限，密钥不放进仓库。唯一工作台入口是规划端 `studio_workbench_open`，为只读 MCP App。真实客户连接、外部模型会话和原生环境额度应分别验证，不能用离线夹具代替。

[架构检查](architecture/README.md) · [V8 离线迁移](mcp/transition/README.md) · [目录与历史资料](DIRECTORY.md)。旧 V8 工具只在回归夹具中注册，不属于当前发布运行包。
