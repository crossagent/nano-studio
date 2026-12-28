# 冻结版本的验证与切换

## 离线准备

- 核对独验通过的 commit 与 tree。先阅读[数据范围](protocol-design.md#上线范围)和[规划端配置](render-planning.md)。仅在获准的维护窗口切换。预留旧镜像、配置、密钥版本、Git refs、LFS 对象和可恢复数据库备份。
- `python -B ops/working_agent_release.py stage-code <repo> <full-commit> <new-absolute-directory>` 提取指定版本的运行文件。分目录准备 Python 3.13 依赖、本机私有配置和控制脚本。禁止把本机签名凭据交给规划端。无需复制创作工程。
- 规划配置按 [Profile 范本](profile-settings.md) 更新。去掉旧 attestors、会话入口和工作区绑定。Task Workflow 工具公钥在 providers 按模式授权。所有端点须同步使用同一版 exchange.py。签名格式和工具入参已变更。
- 将 STUDIO_TEST_POSTGRES_DSN 设为隔离测试 PostgreSQL，PYTHONPATH 指向 tests。可选 STUDIO_TEST_PACKAGED_APP 指向本次包内 app。运行 `python -B -m unittest -v test_task_closure_stdio test_provider_stdio test_agent_mcp test_temporal test_split_mcp.Split.test_text test_native_validation test_cloud_transport test_render_ingress`。使用临时密钥、本机回环、合成文件和独立测试 schema，无需运行实际模型或 UE。

## 获准后切换

1. 暂停写入并处理本机未保存内容。在旧备份副本检查授权记录与恢复结果，禁止丢弃旧任务。历史版本数据见[历史数据迁移](activity-migration.md)。
2. 保持规划服务原有连接、身份和 schema 设置，更新匹配镜像和私密配置。使用受控的本机启动方式重载工作端。云端只有 Planning。
3. 先以已授权客户端验证 initialize、tools/list、项目与工作台。核对 GET /workbench 的管理员与单项目范围。确保旧工具名不可用，Task Workflow 的 Init、Transition、Save、Deliver、Finish、Cancel 与本机能力一致。
4. 只有对应原生工具完成独验后才登记真实任务并放开业务写入。模型、会话分配和验证先后次序由外部确定。

## 回滚

业务写入前可停止候选，恢复原镜像、匹配的配置与控制脚本，再核对原服务只读结果。新任务已经写入后，暂停写入，保全两端备份和文件版本，逐项核对后另定前滚或迁移。禁止逆向覆盖、删除历史或重新签名。
