# Nano Studio

**Project 绑定内容仓库，也可包含多个 Activity（围绕明确目的的讨论记录）。** 每个 Activity 可关联多个原生 Thread，同一 Thread 也可参与多个 Activity；每项成员只记录 Harness、作用域、原生会话 ID 与在该 Activity 中已参与的角色。Codex 工作与 Antigravity 验收可以分处两个 Thread；Self 在同一 Activity 的同一 Thread 兼任多角色也只占一个成员。Activity 不关联仓库、不保存聊天或 Git 路径，更不是 Plan。讨论本身不是生产指令：只有进入版本化 Plan 的 Checkpoint 才能创建 Task。

外部交接只在规划端冻结任务摘要、上下文 SHA-256 和可选 Thread 来源引用。调用方通过原生 send／调用直接向选定的接收会话传递自包含正文与绑定；云规划、PostgreSQL、签名记录均不接收正文。接收方本机校验后执行，无需读源 Thread，不代查或转译聊天，也不切换其他 Agent。

**Working Agent** 交付固定版本，**Validation Agent** 只读提交版本、按冻结标准逐条判断。两种角色共用 WorkRequest 与同一组 Agent MCP 工具，可分别选择 Self 或 external。Self 是当前调度会话自己做，不是独立审核。工具签名、实际工作者、审核者与人工批准是不同事实。

- [架构图与职责](docs/studio-design.md) · [调用协议](docs/protocol-design.md) · [Self、独立交接与原生会话对照](docs/self-agent.md)
- [PostgreSQL 迁移、备份与回滚](docs/working-agent-release.md) · [只发布调度入口](docs/cloud-planning.md) · [工作端能力限制](mcp/spatial/README.md)
- [架构检查](architecture/README.md) · [V8 离线迁移](mcp/transition/README.md) · [目录与历史资料](DIRECTORY.md)

规划运行时只接受持久 PostgreSQL。使用 Python 3.13、隔离环境中的 [requirements.txt](requirements.txt)，设置私有 `STUDIO_POSTGRES_DSN` 与端点专属令牌后，用 `python -B mcp/server.py --config <私有配置> --port <本机高端口>` 启动相应进程。云端只运行调度 MCP 和已有的只读工作台 `studio_workbench_open`，工作/验证工具仍在获准的本地环境。仓库不含用户数据、DSN 或模型凭据；旧 V8 接口不属于发布运行时。
