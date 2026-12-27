# 既有关卡的独立验收

## 接线边界

Dot 在 Nano 外部调用两个独立原生会话。两者可共用一个手工配置的 Codex on xicel-laptop Profile。谁能接单、原生模型和并发排期由调用方核实。**真实关卡须先由独立的本机 UE Validation MCP 完成原生验收接线与自测**。下文用 `ue_level_validation` 表示该能力，须与本机实际声明一致。本仓库的 `artifact_review` 只用于通用文件独验，无法接受 UE 能力请求。文件 SHA、JSON 文本或测试返回值都不能证明 UE 已加载和检查关卡。

共享契约为 [mcp/exchange.py](../mcp/exchange.py)，基线 `8be454f99a74e6d6311e9d4bc04d0832291ea0e0`，文件 Git blob `db301c75af858bedd8180d5fffe3e9c37e2e43ce`。本机 Provider 可使用该文件，不需要复制工程。不要手写签名序列化。Planning 只调用已有的通用契约，不加载 UE、扫描机器、分发会话或记录 PID。

| 阶段 | 本机可信端负责 | 交回 Dot |
|---|---|---|
| 授权 | 本地私有配置只准一份 `request`、`handoff`、`session`、`signer`。核对实际原生会话、承接能力、等级、仓库白名单、包路径与固定版本 | 无私钥或令牌 |
| Init | `agent_accept(request,handoff,context)` 比对授权，验证 v3 双摘要，检查原生工具确已可用和本次输入可读 | `actor,admission` |
| validate | 本机工具如 `agent_validate(request)` 用原生 UE 检查固定关卡，核对实际读取内容，返回真实检查事实和证据。临时工作区由本机负责 | 验收者在本机查阅报告 |
| report | 独立会话按标准逐条判定。本机如 `agent_deliver(request,decisions)` 只能对已执行完的同一授权和同一回执签名，重放须相同 | `actor,receipt,decisions,attestation` |
| 汇报 | Dot 原样传回 `task_respond` 和 `task_review` | Planning 验签、记录 Task、Plan 版本和引用 |

本机工具名可按实际 Provider 适配。发往 Planning 的四项结果字段固定。若工具进程与独验签名端分开，后者先用受信公钥验证 Inspection。主机自行验证真实原生会话，Nano 只能验证签名及声明范围，不能证明模型档位。

### Provider 签名代码

把本候选的 `mcp/` 放在本机 Provider 的 Python 导入路径。下面两个阶段的变量只来自本机私有授权、原生调用和实际检查。不得把签名接口作为允许任意输入的网络工具。

```python
from exchange import (Actor, Decision, HandoffContext, Inspection, SessionRef, WorkRequest,
                      sign_admission, sign_attestation, sign_inspection)

request = WorkRequest.model_validate(grant["request"])
handoff = HandoffContext.model_validate(grant["handoff"])
session = SessionRef.model_validate(grant["session"])
actor = Actor(selection="external", context=session)
if request.mode != "validation" or request.ability != "ue_level_validation":
    raise ValueError("not an authorized UE validation")
handoff.verify_delivery(request, direct_text)
# 核对来件与 grant 完全一致，实际会话、UE Init 和所需能力验证成功后才签
admission = sign_admission(evidence_key, provider_id, "xicel-laptop", request, session)
init = dict(actor=actor.model_dump(), admission=admission)

# 原生检查完成后，observations 按 request.file 顺序，每项为 ref、sha256、bytes
# 用本次实际读取的实体计算 SHA-256 和长度，LFS 使用实体，不用指针
receipt = Inspection.model_validate(sign_inspection(evidence_key, provider_id, request, observations))
receipt.verify(evidence_key.public_key(), request)
decisions = [Decision.model_validate(d) for d in native_decisions]
if [d.criterion for d in decisions] != request.criteria:
    raise ValueError("provide a decision per criterion in order")
attestation = sign_attestation(actor_key, grant["signer"], request, actor,
                               handoff=handoff, receipt=receipt, decisions=decisions)
result = dict(actor=actor.model_dump(), receipt=receipt.model_dump(),
              decisions=[d.model_dump() for d in decisions], attestation=attestation)
```

每项 Decision 为 `{criterion,passed,reason}`，使用简短可展示的核验证据。可附已持久化的报告逻辑引用，禁止绝对路径、会话正文、敏感原文、密钥和大段日志。详细报告由本机授权渠道保存。若原生检查未完成、版本不一致、缺少依赖或工具中断，汇报 failed，不能伪造 Inspection。检查已执行且标准不满足则提交真实的否定判定。

## 操作员配置

1. 在笔记本本机操作员的私密环境中为每路授权分别提供两个不同的 Ed25519 原始 32 字节私钥（Base64）。`STUDIO_SIGNING_KEY` 用于工具证据，`STUDIO_VALIDATOR_KEY` 用于独验声明。使用本机密钥管理器注入，禁止把私钥发给模型、子工具、网页、规划服务或命令行。用私有进程执行 `python -B ops/review_mcp.py public-keys` 仅取公钥。执行端限回环，每路使用不同的随机本地 bearer 和端口。保持操作员和普通用户对私有配置及环境的权限隔离。
2. 规划端保留历史信任根，新增如下公钥配置片段。第二路用不同的 `ue-b` 和 `review-b` 及各自的公钥。只启用 validation。Repository ID 追加至规划端 `repositories`。核实 UE 链路后，方可在[静态 Profile](profile-settings.md) 的 `capabilities.validation` 登记该实际能力。

```json
{
  "providers": {"ue-a":{"publicKey":"<provider>","modes":["validation"]}},
  "attestors": {"review-a":{"publicKey":"<attestor>","modes":["validation"],"harness":"codex","scope":"laptop-review"}}
}
```

3. 使用 [ops/review_mcp.py](../ops/review_mcp.py) 或已有 MCP 客户端。此脚本只调用一次命名工具，不创建原生会话。规划客户端从受信的 `STUDIO_CLOUD_HOST` 和独立的 `STUDIO_MCP_TOKEN` 读取 HTTPS 权限。本机验收客户端只用 `STUDIO_VALIDATOR_PORT`、`STUDIO_LOCAL_TOKEN`。切勿在验收端注入规划密钥。只在私密终端处理结果，不要把 stdout 送到公开日志。

```powershell
'{"role":"validation"}' | python -B ops/review_mcp.py registry_list
'{}' | python -B ops/review_mcp.py agent_describe
```

## Dot 发起和汇报

在仓库根目录用 Python 3.13，按实际输入分别执行。函数为单次 SDK 调用。下例选两个各自需通过的标准，避免把两个关卡视为同一标准的可替代候选。已有 Project 或 Plan 先查再用，创建工具不能盲目重试。

```python
import asyncio, hashlib
from ops.review_mcp import call

def invoke(tool, **fields):
    return asyncio.run(call(tool, **fields))

project, activity, plan = "causalstage", "level-review", "review"
invoke("project_start", project=project, goal="关卡内容验收", repositories=["levels"])
invoke("activity_create", project=project, activity=activity, purpose="逐关独立核对")
checks = [dict(id="level-"+k, goal="核对关卡 "+k.upper(), human=False,
               validationRequirement=dict(ability="ue_level_validation", abilityLevel=1,
                   criteria=["原生加载成功且目标与通关条件一致", "关键交互链条完整"]),
               outputs=[dict(slot="level",purpose="待验关卡")]) for k in ("a","b")]
invoke("plan_start",project=project,activity=activity,planId=plan,plan=dict(checkpoints=checks))

def submit(k, path, commit, caller, direct_text):
    ref = dict(repository="levels", file=path, version=commit)
    record = invoke("task_submit_artifacts",project=project,planId=plan,checkpoint="level-"+k,
                    version=1,prerequisites={},files=dict(artifacts=dict(level=ref)),validator="review-"+k)
    target = dict(project=project,task=record["id"],mode="validation")
    req = invoke("task_request",**target,caller=caller)
    envelope = invoke("task_prepare_handoff",**target,activity=activity,
                      contextDigest=hashlib.sha256(direct_text.encode("utf-8")).hexdigest())
    if req != envelope["request"]:
        raise ValueError("request changed")
    return target, envelope
```

分别调用 `submit("a", path_a, commit_a, dot_session, brief_a)`、`submit("b", path_b, commit_b, dot_session, brief_b)`。路径为实际仓库相对路径，版本用 `git -C $Repo rev-parse --verify HEAD` 的完整提交 ID。只提交确实对应这版的文件。依赖其他文件时先在标准声明额外槽位，Task 绑定对应版本。带制作要求的 Checkpoint 必须走签名制作和导出。有关卡人工门槛时按实际规则设 `human=True`。

`dot_session` 为发起方真实 `{harness,scope,session}`。Dot 通过原生通道直接交付 envelope 和原文（保留换行），正文只在端到端通道出现。操作员确认这次授权的关卡、作用域和真实目标会话，在各自受限本机端提供 `grant = dict(**envelope,signer="review-"+k,session=native_session)`。两个原生 session 必须不同。grant 无正文、无密钥，仍需私密保存。

```python
# Dot 收到本机 Init 的签名结果 init 后
attempt = envelope["request"]["attempt"]
invoke("task_respond",**target,attempt=attempt,outcome="accepted",
       actor=init["actor"],admission=init["admission"])
# 实际原生独验完成，result 为本机返回的四个字段
record = invoke("task_review",project=project,task=target["task"],**result)
snapshot = invoke("studio_workbench_open",project=project)
```

拒绝承接或无法执行时单独调用 `invoke("task_respond",**target,attempt=attempt,outcome="failed",reason=reason)`，承接前拒绝用 `declined`。不要用拒绝替代真实独验的未通过。每次正常提交保留其 Plan 版本，人工审批走独立操作员路径。

## 只读网页与回归

规划服务同时设置 `STUDIO_VIEW_PROJECT` 为指定项目、`STUDIO_VIEW_TOKEN` 为与 MCP 凭据不同的高熵 32+ 字符密钥。浏览器访问 `https://<STUDIO_CLOUD_HOST>/workbench`，在原生 Basic 提示中用用户名 `studio` 和只读密钥。只通过部署方 HTTPS 入口访问。不要在 URL、截图或聊天中放密码。缺省关闭，禁止查询参数。授权覆盖这个项目的全部进度、文件逻辑路径、版本与可展示的验收理由。页面与 MCP App 共用投影，省略讨论会话、授权详情和 Profile。Projects → 项目 → Activity → Plan → Checkpoint → Task 可查看实际 Artifact、SHA-256、逐条结果与历史。点刷新读取最新上报。网页不传输文件内容。

通用文件独验的私有配置为 `dict(role="working_agent",agent="reader-a",environment="xicel-laptop",repositories={"levels":repo_path},level=1,validationGrant=grant)`。本机服务单独注入上述两把签名私钥和本机 `STUDIO_MCP_TOKEN`，用 `python -B mcp/server.py --config $PrivateConfig --port 19290` 启动。该只读端限定 `artifact_review`，通过 `agent_read_artifact(ref,offset)` 分页读取 UTF-8，遇到二进制或大文件必须另用获准的原生工具。禁止将它替代 UE Provider。

在独立空白测试库配置 `STUDIO_TEST_POSTGRES_DSN`，使用环境变量 `PYTHONPATH=tests`，执行 `python -B -m unittest -v test_native_validation test_split_mcp.Split.test_text test_handoff_planner test_cloud_transport`。合成双路试验见 [test_native_validation.py](../tests/test_native_validation.py)。正式验收另须核实真实 UE 工具输出、两个独立原生会话、两份真实固定提交和服务重启后的回读。
