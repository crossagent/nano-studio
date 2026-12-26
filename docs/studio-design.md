# 两个 MCP，一个执行角色

规划层回答「需求是什么、交了什么、按哪版标准审核」，执行层回答「我能做什么、这次工作处于什么状态、实际交付哪个版本」。只有外部调用 Agent 对照需求选择能力提供者，系统没有中心匹配器或 Service 业务实体。

## 运行时依赖方向

```mermaid
flowchart LR
  H[人 / MCP App] -->|查看与审核| P[Planning MCP]
  C[调用 Agent，例如当前 Dot] -->|取需求、提交交付与逐条结论| P
  P --> T[temporal: Task / Plan / Checkpoint]
  T --> DB[(SQLite 历史)]
  C -->|发现、接受、查询、取消、收取| A[Working Agent 的执行 MCP]
  A --> W[执行所有者：自己的 workspace / lease / tools]
  W --> G[(Repository: 固定 Git/LFS 版本)]
  W --> E[原生编辑器 / CLI / MCP 工具]
  A -.同一契约的独立部署.-> X[独立 Harness: 自己的会话及工作现场]
  X --> G
  P -.协议.-> K[exchange: WorkRequest / ExportProof / Inspection]
  A -.协议.-> K
```

**执行者、工作环境、上下文分别确定**。工具端的签名身份不是当前推理者：Dot 自己工作就使用原 Dot 会话；给另一个 Agent 时，由调用方组织必要上下文，对方在自己选择的现场完成任务。详见[三项边界](self-agent.md)。

本地工具现场由 `spatial.provider` 管理实例、revision、资源锁、编辑器和过期；`spatial.editor` 与 Repository 端口是技术边界。独立工作端点只委托其唯一已配置的 Harness，桥接进程不分配重复 workspace。每个端点只有一个执行身份和一组预先授权的仓库。两种部署共享 `agent_*` 协议；没有通过请求选择 Self、模型品牌或机器的分支。规划过程不启动执行进程，也不接触仓库路径或私钥。Blender 本机能力已实现，UE CLI/MCP 等可以在授权执行环境中使用；本版本不虚报未配置能力。

## 部署和交付

```mermaid
sequenceDiagram
  participant D as 调用 Agent
  participant P as 规划 / 验收端
  participant W as 选定 Working Agent
  participant R as 版本仓库
  participant V as 独立只读验收者
  D->>P: task_request(work)
  P-->>D: WorkRequest
  D->>W: agent_describe / agent_accept
  W->>R: 保存源版本；导出交付版本
  D->>W: agent_deliver
  W-->>D: ExportProof[]
  D->>P: task_submit
  D->>P: task_request(validation)
  D->>V: 接受冻结版本、独立检查
  V->>R: 读取指定提交和 LFS 字节
  V-->>D: Inspection
  D->>P: task_review（原 Plan、逐项判定）
```

工作型 Agent 不是审批者；人的门槛只允许本机交互操作员确认。保存不等于导出，导出不等于发布；Project 关闭不删除 Repository。旧提交的 provider 字段仍是证据签名身份，不是 Service 对象；改签或改 JSON 会破坏持久证明。

## 边界与迁移

`server` 按配置组合 `temporal` 或 `spatial`，两者互不导入。`exchange` 只表达数据。旧 V8 源码留作历史只读迁移与回归，不注册到生产工具列表，也不打入双进程运行包。旧时间线无需改写；生产切换只创建一致快照和新的操作员配置。参见[离线发布与回滚](working-agent-release.md)、[模块图](../architecture/generated/modules.md)、[Structurizr](../architecture/workspace.dsl)与[旧档迁移](../mcp/transition/README.md)。
