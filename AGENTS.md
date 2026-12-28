# Nano Studio 开发入口

先读 [README](README.md)、[协议](docs/protocol-design.md) 与 [职责](docs/studio-design.md)。运行入口是 `mcp/server.py`。规划端只提供标准、已登记事实和只读进度；制作与验收共用本机 Task Workflow 入口。不得恢复已退役的项目服务、派发、全局资源仲裁或软件适配层。

[架构检查](architecture/README.md)约束导入，[发布指南](docs/task-workflow-release.md)说明独立进程和配置。不得使用在用数据库或真实工程做试验。历史原档、签名、Git 引用和 LFS 对象不随代码清理而改写。[离线数据处理](docs/activity-cutover.md)区分 Activity 数据库和旧 V8 工程。

制作技能位于 `.agents/skills/<skill-name>/SKILL.md`，说明制作方法，不作为工具注册表；不在技能中写入单次任务身份、路径或执行记录。
