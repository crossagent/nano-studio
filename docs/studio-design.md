# Nano Studio 架构

[Self / Agent 入场、外部 Harness 契约及实测边界](self-agent.md)

## 从单进程到两个 MCP

| 主题 | V8 | 当前候选 |
|---|---|---|
| 启动 | Studio 同时挂载生产和执行工具 | 同一入口选择唯一角色。独立监听、令牌和进程 |
| 时间 | 项目目录里的 project.json 兼持流程与执行配置 | Project 描述一次起止目标。Pipeline 实例化为 Plan，修订产生新版本，选定版本可固化为新 Pipeline |
| 空间 | 工程根、任务子目录、Git 引用 | Repository 代表长期存储。多个 Project 能复用一个仓库，一个 Project 也能绑定多个仓库 |
| 能力 | 检查点声明资源 | 同型的 Execution Requirement 与 Validation Requirement 只声明 File、Ability 和 Ability Level |
| 现场 | Task 和执行工具由同一应用编排 | Workspace Instance 只在 Service 的进程内持有当前承接、编辑器、资源租约和源版本 |
| 验收 | 按 Git Plan 提交和证据版本回看 | 按 Project 内的 Plan 版本、提交 ID、文件版本、逐项结果回看。历史迁移保留提交哈希 |

## 运行时依赖方向

```mermaid
flowchart LR
  Human[本机操作员] -->|人工门槛| Timeline
  Host[官方 Host] -->|studio_workbench_open| Planner
  Agent[外部调度者] -->|选择任务和记录判定| Planner
  Planner -->|ServiceRequest| Agent
  subgraph P[规划与验收 MCP · 独立进程]
    Planner[temporal.tools] --> Lifecycle[temporal.lifecycle]
    Planner --> Timeline[temporal.store]
    Lifecycle --> Timeline
    Timeline --> DB[(SQLite)]
    Lifecycle --> Contracts[temporal.models]
  end
  Agent -->|明确选择服务商| Service
  subgraph S[Service MCP · 每个提供方独立进程]
    Service[spatial.tools] -->|Self：调用者及会话引用| Provider[spatial.provider]
    Service -->|Agent：任务与必要摘要| Bridge[spatial.harness]
    Provider --> WI[Workspace Instance + 租约]
    WI --> Editor[spatial.editor / Blender CPU]
    Provider --> Port[Repository 接口]
    Port --> Git[GitRepository]
  end
  Bridge -->|start / status / cancel| Harness[外部 Harness：自己的推理、工作区和签名]
  Harness -->|导出不可变版本| Repo
  Git --> Repo[(版本化 Repository)]
  Planner -.-> Wire[exchange 纯协议]
  Service -.-> Wire
  Provider -->|版本引用与签名测量| Agent
```

只有外部调度者同时连接两端。规划进程没有仓库根目录、服务商 URL、Git 客户端或编辑器。它只知道允许的 Repository ID、服务商公钥和授权用途。Service 没有写入项目时间线的接口。执行请求包含目标、约束、版本和任务关联，不能代表审批权限。能力等级描述提供者的专业能力，交付质量由 Goal 和 Criteria 判断。人工决策只能由本机操作员确认，程序检查不能替人作主。

## 部署和交付

```mermaid
sequenceDiagram
  participant P as 规划进程
  participant D as 调度者
  participant A as Service A
  participant R as Repository
  participant B as Service B
  participant C as 只读 Service C
  D->>P: task_create / task_request(work)
  P-->>D: ServiceRequest
  D->>A: service_open / service_call
  A->>R: Save 可编辑节点 V1
  A->>R: Export 交付 E1
  A-->>D: 两个 FileRef 和 ExportProof
  D->>P: task_submit，固定 Plan 版本
  D->>P: task_request(validation)
  P-->>D: 固定 E1 的请求
  D->>C: open / inspect
  C->>R: 只读 E1，核对 Git/LFS 实体
  C-->>D: 签名观察值
  D->>P: task_review，按提交时标准逐项判定
  D->>B: 后续任务从 V1 打开新的现场
  B->>R: 只读指定版本，不使用 A 的临时目录
```

本机验证为四个 HTTP 进程，分别运行规划、A、B、C。每个服务使用独立的工作目录和 Git 副本。验证脚本显式同步 Git ref 和 LFS 本体。实际多机需要运营方管理可靠的版本复制和单写权威，当前实现不自动合并多个离线写入分支。未来可在 Home、笔记本、Mac mini 上独立部署提供者。当前入口拒绝非回环调用，且未配置公网转发。

[Structurizr 部署与组件图](../architecture/workspace.dsl) · [导入边](../architecture/generated/layers.md) · [模块依赖](../architecture/generated/modules.md)

## 边界与迁移

- `temporal` 与 `spatial` 禁止互相导入。服务只复用旧基础设施的资源租约。聚合根 `server` 按角色延迟加载。旧库和业务模板保留给回归与迁移，测试夹具位于 tests/v8_fixture.py，不在生产入口注册。
- `transition` 是离线入口。历史 Plan、人工门槛与版本事实从旧项目明确映射，无法映射时报告问题。当前 Plan 与提交时 Plan 可以不同。手工改动的无提交版本不会冒充历史提交。
- 每个提交只保存 Plan 序号、文件引用、摘要、来源、观察和审核记录。签名随消息验证，无需永久保存服务请求、编辑器快照或整份 Checkpoint。Project 关闭不删除 Repository。
- 详细操作见[协议](protocol-design.md)和[迁移手册](../mcp/transition/README.md)。
