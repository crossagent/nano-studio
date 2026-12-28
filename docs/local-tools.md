# 本机 Task Workflow

## 离线安装

1. 在已有源码仓运行 `python -B ops/task_workflow_release.py stage-code <仓库> <完整commit> <新绝对目录>`。按 release.json 核对 commit、tree、文件哈希。在独立 Python 3.13 环境安装包内 app/requirements.txt，确认 Git 和 LFS 对象可用。
2. 将 [task_workflow.example.json](../ops/tools/task_workflow.example.json) 复制到私有目录。root 是独立工作目录，repositories 用绝对路径绑定项目仓库。若要交付独立验收报告，将报告仓库也列在这里和 Planner 项目中。配置只有 role、root、repositories。父进程通过 STUDIO_SIGNING_KEY 注入 Base64 Ed25519 私钥，Planner 的 publicKeys 只配验签公钥。
3. 启动 **一个** `python -B -X utf8 <发行目录>/app/mcp/server.py --stdio --config <绝对配置路径>`。也可用同一配置启动回环 HTTP，Windows 发行包用 `control/Start-Studio.ps1 -Role task_workflow`，对应 private/task_workflow.json、task_workflow.dpapi、signing.dpapi 和 task_workflow-tmp。两种传输挂载相同工具。规划端独立部署。

## 同一会话制作与验收

每个阶段从 Planner 取得完整 task_request，保存原请求与对应的 admission。Task Agent 直接执行文件操作、Git 命令、编辑、录制和验收。专业工具独立安装并自行检查环境，Workflow 不加载其代码或配置。

1. 制作调用 init_workspace(request)，得到当前 instance、实际 workspace 绝对路径和绑定位置。每个可写仓库从 main 新建任务分支和稀疏工作树，只检出绑定文件。不同 Task 可在同一个 root 并行工作。新建文件须由 Agent 写入。
2. 用 get_workspace_info(request, instance) 核实 Git 登记并取得 source、inputs、outputs、references、state 和已签结果 result。以 source.path 和 outputs 各项的 path 作为编辑器与导出的目标。两个目标相同时只写一次。使用原生工具保存，不在工作树内留下无关文件。
3. deliver(request, instance) 固定每个仓库的任务分支 HEAD，返回 proofs。Agent 可先在任务树用原生 Git 提交，也可由 deliver 只提交已写好的绑定文件。请先保全其他修改。交给 Planner 的 task_submit 时附制作请求和 admission。交接时可显式传 keepWorkspace=false，或稍后调用 destroy_workspace。
4. 用新的验收请求调用 transition(instance, request)，或在独立环境用 init_workspace(request)。纯验收直接从 task_submit_artifacts 的固定版本开始，不创建制作树。验收只读固定内容。用原生工具执行检查，把报告或录像提交到项目仓库，取得实际 FileRef。
5. 调用 deliver(request, decisions=有序判定, artifacts=验收文件引用列表)。无附加文件可省略 artifacts。Workflow 校验引用并签署实际字节摘要和判定，验收结论由 Agent 负责。
6. 拒绝时将 receipt、验收 admission 和请求提交 task_review。按需 task_update 换绑。绑定未变时取新制作请求，调用 transition 复用原树并使用新的 instance。更换绑定先保全资产并释放原空间。
7. 通过时先核对 Planner 当前提交及人工门槛。调用 finish(request, receipt)。制作和验收请求共用本轮 attempt，签收时由已签名的验收请求确定目标分支。旧制作交付缺少原制作请求时，须用 task_update 重新绑定、交付和验收。仅把最终 receipt 连同验收 admission 和请求交给 task_review，保留必要的人工确认步骤。

## 固定物料

位置中的 ref 保留 repository、file 和完整 version。普通文件用原生 Git 读取，例如将 repositoryPath 和 gitPath 原样传给下列命令。二进制内容使用字节流，避免文本转码。

```python
data = subprocess.check_output(["git", "-C", item["repositoryPath"], "show", item["gitPath"]])
```

LFS 文件使用 lfsPath 指向的已校验实体。只读打开，切勿修改 Git 对象。gitPath 对应的 blob 此时只是指针。缺失时由 Agent 补齐该版本的 LFS 对象再重试，禁止改取同名当前文件。独立验收须先同步目标版本、对应引用和 LFS 实体。初次制作用分支 task/&lt;task&gt;，返工用 task/&lt;task&gt;-&lt;attempt&gt;。复用工作树会用 git branch -m 改名，保留提交历史。独立验收仓将对应分支同步到同名本地分支，仅用于读取。制作任务的 finish 须在可核验原制作仓登记的环境执行，使用签发验收决定的同一密钥。

## 保全与清理

- 完成与取消默认销毁持有的实例。destroy_workspace(request, instance) 只释放本机实例，终态后仍可用，不回写业务结果。进程断开保留草稿。重启后只传对应轮次的原请求，仅可移除唯一可核实、干净且仍在该轮分支上的工作树。Cancel 遇未合并提交会拒绝，显式 Destroy 可释放干净的工作树并保留未合并分支。登记不符时以 git worktree list --porcelain 为准，先保全本地修改，再由 Agent 用原生 Git 处理。
- 逐仓校验原制作仓的当轮 Git reflog、分支和批准的文件版本。若原仓记录已丢失，停止并交给 Agent 处理。跨仓合并不原子。Finish 在实际检出 main 的工作树执行 git merge，冲突保留 validating 和 Git 现场，Agent 查看 git status 后解决或中止。确认批准的提交和文件均已合入，才执行普通 git worktree remove 和 git branch -d。已批准内容不变时可重试，内容变更须重交重验。临时阻塞以 task_block 汇报，传 reason=null 清除。
- 正常收尾确认 released=true。清理失败且确实需要保留现场时，明确带 cleanupReason 重试 finish 或 cancel。仅在合入成功后才允许制作任务通过。released=false 时，最终签收中的 cleanupException 包含原因、实际错误和已知位置。取消或最终失败将 cancel 返回的异常一并传给 task_cancel 或 task_fail。无法操作原工作面时，终止汇报也要如实记录保留现场，不写入凭据。
