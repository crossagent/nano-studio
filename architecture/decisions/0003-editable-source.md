# 0003 Editable Source 与 Service Workspace 的职责

状态为已采纳。补充 [0002](0002-service-runtime.md)。

## 决策

**Task 说明从哪里继续，Service 负责怎样执行。** 继续编辑已有内容时，入口是任务声明的 Editable Source。项目登记源使用 `fileId` 和绑定时的 `gitCommit`，任务内源使用本任务的相对引用。当输入已经冻结，文件身份与 Git 提交一起确定内容。一次提交可以含多个源，单凭提交号无法选择角色。

| 场景 | Task 声明 | Adapter 准备 |
|---|---|---|
| UE Creator | 登记角色包及其原生工程线索 | 校验所属工程，检出隔离的 UE 工程并打开角色 |
| Blender | 本任务的场景源或候选，允许从空场景新建 | 按原生引用规则打开，普通保存重定向到副本 |
| 远端服务 | 契约要求的输入和参数 | 按服务需要准备远端目录、上传或直接执行 |

[工程清单](../../mcp/application/project_manifest.py)管理工程事实。[可编辑源查询](../../mcp/domain/editable_sources/bindings.py)列出授权范围内的源和原生入口。[任务查询](../../mcp/application/task_store.py)汇总输入、[操作权限](../../mcp/domain/tasks/operations.py)和候选。Editor View 负责展示。要改哪个局部写入任务说明或原生操作参数，流程生产目标仍由 `target_id` 选择。

## 归属

Pipeline 声明 AssetType 与组件检查点，工程登记具体源文件。Task 只保留类型和可选的登记源引用。验收按任务留存，进度按类型和可选文件计算。Artifact 由交付任务发布。原有独立 Asset 实例层及其 ID 已移除。

Workspace 属于 Service 的执行环境。Adapter 决定是否需要隔离副本、如何定位原生工程、怎样准备依赖以及何时回收。任务、源和 Workspace 无需一一对应。

## 本机工作副本

1. 本机 Creator 和 Blender 按需调用 [Git 存储](../../mcp/infrastructure/storage/worktrees.py)。Adapter 直接将任务的入口文件版本放入副本。Blender 解析相对引用，Creator 使用原有的 UE 工程准备流程。此处只固定入口，其他依赖仍取决于当前环境。相同输入允许多个独立的 detached Worktree。Task 与副本没有一一对应关系。
2. Git 通过 `refs/studio/worktrees/` 保留可恢复的提交。工作副本和其绑定由 Service 管理，任务清单无需保存 Worktree ID 或分支。回收副本可丢弃未登记过程文件。服务拒绝清理正在使用的副本或尚未固定的登记候选。恢复边界见[操作说明](../../docs/service-configuration.md#本机工作副本的回收与恢复)。
3. Creator 保存角色候选后由人或外部调度者决定是否采用。需要交付时，制作方把选定内容导出至交付任务的 `Output/` 并按原有流程核验、终审和发布。无需合并任务分支。

工作副本只能隔离副本内的写入。外部依赖仍可能共享，Blender 脚本也可以访问其他文件。显式更新登记源须核对原版本。无法隔离的操作可以拒绝并行。

## 执行位置与连续性

| 问题 | 事实来源 |
|---|---|
| 外部选择什么能力 | 工具槽所绑定的 Service 和任务的显式目标 |
| 从哪里执行 | Service 选定的 Endpoint，Adapter 校验实际资源 |
| 如何继续未保存的编辑 | 当前任务的 Session 和修订号 |
| 如何恢复异步执行 | 现有 Run 的请求标识、执行记录和原服务绑定 |

一个 Endpoint 可以服务多个任务，不能单靠地址或进程号标识编辑状态。Service 在派发前选择可用入口。一旦执行，就不自动换入口重放。保留 `dispatch` 作为统一执行入口。无需另立 Router、Server 或独立的 Workspace 注册表。

## 约束与验证

- 只有可访问本次资源、符合相同契约且有额度的接入点才可承接请求。没有合格入口时报告失败，外部决定是否等待或调整服务。
- 可编辑源的引用不保证目标机器拥有全部依赖。禁止由文件扩展名推断跨机迁移或凭证授权。
- 活动会话的修改按任务和版本隔离。原生工具耗时操作不持有工程写锁。保存时再次验证绑定及源文件，随后只在当前任务下登记候选。
- [可编辑源测试](../../tests/test_editable_sources.py)、[会话隔离测试](../../tests/test_creator_service.py)、[接入点选择测试](../../tests/test_service_registry.py)和[云端执行测试](../../tests/test_cloud_video.py)覆盖这些边界。
