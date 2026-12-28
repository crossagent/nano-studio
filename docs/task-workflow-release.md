# 冻结版本的验证与切换

## 离线准备

- 核对独验通过的 commit 与 tree。先阅读[数据范围](protocol-design.md#上线范围)和[规划端配置](render-planning.md)。仅在获准的维护窗口切换。预留旧镜像、配置、密钥版本、Git refs、LFS 对象和可恢复数据库备份。
- `python -B ops/task_workflow_release.py stage-code <repo> <full-commit> <new-absolute-directory>` 提取指定版本的运行文件。分目录准备 Python 3.13 依赖、本机私有配置和控制脚本。禁止把本机签名凭据交给规划端。无需复制创作工程。
- 规划配置按 [Profile 范本](profile-settings.md) 更新。publicKeys 只填 Base64 Ed25519 公钥列表，私钥仅由本机 Task Workflow 读取。所有端点须同步使用同一版 exchange.py。签名格式保留。重新生成本机配置，仅保留 role、root 和 repositories。独立工具不随工作流安装。
- 将 STUDIO_TEST_POSTGRES_DSN 设为隔离测试 PostgreSQL，PYTHONPATH 指向 tests。可选 STUDIO_TEST_PACKAGED_APP 指向本次包内 app。运行 `python -B -m unittest -v test_task_closure_stdio test_workflow_workspace test_agent_mcp test_temporal test_split_mcp.Split.test_text test_native_validation test_cloud_transport test_render_ingress`。使用临时密钥、本机回环、合成文件和独立测试 schema，无需运行实际模型或 UE。

## Task 一次性迁移

在已停写的隔离 PostgreSQL 恢复库上演练。老的单计划数据库先按[历史数据迁移](activity-migration.md)处理。已有多计划库若需要[标准迁移](checkpoint-cutover.md)，先完成该步骤。设置 STUDIO_MIGRATION_TARGET_DSN 指向本地恢复库，显式指定业务 schema。

1. 用 `python -B -m ops.task_cutover --schema <schema>` 演练，默认回滚整个事务。检查任务清单和备份。仍绑定旧会话或缺少有效文件绑定的未结记录会阻止转换，先核实原始事实。
2. 在隔离恢复库执行同一命令并加 `--apply`。转换在一次事务内锁定 tasks，按原主键和序号完整保存 body TEXT 到 task_archive。重复执行通过已验证的 task_state 约束识别已转换的库，返回零行。未切换的旧数据会阻止新版启动。
3. 逐项核对原文、文件版本、签名和审批。active 进入 working，pending 和 human 进入 validating，rejected 以新尝试回到 working。原 success 与 fail 保留，旧失败原因不推断为取消。历史导入记录从 tasks 分出到 task_history，通过 project_get.history 读取。旧签收用原始公钥及原版协议离线核验。未收尾的制作通过记录须重新验收和收尾。无法核对工作引用时先核实 Git 和 LFS，必要时 task_update 重新绑定交付。

## 获准后切换

1. 暂停写入并处理本机未保存内容。在旧备份副本检查授权记录与恢复结果，禁止丢弃旧任务。历史版本数据见[历史数据迁移](activity-migration.md)。
2. 保持规划服务原有连接、身份和 schema 设置，更新匹配镜像和私密配置。使用受控的本机启动方式重载 Task Workflow。云端只有 Planning。
3. 先以已授权客户端验证 initialize、tools/list、项目与工作台。核对 GET /workbench 的管理员与单项目范围。确保旧工具名不可用，Task Workflow 只暴露 init_workspace、get_workspace_info、destroy_workspace、transition、deliver、finish、cancel。
4. 只有对应原生工具完成独验后才登记真实任务并放开业务写入。模型、会话分配和验证先后次序由外部确定。

## 回滚

业务写入前可停止候选，恢复原镜像、匹配的配置与控制脚本，再核对原服务只读结果。新任务已经写入后，暂停写入，保全两端备份和文件版本，逐项核对后另定前滚或迁移。禁止逆向覆盖、删除历史或重新签名。
