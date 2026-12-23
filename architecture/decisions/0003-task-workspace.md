# 0003 Task Workspace 与 Service 的职责

状态为已采纳。补充 [0002](0002-service-runtime.md)。

## 决策

**Workspace 说明从哪里继续工作，Target 说明要改什么。** Task 引用原生工程或文档，记录本次要改的对象。同一工程可供多个 Task 使用。

| 原生软件 | Workspace | Target |
|---|---|---|
| UE | `Game.uproject` | `Content/Roles/A.uasset` 中的角色 |
| Blender | `Valley.blend` | 画面左侧那一片远山 |

Target 可以是文件、原生对象名称或任务说明里的描述。外部 Agent 负责解释意图，Adapter 按软件能力定位。无法确定时报告歧义，由外部补充信息。对象描述不授予编辑权限。

工程清单由 [application.project_manifest](../../mcp/application/project_manifest.py) 管理。[Workspace](../../mcp/domain/tasks/workspace.py) 组织原生入口和编辑对象。[Task](../../mcp/application/task_store.py) 汇总输入、授权和候选，[操作权限](../../mcp/domain/tasks/operations.py) 由任务的显式目标决定。Editor View 负责展示和交互。

## 并行编辑优先使用任务副本

1. Task 选定已有源或可继续编辑的候选。Service 检查能力和容量，Adapter 按工具需要为本任务打开工作副本。
2. 保存结果留在本任务中。Creator 把候选登记在各自的 `Work/` 下。两个任务即使使用同一候选名，也不会覆盖彼此或原角色包。
3. 外部调度者或人选择采用的结果。独立核验通过即可结束。需要交付时，制作方将选定结果导出到交付任务的 `Output/`，沿用现有的核验、终审和发布流程。下游通过正式 Artifact 引用已发布的版本。保存副本无需回写共享源，也不触发发布。

副本解决各任务对同一源的编辑竞争。若工具无法隔离写入，可以拒绝并发。直接修改共享文件时，同一文件只允许一个写者。具体工具确有需要时再设计文件占用和冲突反馈。Workspace 无需预测写入文件，也不管理进程或锁。

当前 Creator 使用独立 UE 进程和任务副本。Blender 将普通保存重定向到工作副本，任意脚本仍可能写入外部文件。显式更新已登记的共享源仍须核对原版本。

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
- 任务工作区的引用不保证目标机器拥有全部依赖。禁止由文件扩展名推断跨机迁移或凭证授权。
- 活动会话的修改按任务和版本隔离。原生工具耗时操作不持有工程写锁。保存时再次验证绑定及源文件，随后只在当前任务下登记候选。
- [任务工作区测试](../../tests/test_task_workspace.py)、[会话隔离测试](../../tests/test_creator_service.py)、[接入点选择测试](../../tests/test_service_registry.py)和[云端执行测试](../../tests/test_cloud_video.py)覆盖这些边界。
