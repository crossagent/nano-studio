# 规划端与工作端；两种 Agent 角色

规划层回答「需求是什么、交了什么、按哪版标准审核」，执行层回答「我能做什么、这次工作处于什么状态、实际交付哪个版本」。只有外部调用 Agent 对照需求选择能力提供者，系统没有中心匹配器或 Service 业务实体。

## 运行时依赖方向

```mermaid
flowchart LR
  H[人 / 宿主中的只读工作台] -->|认证 HTTPS| P[Temporal Scheduling MCP]
  D[调用 Agent / 调度] -->|冻结工作或审核身份并提交事实| P
  P --> J[Project]
  J -->|创建时登记仓库名| G[(Git / LFS: 文件版本)]
  J -->|0..N| C[Activity: 有明确目的的讨论记录]
  C -->|0..N 条| M[成员: discussion / scheduler / work / validation]
  M -->|引用一个；同一 Thread 可被多个 Activity 引用| TH[原生 Thread: Harness / scope / native ID]
  TH -.对话和上下文由宿主管理.-> IM[IM / 原生会话]
  J --> L[Plan / Checkpoint]
  L -->|显式创建| T[Task / Attempt]
  P --> DB[(持久 PostgreSQL)]
  D -->|工作或验收 / 共用 agent_*| A[本地 Agent MCP]
  A -->|Self: 工具证据| W[原生现场 / 只读观察或编辑]
  A -->|external: 选择的角色| X[独立 Harness 的原生会话]
  A -->|work| MK[Working Agent: 保存源和导出]
  A -->|validation| VA[Validation Agent: 按冻结标准逐项判断]
  MK -->|写入固定版本| G
  VA -->|只读提交版本| G
```

**执行者、工作环境、上下文分别确定**。工具端的签名身份不是当前推理者：Dot 自己工作就使用原 Dot 会话；给另一个 Agent 时，由调用方选定 Activity 及其中必要的 Thread 引用，对方在自己选择的现场完成任务。详见[三项边界](self-agent.md)。

本地工具现场由 `spatial.provider` 管理实例、revision、资源锁、编辑器和过期；`spatial.editor` 与 Repository 端口是技术边界。独立工作端点只委托其唯一已配置的 Harness，桥接进程不分配重复 workspace。每个端点只有一个执行身份和一组预先授权的仓库。两种部署共享 `agent_*` 协议；选择工作与验收角色时固定 Self 或外部身份；WorkRequest 不携带模型品牌、对话或机器路径。规划过程不启动执行进程，也不接触仓库路径或私钥。Blender 本机能力已实现，UE CLI/MCP 等可以在授权执行环境中使用；本版本不虚报未配置能力。

## 部署和交付

```mermaid
sequenceDiagram
  participant D as 调用 Agent
  participant P as 规划 / 验收端
  participant W as 选定 Working Agent
  participant R as 版本仓库
  participant V as 选定 Validation Agent（可为 Self）
  D->>P: task_create(..., routing, activity?) 绑定调度会话及两角色
  D->>P: task_request(work)
  P-->>D: WorkRequest
  opt 外部交接
    D->>P: task_prepare_handoff(选定 Activity 及其具体 Thread 引用)
    P-->>D: 冻结的 WorkRequest + 引用
  end
  D->>W: agent_describe / agent_accept（外部先查 Thread 可读性）
  W->>R: 保存源版本；导出交付版本
  D->>W: agent_deliver
  W-->>D: ExportProof[]
  D->>P: task_submit
  D->>P: task_request(validation)
  opt 外部验收交接
    D->>P: task_prepare_handoff(选定 Activity 及其具体 Thread 引用)
    P-->>D: 冻结的 WorkRequest + 引用
  end
  D->>V: 接受冻结版本和标准；外部须先解析选定 Thread，失败即报错
  Note over P,V: 规划不读取或复制聊天、不自动生成摘要、不替换 Harness
  V->>R: 读取指定提交和 LFS 字节
  V-->>D: 检查证据 + 逐项判定（external 附 AgentAttestation）
  D->>P: task_review（原 Plan、逐项判定）
```

工作型 Agent 不是审批者；人的门槛只允许本机交互操作员确认。保存不等于导出，导出不等于发布；Project 关闭不删除 Repository。旧提交的 provider 字段仍是证据签名身份，不是 Service 对象；改签或改 JSON 会破坏持久证明。

## 边界与迁移

`server` 按配置组合 `temporal` 或 `spatial`，两者互不导入。`exchange` 只表达数据。旧 V8 源码留作历史只读迁移与回归，不注册到生产工具列表，也不打入双进程运行包。旧时间线由显式工具从快照复制到空 PostgreSQL，逐行核对，不重签历史。参见[离线发布与回滚](working-agent-release.md)、[模块图](../architecture/generated/modules.md)、[Structurizr](../architecture/workspace.dsl)与[旧档迁移](../mcp/transition/README.md)。

## Project → Activity ↔ Thread：讨论记录不是生产计划

Project 可以有多个 Activity，每个 Activity 以 purpose 记录明确的讨论目的，并关联多个原生 Thread；同一原生 Thread 可同时关联多个 Activity。Activity 与 Git 仓库没有关系：仓库地址、Git/LFS 状态和文件版本不构成 Thread 身份。每个 Thread 使用完整的 (Harness, scope, native session/thread ID) 区分身份；相同编号在不同宿主或作用域代表不同线程。PostgreSQL 用独立关系保存 Activity、成员及其各自的去重角色，不改写旧项目正文。

例如 Codex 在自己的 Thread 安排任务、自行完成工作，交给 Antigravity 的另一个原生 Thread 审核。对于显式关联该 Activity 的 Task，前者只有一条成员记录、同时标记 scheduler/work，后者作为 validation 成员加入；不是用后者替换前者。如果原有需求讨论属于第三个 IM Thread，它也留在该 Activity 中。调度者可手工登记讨论引用；这不证明作者身份，不添加生产角色。外部执行与验收必须按已签署的请求、实际会话、可信 Harness/作用域逐项验证，成功记录任务事实时在同一事务加入对应 Activity 成员；失败不留下角色。Self 在同一原生线程自检不冒充独立验收。

`project_start` 不登记初始 Thread。通过 `activity_create(project,activity,purpose)` 与 `activity_add_thread(project,activity,thread)` 显式创建活动、关联讨论成员；这些操作不产生 Plan 修订、Checkpoint 或 Task。Task 只通过版本化 Plan 的 Checkpoint 显式创建；是否关联 Activity 由 `task_create(...,activity?)` 明确指定，旧任务通过 `task_select_agents(...,activity?)` 仅在显式指定时关联。历史记录中未记 Activity 或原生会话时不凭 provider、仓库位置、聊天内容或工作区推断补填。外部交接只接受选定 Activity 中具体的 Thread；缺失或未授权时明确拒绝。没有另一份聊天副本、模型缓存、长期 workspace ID 或自动调度。
