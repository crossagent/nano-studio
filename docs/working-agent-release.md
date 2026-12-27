# 升级与回滚：冻结版本，分目录切换

> Activity 版须先阅读[数据切换决策](activity-cutover.md)。禁止直接在单 Plan 旧库启动候选。
> 以下切换步骤适用于历史版本。当前版不执行其中的 SQLite 导入、旧角色登记或旧库升级。新版验收遵循[调用协议](protocol-design.md)。

**仅供独立 QA PASS 后的操作员操作。** 本仓库的准备脚本不会推代码、停进程、改客户端配置或读在线项目。下面的 old / new 是操作员选定的隔离发行目录；没有任何步骤覆盖旧目录。保留 planning:19251 与 working_agent:19252，只有回环监听。线上原始工作树、历史库、仓库和密钥不进入代码包。

## 1. 离线准备，不动旧监听

1. 核对 QA 报告、完整 commit / tree、旧部署 PID 与精确 server/config 命令行；检查备份、可用空间、Git/LFS 持久引用和写入者。使用受限 ACL 的新目录，预先核对父目录不是 junction/symlink，不要把用户配置放进 Git。
2. 在冻结 checkout 执行 `python -B ops/working_agent_release.py stage-code <repo> <full-commit> <new-absolute-directory>`。只打包 `mcp/{exchange,server,review_local}.py`、temporal、spatial、依赖清单和已评审的 Windows 控制脚本。release.json 记录 commit/tree/每文件 SHA-256；V8 适配器和旧 MCP API 不在运行包中。较早 V8 目录迁移另用完整仓库的离线 [transition](../mcp/transition/README.md)，不把它挂进 MCP。
3. 新根下准备独立 Python 3.13 venv（相同已验依赖，Windows DPAPI 另需 pywin32）、private、logs、private/planning-tmp、private/working_agent-tmp，ACL 仅操作员和必要系统账户。**不要简单复制有绝对路径 shim 的虚拟环境**：创建新环境，用已验证的离线 wheel/依赖集安装，核对导入和版本。
4. 对授权的旧单本机配置，`python -B ops/working_agent_release.py convert-local <old/private/service.json> <new/private/working_agent.json>`。保留原签名 Agent ID、仓库授权、能力、等级与只读约束；将**临时槽位根**改到新私有目录。旧混合 local+harness 配置会明确拒绝，不能把两个签名身份并成一个。独立 Harness 在另一个端点配置（见[协议](protocol-design.md)）；不会为生产凭空启动 Codex。新规划配置沿用原 public-key 信任和仓库 ID，删除 `database` 路径字段，改用 `"databaseBackend":"postgres"`；可选独立 `attestors` 固定公钥、modes、harness 及 scope，用于 Agent 声明证明。创建独立、空的 PostgreSQL 目标，校验数据库和角色权限。不在配置文件中保存连接串。
5. 同一 Windows 用户下将既有 planning.dpapi 和 signing.dpapi 复制到新 private（密文不落日志；签名密钥不轮换），运行新 `control/migrate_bearer.py <old/private/service.dpapi> <new/private/working_agent.dpapi>`，仅在进程内解封装并以新标签重封装原 bearer。禁止对明文做文件备份或回显。独立 Harness 则自行提供单独的 harness.dpapi，不给桥接进程签名密钥。操作员在受限 private 目录为规划进程另创建 CurrentUser DPAPI 密文 `postgres.dpapi`（存储 ASCII PostgreSQL URI，非 ASCII 组件先按 URL 编码），确保专用账户与配置中空目标一致。启动脚本仅给 planning 子进程设置 `STUDIO_POSTGRES_DSN`；不给 working_agent 进程数据库凭据。不得将明文作为命令参数、回显或写入配置。
6. `python -B ops/working_agent_release.py prepare-client <current-config.toml> <old-root> <new-root> <private-proposal.toml>`。只生成新私有文件；精确校验旧两个条目，不支持的格式或手工改动要求人工合并。新条目是 `studio` 和 `studio_working_agent`，角色分别是 planning/working_agent。令牌不在 TOML。其他配置（可能含敏感内容）不打印、不入 Git。保留受限备份和原文件指纹。

## 2. 停写窗口、双端验证

1. 通知调用者并停止新任务；让所有活跃租约保存并正式交付或经拥有者同意取消。确认没有未决 Harness 计费工作。不要杀端口号对应的未知进程。核对旧进程账户、绝对 server/config 参数与旧根匹配，再停止两个**确切 PID**，确认旧端口空闲。若无法确认则中止。
2. 调用 `python -B ops/working_agent_release.py clone-timeline <old-db> <new/private/timeline.sqlite>`。使用 SQLite 在线备份 API 而非只拷贝主文件；以同一读事务逐行比较四个表的数量和 SHA-256，并运行 integrity_check。签名、Plan 版本、历史审核和引用不改写。旧库原位保留。为迁移进程私密设置 `STUDIO_POSTGRES_DSN`（不回显），从新运行包 app/mcp 目录先执行 `python -B -m temporal.migrate_sqlite <new/private/timeline.sqlite>` 作事务内 dry-run 并核对计数和 SHA-256；确认空目标与一致性后追加 `--apply`，核对相同报告。迁移保留顺序和原始 JSON 字节，不将 PostgreSQL 回写至旧 SQLite。用后立即清理操作员进程环境。备份仓库引用、未完成交付、LFS 实体；新端点若共享同一内容仓库，切换期间只准一个写入者。
3. 启动 `<new>/control/Start-Studio.ps1 -Role both`。核对启动输出及实际进程的 PID/本机账户/可执行文件/配置路径/127.0.0.1 地址。若其中一个失败：先停止确属新目录的进程，再恢复旧版，不能在角色混合的状态继续工作。
4. **先不写业务**。执行 `<new>/venv/Scripts/python.exe -B <new>/control/check_clients.py <private-proposal.toml> --project <known-project>`；通过真实 stdio→loopback 校验两个 MCP 身份、工具、App 资源、项目可读。用只读 project_get 对各原项目的 Plan/Task/review/version 投影与停机前证据逐项比较。检查新增的 `activities:[{id,purpose,threads:[{context,roles}]}]` 投影：旧记录未显式登记的讨论不从仓库、provider 或历史文本推断生成。新版不注册 `service_*`，Planning 不暴露 `agent_*`。端口测试不能代替客户端挂载。
5. 复核源 TOML 指纹未变，再由操作员以保留原 ACL 的原子替换（Windows ReplaceFileW，受限备份）切换至提案；变化则停止，不覆盖用户设置。运行同一个 check_clients 对**真实** TOML，重新加载授权客户端连接。确认当前 Dot 会话确实获得工具；若只看到 Codex 的 stdio 注册，应明确报告 Dot 未挂载。
6. 在**隔离测试项目和测试仓库**做一笔真实 Dot Self：原会话读取需求，先显式 `activity_create(project,activity,purpose)`、`activity_add_thread(project,activity,thread)` ，用 `task_create(...,activity=<id>)` 关联活动；确认同一 Thread 可以加入另一 Activity、各自角色不相互覆盖，新建 Activity 不增加 Plan 或 Task，再调用 `agent_accept` 两次核对 workspace/lease/revision，再 edit/save/export/deliver 并登记签名证明；不要输出不透明租约。独立验收按发布时配置，不宣称仅两端口即具独立验收者；外部交接 v3 使用 `task_prepare_handoff(project,task,mode,activity,contextDigest,threads=[])`，验证发方 SHA-256、规划端 requestDigest 及所给 Thread 成员身份；发方以原生 send／调用将 request、handoff 和单独正文直接送入目标会话，接收端本机核对两项摘要。核查云规划事务、Task、PG、签名与只读投影均没有明文。分别验证空来源引用、源 Thread 不可读仍可启动，以及拒绝越界来源、摘要不匹配和同一尝试替换交接。先验证 Dot→Codex 与 Codex→Codex，未验的外部在线签名不承诺。接收会话不能冒充原 Thread，不采用备用提供者、不自动转译对话。Antigravity ACP 的 App / IDE 原生会话访问限制见[外部 Harness 协议](self-agent.md#外部-harness-的线协议-v3)，不得把副本当原 Thread。留存脱敏的不可变版本、签名者、会话相关性及是否有额外模型调用的执行证据；无平台账单就不宣称额度相同或为零。完全通过后才放行业务写入和所需远端发布流程。

## 3. 回滚边界

若仍处于停写/合成测试门禁，停止已核对的新版 PID，确认两端口释放；对照指纹恢复旧客户端配置（若用户有改动，仅人工合并 Studio 两段）；用旧控制目录的 Start-Studio.ps1 同时启动两个旧监听，再验证旧 relay、原项目与审阅记录。保留失败的新库和日志供排查。**业务写入新版以后，不可直接切回旧 SQLite 快照**：进入维护状态、保全新旧库/refs/LFS、对新增 Activity/Thread 成员与角色、Plan/Task/提交/审核逐项比对并选择经验证的前滚或保留增量的回退。不得重签历史、强推引用或静默丢弃用户交付。

### 在冻结运行包上重跑验收

令 STUDIO_TEST_PACKAGED_APP 指向 stage-code 产物中的 app，然后从测试 checkout 分别运行 python -B -m unittest discover -s tests -p test_split_mcp.py 与 test_agent_mcp.py。先把 STUDIO_TEST_POSTGRES_DSN 指向专用、可清空的测试 PostgreSQL（每项创建独立 schema）。两项会使用发行包中的真实 server.py，启动临时端口和合成仓库，不使用生产连接、模型或账号。可选 STUDIO_TEST_BLENDER 指到本机 Blender，启用原生 .blend → .obj 闭环。代理桥接接收端是离线测试 fixture。


远程规划端另外参见 [云端候选部署](cloud-planning.md)。云端候选不改变上述本机 Working Agent 回环边界。
