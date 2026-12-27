# 单 Plan 旧版迁往 Activity 的历史操作

已在 16afa3f 完成离线迁移的实例请直接查看[薄任务上线检查](protocol-design.md#上线范围)，不重跑旧导入。

本候选改变 Plan 主键、文件要求表示和任务凭据。它不在运行时转换单 Plan 旧库。启动发现旧 `plans` 表后在建表前退出，报告 `unsupported_metadata`。当前版本不提供旧 SQLite 导入入口，V8 目录与固定版本可用下述历史工具离线检查，不允许写入这个新结构。

**已选择离线迁移。** 按[历史数据迁移与核对](activity-migration.md)保留全量原档、明确业务映射、完成恢复演练与独验。旧 public schema 原样保留。

本次切换须保全旧记录，清点未完成和待审批任务，验证备份可恢复。禁止连接在用库做试运行，禁止覆盖旧表、补签历史或把旧授权自动扩展到新 Profile。已有业务写入后，回退要保存并核对新增内容。

## V8 工程目录盘点（不是 Activity SQL 迁移）

旧工具、模板、Schema 及原使用说明保存在完整提交 `836487d359381b48f677517c179abfaa513bdc29`。在与当前部署隔离、精确检出此提交的只读工具副本中，用该版本的依赖，先核对 `git rev-parse HEAD`。从该副本的 `mcp/` 目录运行：

```powershell
python -B -m transition <旧工程的离线只读副本> <经核对的映射.json> <独立目录下不存在的备份名> --dry-run
```

原说明位于该提交的 `mcp/transition/README.md`。不要启动历史服务或传入在线数据、私钥或生产 DSN；不要使用 `--apply`。此命令用于 V8 工程目录与 Git 引用的只读盘点，不负责 Activity SQL 恢复。现行数据库备份与恢复仍使用本版本的 [Activity 离线迁移](activity-migration.md)。
