> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# Nano Studio 外部执行契约 v2

本次只定义数据结构和校验：不添加 API、工具注册、设置项、项目文件、执行调度或自动验收。外部制作尝试属于一个**现有 Task**，不是新任务或发布记录。编排者可以就是当前调用 Nano Studio 的 Agent，例如在会话里使用 ChatGPT Image，然后登记候选结果；Nano Studio 不假装已直连该工具。

## 服务的能力、执行方式和输入定义

| 字段 | 示例 | 作用 |
|---|---|---|
| `capability` | `image_generation`、`image_editing` | 服务实际能完成的制作能力，不是执行模式或执行者。示例不是已注册服务。 |
| `execution` | `{"mode":"direct"}` 或 `{"mode":"external","executor":"orchestrator"}` | 由谁执行。外部方式不接受 Endpoint、机器、凭据等字段。 |
| `input_schema` | `{"type":"object","properties":{"prompt":{"type":"string"}},"required":["prompt"]}` | 介绍服务需要哪些参数，和执行方式分开。v2 交接的**实际制作参数**只有 prompt 文本，角度、妆容等可以先描述在其中；锚点和冻结引用不是参数值，也不在此解析任意服务参数。 |

服务配置统一通过 [Studio MCP API](service-configuration.md) 写入，注册信息由 [服务目录](../mcp/infrastructure/services/registry.py)管理。[tools/services.py](../mcp/tools/services.py) 提供管理、绑定和派发入口，[派发注册表](../mcp/infrastructure/services/dispatch.py)选择执行适配器，已有旧管理器服务的执行请求由 [manager.py](../mcp/infrastructure/services/adapters/manager.py) 转发。上述入口均不读取本契约中的 `service_execution`。

## 同一任务上的交接与回传

| 版本化记录 | 内容 |
|---|---|
| `external_handoff` | `schema_version: 2`。`anchor` 含本次尝试的稳定 ID、目录登记项目 ID（如 Tripo、starcraft，等于文件夹名且不是路径）、流程、交付 ID `deliverableId`、现有任务、所选服务与能力。记录 prompt、本次明确选用的冻结输入、以及要返回的产物类型、形态、整项或分段、数量。 |
| `external_result` | `schema_version: 2`。原样引用同一个 anchor；`completed / failed / cancelled` 只说明**这次尝试**的结果。成功必须列候选文件；失败或取消不能列候选，可附说明。 |

- 冻结引用用参考 ID + 项目对象键；冻结上游产物用发布来源任务 ID + 产物类型 + 项目对象键。对象键沿用既有快照定位，不另造文件、版本或副本。请求和结果均不接受任意本机路径、URL 或源文件字节；文本提示、说明也不要复制宿主路径、密钥或原始素材。
- 成功回传的候选文件位于同一任务下的 `Output/<产物类型>/<文件>`。实际文件须先通过既有登记渠道进入任务；结果不能伪造未登记路径、把工作区之外的文件变成候选，或自己授予验收、发布权限。
- 三视图 `turnaround_sheet` 只交一张全妆带发的正侧背 PNG，交接写 `"coverage":"whole","min_files":1,"max_files":1`。其他产物可以分次交接。例如 `look_pair` 一次只做一版时写 `"coverage":"part","min_files":1,"max_files":1`，整组一次做齐写 `"coverage":"whole","min_files":2,"max_files":2`。分段回传仍受产物类型、扩展名和容量约束。回传成功不代表验收或发布。
- 有意改变制作用的输入、需求或执行人时应建另一个尝试；当前版本没有持久化尝试或防重放能力，也不生成实际运行的审计记录。

## 校验边界

[Schema/execution.py](../mcp/Schema/execution.py) 定义记录并生成 [JSON Schema](../mcp/Schema/execution/v2.schema.json)。结构校验之后必须通过 [执行校验模块](../mcp/domain/tasks/execution_contract.py) 调用 `validate_handoff` 或 `validate_receipt`，核对现行任务可编辑状态、冻结输入、输出契约和本次回传的作用域。发起和回传均不转移 Task 状态，也不调用工具、网络或文件系统。

未来 Nano Studio 适配器必须从可信目录、当前 Task、真实服务绑定和产物类型注册表组装 `TaskExecutionContext`。其中 `frozen_inputs` 必须来自**该任务当前已授权且校验过的快照**；`staged_outputs` 则是**同一任务实际登记的输出路径**。这些集合不能从请求里的声明拷贝出来。回传校验还必须读取既有、持久保存的交接记录，不信任调用者临时传入的替代锚点。锁内重新核对、持久化、重试幂等、审计、数据传输和真实执行权限由未来运行时适配器负责，当前不做。

从仓库根目录运行：

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -p test_execution_contract.py -v
```
