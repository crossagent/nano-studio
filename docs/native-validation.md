# 既有产物验收与鉴权项目首页

## 两个关卡的登记

Task Agent 可以接续制作任务或独立验收。每个关卡分别提交 Task 和固定文件。计划登记一次，可有两个独立的检查点。专项验收由 Agent 直接使用实际 UE 与录制工具执行。

以 `python -B ops/review_mcp.py <工具名>` 调用一次 MCP，JSON 参数从标准输入读取。规划工具使用既有 STUDIO_CLOUD_HOST 和 STUDIO_MCP_TOKEN，本机工具使用 STUDIO_WORKFLOW_PORT 和 STUDIO_LOCAL_TOKEN。保持两个私有环境隔离。下列 Python 示例中 `invoke` 表示调用方已有的单次工具调用，文件由调用方准备。不要把真实凭据、密钥、会话正文或文件内容写入任务。

```python
# repository 为已授权的逻辑仓库 ID。两项 levels 各含 id、goal、criteria、file 和完整 version。
project = "CausalStage"
activity = "level-review"
plan_id = "level-content"
invoke("project_start", project=project, goal="关卡内容验收", repositories=[repository, "reports"])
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
    request = invoke("task_request", **target, ability="ue_level_validation", abilityLevel=1)
    # 调用方分别保留 target 和 request，按本机流程进行验证。
```

已存在项目、活动或计划时先通过 `studio_workbench_open` 和 `plan_get` 读回并使用相应 ID 与版本，勿重复创建。提交响应不明时先读回 Task 列表。文件必须属于项目仓库，使用完整 Git commit，读取 LFS 实体。源文件和交付目标只存在于实际 Task。本机初始制作与单独验收的完整流程见[协议](protocol-design.md)。

## 本机入口和签名

使用和规划端相同的 [exchange.py](../mcp/exchange.py)。规划配置中 publicKeys 配置验签公钥。无需注册 Agent 或 Thread。仅向本机进程注入 STUDIO_SIGNING_KEY。用 `python -B ops/review_mcp.py public-keys` 在私有环境提取公钥。旧版签名序列化不可复用。

用[本机入口](local-tools.md)的 init_workspace(request) 取得 admission。通过 get_workspace_info 查询固定的 Git/LFS 位置，Agent 直接核对提交、在用地图和挂载字节。已有产物无需制作工作树。

UE 独立工具在 [runtime](../ops/tools/validation/ue/runtime/) 下。工具环境单独安装上级目录 requirements.txt。按 profile.example.json 配置编辑器、地图、采集、时钟与 FFmpeg。原生入口 ue_workspace.NativeWorkspace 负责本机录制，保留运行日志、进程回执、原始帧、音轨包和时钟账本。在工具目录使用 evidence.verify(profile, run, started, release, audio_policy=冻结策略) 核验并封装录像。普通窗口可按冻结标准明确选择 visual_only，原始进程音轨仍须物理完整。由 Agent 判断内容是否达标。

将实际验收物持久化并用 deliver(request, decisions=判定, artifacts=固定引用) 签收。纯验收通过时用 finish(request, receipt) 收尾，拒绝时可用 cancel(request) 结束本地验收。再调用 task_review(**target, receipt=receipt, admission=admission, request=request)。

签名回执本身作为 Task 的验收物保存在 PostgreSQL。额外文件必须属于项目仓库，不能与检查输入或已保存的源文件同名。真实操作者和会话由外部管理，规划端只验证冻结的请求和已签结果。

## 查看范围和授权

| 入口 | 范围 |
|---|---|
| MCP `studio_workbench_open(project?)` | 授权项目列表或单项目，包含静态 Settings 和已登记讨论引用 |
| `GET https://<host>/workbench` + 既有规划 bearer | 管理员全局首页，按端点允许的仓库过滤，独立 Project / Activity / Plan / Task 页面，按项目、活动、计划逐级进入或独立筛选任务 |
| 同一路径 HTTPS Basic，用户 studio | 独立 STUDIO_VIEW_TOKEN 和明确的 STUDIO_VIEW_PROJECT。指定项目仅看这一项，显式设为 `*` 才允许该凭据查看全局。两者均不设置时关闭 Basic |

全局浏览时选择项目，再选择 Activity 或 Plan；Checkpoint 可直接进入筛选后的 Task 清单。四页可独立进入。刷新只读取最新登记状态，不把未结任务推断为 Agent 正在执行。页面没有数据库连接和写操作，排除原生 Thread、签名原文、操作员备注、Profile 与凭据。禁止把 bearer 放进 URL、HTML、浏览器存储或分享给只读使用者。Basic 密钥不能调用 MCP。管理员 bearer 自身已有规划写权限。不要为方便查看而放宽已有单项目令牌的授权范围。
