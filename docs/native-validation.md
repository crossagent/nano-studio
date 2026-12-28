# 既有产物验收与鉴权项目首页

## 两个关卡的登记

总调度在 Nano 外安排同一或不同 Agent。每个关卡分别提交 Task 和固定文件。计划登记一次，可有两个独立的检查点。以下字段用于已接通 `ue_level_validation` 的原生工具，能力名称、等级和验收标准必须先与本机及项目核实。通用 artifact_review 只检查文件，不能出具 UE 的原生结论。

以 `python -B ops/review_mcp.py <工具名>` 调用一次 MCP，JSON 参数从标准输入读取。规划工具使用既有 STUDIO_CLOUD_HOST 和 STUDIO_MCP_TOKEN，本机工具使用 STUDIO_VALIDATOR_PORT 和 STUDIO_LOCAL_TOKEN。保持两个私有环境隔离。下列 Python 示例中 `invoke` 表示调用方已有的单次工具调用，文件由调用方准备。不要把真实凭据、密钥、会话正文或文件内容写入任务。

```python
# repository 为已授权的逻辑仓库 ID。两项 levels 各含 id、goal、criteria、file 和完整 version。
project = "CausalStage"
activity = "level-review"
plan_id = "level-content"
invoke("project_start", project=project, goal="关卡内容验收", repositories=[repository])
invoke("activity_create", project=project, activity=activity, purpose="核验两个指定版本的关卡")
checkpoints = [dict(id=x["id"], goal=x["goal"], human=False,
    validationRequirement=dict(criteria=x["criteria"]),
    outputs=[dict(slot="level", purpose="待检查的关卡", formats=["umap"])]) for x in levels]
plan = invoke("plan_start", project=project, activity=activity, planId=plan_id,
              plan=dict(checkpoints=checkpoints))
for x in levels:
    ref = dict(repository=repository, file=x["file"], version=x["version"])
    task = invoke("task_submit_artifacts", project=project, planId=plan_id,
                  checkpoint=x["id"], version=plan["version"],
                  files=dict(artifacts=dict(level=ref)), prerequisites={})
    target = dict(project=project, task=task["id"])
    request = invoke("task_request", **target, mode="validation", ability="ue_level_validation", abilityLevel=1)
    # 调用方分别保留 target 和 request，按本机流程进行验证。
```

已存在项目、活动或计划时先通过 `studio_workbench_open` 和 `plan_get` 读回并使用相应 ID 与版本，勿重复创建。提交响应不明时先读回 Task 列表。文件必须属于项目仓库，使用完整 Git commit，读取 LFS 实体。源文件和交付目标只存在于实际 Task。工作端初始制作与单独验收的完整流程见[协议](protocol-design.md)。

## 本机入口和签名

使用和规划端相同的 [exchange.py](../mcp/exchange.py)。规划配置中 `providers` 授权该工具的公钥和 validation 模式。无需注册 Agent 或 Thread。仅向本机进程注入 STUDIO_SIGNING_KEY。用 `python -B ops/review_mcp.py public-keys` 在私有环境提取公钥。旧版签名序列化不可复用。

- 本仓库的受限只读文件端点使用 `role="working_agent"`、`agent`、`repositories` 本机映射、`level` 和 `validationGrant={"request": request}`。只接受 artifact_review。Init 后可以 agent_read_artifact 分段读取 UTF-8 文本，无法修改文件。
- 原生 UE 端须按实际工具配置同一请求、仓库、UE 工程和包路径。Init 先检查授权、能力、版本和依赖，确认工具可用后才签名。实际验证须使用原生引擎检查指定关卡。禁止回写 pinned Edit 或用 LFS 指针、文件名、测试数据替代原生观测。原生检查产生的报告、截图等如要持久保存，使用单独的文件引用与字节摘要。
- 验收工具的 `agent_init(request)` 返回 admission。由调用方保留，失败或拒绝不写规划库。专用 UE 工具执行原生检查，例如已声明的 agent_validate。对照原生事实逐项判定，再 `agent_deliver(request, decisions)`。调用方只需 `task_review(**target, receipt=result["receipt"], admission=admission, request=request)`。执行障碍由外部总调度处理，标准未达到则签署否定结论。

可信工具内部接线如下。不要将签名函数直接开放给任意调用者。`observations` 必须按 req.observed（outputs 后接 references）顺序包含实际 ref、sha256、bytes。`reports` 是已持久化的额外验收物列表，没有额外文件时使用空列表。

```python
from exchange import Admission, Decision, WorkRequest, sign_inspection

req = WorkRequest.model_validate(grant["request"])
if req.mode != "validation" or req.ability != "ue_level_validation":
    raise ValueError("unexpected validation request")
# 请求与授权一致、真实 Init 完成后
admission = Admission.signed(key, provider_id, req)
# 本机原生检查完成后核对相同的授权和固定文件
decisions = [Decision.model_validate(d) for d in actual_decisions]
receipt = sign_inspection(key, provider_id, req, observations, decisions, reports)
```

签名回执本身作为 Task 的验收物保存在 PostgreSQL。额外文件必须属于项目仓库，不能与检查输入或已保存的源文件同名。真实操作者和会话由外部管理，规划端只验证授权工具和已签结果。

## 查看范围和授权

| 入口 | 范围 |
|---|---|
| MCP `studio_workbench_open(project?)` | 授权项目列表或单项目，包含静态 Settings 和已登记讨论引用 |
| `GET https://<host>/workbench` + 既有规划 bearer | 管理员全局首页，按端点允许的仓库过滤，独立 Project / Activity / Plan / Task 页面，按项目、活动、计划逐级进入或独立筛选任务 |
| 同一路径 HTTPS Basic，用户 studio | 独立 STUDIO_VIEW_TOKEN 和明确的 STUDIO_VIEW_PROJECT。指定项目仅看这一项，显式设为 `*` 才允许该凭据查看全局。两者均不设置时关闭 Basic |

全局浏览时选择项目，再选择 Activity 或 Plan；Checkpoint 可直接进入筛选后的 Task 清单。四页可独立进入。刷新只读取最新登记状态，不把未结任务推断为 Agent 正在执行。页面没有数据库连接和写操作，排除原生 Thread、签名原文、操作员备注、Profile 与凭据。禁止把 bearer 放进 URL、HTML、浏览器存储或分享给只读使用者。Basic 密钥不能调用 MCP。管理员 bearer 自身已有规划写权限。不要为方便查看而放宽已有单项目令牌的授权范围。
