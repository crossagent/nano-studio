# Nano Studio 领域边界

PostgreSQL 是 Plan、Pipeline、Checkpoint 与 Task 管理事实的唯一来源。Git / LFS 只保存创作文件与交付物的版本。可通过 `pipeline_get(pipeline)` 读取模板 JSON，按需由调用方导出，无需提交 Git 或同步两份数据。

## 标准、执行与事实

```mermaid
flowchart TB
  subgraph Nano["Nano · 规划与事实记录"]
    J[Project] -->|仅引用| R[Repository ID]
    J --> A[Activity · 目的]
    A -.可选讨论来源.-> H[原生 Thread 引用]
    A -->|显式启动多个| P[Plan · 独立版本]
    P --> C[Checkpoint · 目标 / 用途 / 能力 / 依赖]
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
    UI[只读 MCP App] --> J
    V[可选单项目只读网页] -->|相同投影| T
    UI --> G
    UI --> T
  end
  D[外部总调度 Agent] -->|查询| G
  Planner[Planner] -->|维护标准| P
  D -->|登记事实| T
  D -->|原生调用或直接 send| X[Working / Validation Agent]
  WR -->|冻结后交付| X
  VR -->|冻结后交付| X
  X -->|Prepare / Init| W[本机 Workspace Provider]
  W -->|读写固定版本| F[(Git / LFS)]
  W -->|签名回执| X
  X -->|既有产物独验| U[本机原生 Validation MCP]
  U -->|只读固定版本| F
  X -->|交付或说明失败| D
```

**规划、调度、生产分开。** Planner 编辑 Plan 和 Checkpoint。外部总调度 Agent 管理原生会话、实际可用性、资源安排和重试。Nano 不查询其他机器，不分配模型、额度、工作区或会话，不同步 Harness 运行状态。Profile 是操作员维护的能力说明。多个 Thread、多个 Workspace 或多台可达机器都不会生成新 Profile。

## 代码职责

| 变化 | 修改位置 | 保持稳定的边界 |
|---|---|---|
| 标准、逻辑输入输出、依赖 | `temporal/models.py` | Plan 不认识 Repository 路径、实际版本、编辑器操作与执行者 |
| 具体文件匹配与工作请求 | `temporal/bindings.py` | 文件按 slot 对齐，申请工作时才适配具体源文件和交付 |
| 工作状态、提交、校验、人工门槛 | `temporal/lifecycle.py` | 签名验证与审批独立，实际结果属于 Task |
| 版本及原子写入 | `temporal/store.py` | 每个 (project, planId) 独立，历史标准与当前任务分开查询 |
| Settings | `server.py` 中的 Profile 配置与 `temporal/registry.py` | 手工配置和只读筛选，无运行时注册表 |
| MCP 与只读视图 | `temporal/tools.py`、`temporal/workbench.py` | 页面只读投影，切换项目仍调用同一 App 工具 |
| 原生编辑与租约 | `spatial/provider.py` 和各 Editor | 工作区可短暂复用，实例句柄、revision、锁和清理都在本机 |
| 跨端凭据 | `exchange.py` | Init、导出、观察与外部会话声明各自独立验证 |

## 版本与审批

Planner 和管理工作台查看两组标准。Agent 的 WorkRequest 只有一组 criteria，对其所选角色生效。验收决定逐项匹配提交时的验收标准。修改任一角色的标准会产生新 Plan 版本。旧提交的审核依据和已签证据保持原样。旧记录只有验收标准时，工作台标示缺少制作标准，须通过新版本补齐才能开工。

Task 的工作请求固定创建时版本。提交时在同一事务内比较当前检查点与完整上游依赖的标准。无关修改保留原请求及签名，提交历史另记实际提交版本。相关标准改变后，进行中的原任务不能提交旧证据，工作台提示重新对齐。已经提交的内容继续依据提交版本审核，退回后须重新检查兼容性。

上游结果须来自同一 Plan、对应检查点且已获批准。指定 `upstream` 的输入必须精确匹配其交付槽和版本。受保护的检查点、逻辑交付和传递审批门槛不能通过普通换版移除，绑定真实文件时还校验受保护目标冲突。人工审批只在本机操作员界面进行。只有每个检查点都有相容且已批准的结果，才可显式升格该版本，模板只保存标准。

## 隐私与单向汇报

Activity 仅登记主动加入的讨论引用。Task 可在没有 Thread、Agent 或 Workspace 字段时创建、拒绝或失败。Self 对原生调用身份做任务范围摘要绑定，外部签名保留验证所需的不透明引用。原文仅沿宿主直接交接，任务库不收取会话正文。已初始化的请求可以登记承接，最终仍要验证完整交付证据。系统不会从超时推断成功、失败或释放资源。

[协议和示例](protocol-design.md) · [配置范本](profile-settings.md) · [切换前决策](activity-cutover.md)
