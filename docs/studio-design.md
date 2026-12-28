# Nano Studio 领域边界

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

## 标准、执行与事实

```mermaid
flowchart TB
  subgraph Nano["Nano · 规划与事实记录"]
    J[Project] -->|仅引用| R[Repository ID]
    J --> A[Activity · 沟通背景]
    A -.可选讨论来源.-> H[原生 Thread 引用]
    A -->|零或多个独立计划| P[Plan · 独立版本]
    P --> C[Checkpoint · 目标 / 标准 / 文件用途 / 依赖]
    C --> E[executionRequirement.criteria · 制作标准]
    C --> VCriteria[validationRequirement.criteria · 验收标准]
    E -->|仅 work| WR[制作请求]
    VCriteria -->|仅 validation · 提交版本| VR[验收请求]
    P -->|选定已通过的版本| L[Pipeline]
    L -.可选模板.-> P
    T[Task · 状态 / 文件绑定] -->|对齐| C
    T --> S[提交 · 版本 / 证据 / 验收结果]
    S -->|提交时版本| P
    G[Settings · 共享 Profile 目录]
    UI[只读工作台 · Project / Activity / Plan / Task] --> J
    V[鉴权浏览器工作台] -->|同四页，按授权范围投影| T
    UI --> G
    UI --> T
  end
  D[外部总调度 Agent] -->|查询| G
  Planner[Planner] -->|维护标准| P
  D -->|登记事实| T
  D -->|原生调用或直接 send| X[执行 Agent · Worker Harness]
  X -->|直接使用| ET[Editor MCP · Blender / Unreal 等]
  X -->|直接使用| NT[已安装原生工具]
  WR -->|冻结后交付| X
  VR -->|冻结后交付| X
  X -->|Prepare / Init| W[本机 Working Tools]
  W -->|读写固定版本| F[(Git / LFS)]
  W -->|签名回执| X
  X -->|既有产物独验| U[本机 Validation Tools]
  U -->|只读固定版本，显式合入通过的制作差异| F
  X -->|交付或说明失败| D
```

**规划、调度、生产分开。** Planner 编辑 Plan 和 Checkpoint 的标准。调用方为每次实际工作或验收请求选择匹配的工具能力；这不产生派单记录，也不改变标准。外部总调度 Agent 管理原生会话、实际可用性、资源安排和重试。Nano 不查询其他机器，不分配模型、额度、工作区或会话，不同步 Harness 运行状态。Profile 是操作员维护的能力说明。多个 Thread、多个 Workspace 或多台可达机器都不会生成新 Profile。

## 人机界面归属

规划端 `studio_workbench_open` 与鉴权 `GET /workbench` 共用独立四页。Project 展示项目目标，逐项进入 Activity；Activity 展示沟通背景、授权的 Thread 引用（仅 harness/scope/session）与零至多个独立 Plan；Plan 展示 Checkpoint DAG、制作/验收标准与关联 Task 入口；Task 单独展示可筛选的登记状态、文件版本、交付和验收结果。Checkpoint 不是第五个一级页。鉴权浏览器维持原有较窄投影，不含原生 Thread；它与 MCP App 的页面导航一致，但不扩大数据权限。待制作、待验收仅表示记录阶段，不跟踪实际 Agent 在线执行。外部 Worker Harness 可以直接使用 Editor MCP（如 Blender、Unreal）和原生工具；它们不归 Nano 调度，也不是 Working Tools 的统一软件代理。Working Tools（MCP）若配置了专用编辑能力，其 EditView 只呈现该工作区的操作；针对固定提交的检查与 ValidationView 属于 Validation Tools（MCP）。两类界面不是规划端的软件派发入口。各工具端点必须遵循本角色的请求契约。

### 前端目录

| 角色 | 源码与边界 | 职责定位 |
|---|---|---|
| Planning MCP | `mcp/planning/` · [planning/app](../mcp/planning/app/) | 标准、版本、任务事实与只读工作台 |
| Working Tools (MCP) | `mcp/working/` · [working/app](../mcp/working/app/) | 标准 Git 交付流程底座（`tool: "working"`）。Git 不是能力集条目；具体制作能力归外部 Worker Harness 直接调用的 Editor MCP 与原生工具 |
| Validation Tools (MCP) | `mcp/validation/` · [validation/app](../mcp/validation/app/) | 固定版本观测、报告和显式合并（`tool: "validation"`）+ 进程内验证能力模块（如 `ue_level_validation`）。无嵌套 MCP |

各角色独立维护页面、脚本和样式。页面通过本角色的 MCP 工具读取数据，不跨目录引用业务代码。原生编辑器、媒体解析和验收逻辑留在对应本机工具一侧。

规划端由 [workbench.py](../mcp/planning/workbench.py) 将静态资源内联成完整文档。MCP 和鉴权浏览器共用工作台模板，后者单独注入快照和 nonce。公开首页只内联自己的样式。新增规划端资源时同步检查 Dockerfile、.dockerignore 和 [云端打包清单](../ops/cloud/stage_starter.py)。[本机发行包](../ops/working_agent_release.py) 按各角色目录收录 HTML、CSS 和 JS。

## 代码职责

| 变化 | 修改位置 | 保持稳定的边界 |
|---|---|---|
| 标准、逻辑输入输出、依赖 | `planning/models.py` | Plan 不认识 Repository 路径、实际版本、编辑器操作与执行者 |
| 具体文件匹配与工作请求 | `planning/bindings.py` | 文件按 slot 对齐，申请工作时才适配具体源文件和交付 |
| 工作状态、提交、校验、人工门槛 | `planning/lifecycle.py` | 签名验证与审批独立，实际结果属于 Task |
| 版本及原子写入 | `planning/store.py` | 每个 (project, planId) 独立，历史标准与当前任务分开查询 |
| Settings | `planning/config.py` 中的 Profile 配置与 `planning/registry.py` | 手工配置和只读筛选，无运行时注册表 |
| MCP 与只读视图 | `planning/tools.py`、`planning/workbench.py` | MCP App 和网页共用四页模板，按各自原投影/授权范围只读导航 |
| 原生编辑与租约 | `working/workspace.py` 和各 Editor | 工作区可短暂复用，实例句柄、revision、锁和清理都在本机 |
| 跨端凭据 | `exchange.py` | 按角色验签 Init、交付证明和逐条验收结果 |

## 版本与审批

Planner 和管理工作台查看两组标准。Agent 的 WorkRequest 只有一组 criteria，对当前阶段生效。同一 Agent 可在同一会话和工作空间顺序切换职能，验收只读固定交付物。拒绝后可在原 Task 上更新并返回制作。验收决定逐项匹配提交时的验收标准。修改任一角色的标准会产生新 Plan 版本。旧提交的审核依据和已签证据保持原样。旧记录只有验收标准时，工作台标示缺少制作标准，须通过新版本补齐才能开工。

Task 的工作请求固定创建时版本。提交时在同一事务内比较当前检查点与完整上游依赖的标准。无关修改保留原请求及签名，提交历史另记实际提交版本。相关标准改变后，进行中的原任务不能提交旧证据，工作台提示重新对齐。已经提交的内容继续依据提交版本审核，返工时可用 task_update 在原 ID 上重绑文件和前置依赖，更新后须使用新请求与签名。

上游结果须来自同一 Plan、对应检查点且已获批准。指定 `upstream` 的输入必须精确匹配其交付槽和版本。受保护的检查点、逻辑交付和传递审批门槛不能通过普通换版移除，绑定真实文件时还校验受保护目标冲突。人工审批只在本机操作员界面进行。只有每个检查点都有相容且已批准的结果，才可显式升格该版本，模板只保存标准。

## 隐私与单向汇报

Activity 只登记可选讨论引用。总调度者在 Nano 外处理执行者、交接正文、模型和工作上下文。任务仅保存此次生产或验收的文件、状态和签名事实。复用同一个工具或切换到另一个获授权的验收工具，遵循相同的准入规则。签名证明的是工具对本次请求的观测和判定，不能证明使用了哪个人、会话或模型。

```mermaid
stateDiagram-v2
    [*] --> active: 新制作
    [*] --> pending: 提交已有固定产物
    active --> pending: 实际 Deliver 与该工具 Init 一起签验
    pending --> success: 调度者在收尾完成后汇报通过且无需人工
    pending --> human: 签名通过，待人工
    pending --> rejected: 签名不通过
    human --> success: 人工批准
    human --> rejected: 人工拒绝
    active --> fail: 总调度明确终结
    pending --> fail: 总调度明确终结
    human --> fail: 总调度明确终结
    rejected --> fail: 总调度明确终结
    success --> [*]
    fail --> [*]
```

工作台和查询使用短时 PostgreSQL REPEATABLE READ READ ONLY 快照，不进入写入方 advisory 锁队列；多次 SELECT 看到同一版本。写入仍在同一互斥事务内核验版本、签名、幂等与审批。只记录结果，不记录 Agent 的接单、换人或实时工作阶段。

管理员以已有规划 bearer 请求 GET /workbench。首页返回授权仓库范围内的所有项目和活动，汇总进行中的任务，可进入各计划、检查点和提交。单项目 Basic 只返回指定项目，网页不包含原生讨论引用、签名原文、配置或操作员备注。刷新重新读取已登记数据。

[协议和示例](protocol-design.md) · [配置范本](profile-settings.md) · [切换前决策](activity-cutover.md)
