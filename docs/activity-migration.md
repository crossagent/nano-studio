# Activity 版离线历史迁移

源版本为 `e03d97caffd45203fb7f30b3fafd2ead206c5021`，目标格式为 `role-criteria-v1`，基于 `f6d417f7887a4183f7011c521a55e4103367f6df`。工具位于 `ops/activity_migration`。发布包与 MCP 均不导入它。本次采取**保留原档、显式映射、隔离恢复、核验后另行切换**的方式。下文命令均在装好仓库依赖的 Python 3.13 环境、仓库根目录运行。

## 数据边界

- 使用已授权的旧库备份。保留不可改写的原始 dump、备份校验值、版本、恢复角色及权限清单、历次签名公钥、Git 引用与 LFS 实体。数据库恢复不会恢复 Git 内容。离线工具不连接公网、不读取生产环境的 Studio DSN，不用任何签名私钥。
- 源为本地、独立、停止写入的 **旧备份恢复库**。提供只读角色，权限限于旧表及其身份序列的 SELECT。目标为另一处可丢弃的本地迁移库，使用独立迁移角色。仅支持显式 `user`、`dbname`、本机 Unix socket 绝对目录或 `127.0.0.1`、`::1` 的 DSN。禁用代理、隧道与公网转发。不要把在线库或日常 Studio 账号作为其中任一端。
- 通过私有环境分别提供 `STUDIO_MIGRATION_SOURCE_DSN` 和 `STUDIO_MIGRATION_TARGET_DSN`。操作目录应在仓库及同步盘外，使用受限 ACL 或权限 0700。快照、映射、关联表、恢复日志与报告含项目及会话标识或旧签名，只在授权范围内处理。命令输出仅显示计数、阶段与哈希。不要用命令行参数提供密码。
- 采集检查八张表的列和类型、身份序列、活动和讨论关系。使用单个 REPEATABLE READ READ ONLY 事务，拒绝行级过滤及未识别结构。发现结构差异、缺记录或未核实的归属，保留备份并在离线副本调查。不要通过在源库建表、补列或插入占位行通过检查。

## 备份恢复与只读盘点

以下 PowerShell 示例中，操作员预先将 PostgreSQL 客户端的连接变量设置为**空白的本地恢复库**。确认 `$Backup` 来自授权备份、`$ApprovedHash` 来自独立保存的 SHA-256、`$Private` 为受限目录。旧库备份按原权限方案恢复。只有在隔离演练中才考虑跳过 owner 与 ACL，另行配置只读权限。若恢复文件并非 PostgreSQL 的自定义归档格式，改用对应备份工具。

```powershell
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $Backup).Hash -ne $ApprovedHash) { throw "Backup mismatch" }
pg_restore --list $Backup | Out-File -Encoding utf8 (Join-Path $Private "backup.list")
if ($LASTEXITCODE) { throw "Invalid backup" }
pg_restore --exit-on-error --single-transaction --no-password --dbname $env:PGDATABASE $Backup
if ($LASTEXITCODE) { throw "Restore failed" }

$Snapshot = Join-Path $Private "source-01"
$Map = Join-Path $Private "decisions.json"
$Report = Join-Path $Private "review-01.json"
python -B -m ops.activity_migration capture --schema public --out $Snapshot
if ($LASTEXITCODE) { throw "Capture failed" }
Copy-Item -LiteralPath (Join-Path $Snapshot "mapping.template.json") -Destination $Map -ErrorAction Stop
```

`capture` 要求新的输出目录。若旧表在专用 schema，把 public 换成原 schema 名。采集后可断开源端。保管原始备份，快照并不包含角色、权限、扩展、完整 DDL 和文件实体。

| 文件 | 用途 |
|---|---|
| `source.json` | 八张旧表全量记录，原 JSON TEXT 作为字符串原样保留，包含 ordinal、下一序号和源 schema |
| `inventory.json` | 每一行的来源、处理状态、核对摘要与未决项。初始 review 状态下的目标计数只表示已能确定的部分 |
| `mapping.template.json` | 与 sourceHash 绑定的逐项目、逐版本、逐文件槽、逐模板、逐任务待审表 |
| `decisions.json` | 操作员核实后填写的独立副本。保留依据，不填凭据与对话 |
| `review-01.json` | 预检后的逐行对照、数量、审批与签名摘要、问题清单、目标摘要和 receipt |

## SQL Editor 完整 JSON 的恢复路径

已有八表事务导出的 JSON 时，使用以下命令代替 capture。原文件必须单独只读留存。顶层为数组，每行包含 `table_name`、`row_data`。row_data 可为 JSON 字符串或对象，body 和 spec 必须仍为原始 TEXT。原始字节的 SHA-256 与行数须在导出时独立核定。只在隔离本机为 `STUDIO_MIGRATION_RESTORE_DSN` 配置有权创建新 schema 的恢复角色。

```powershell
python -B -m ops.activity_migration restore-json --input $Backup --sha256 $ApprovedHash.ToLowerInvariant() --rows $ApprovedRowCount --schema nano_restore_trial01 --out $Snapshot
if ($LASTEXITCODE) { throw "Original export or scratch restore failed" }
```

该命令在新建的 nano_restore_* schema 通过固定 e03d97ca DDL 和参数化写入重建旧表。拒绝同名 schema，按八表列和约束逐行重读。JSON 只含记录，没有原库序列、权限、DDL 或未提交写入。下一序号用各表最大 ordinal 加一，报告中写明 `sequenceBasis`。保留服务端原库和备份，不能将 JSON 当作完整物理备份。确认恢复后沿用上面的映射副本步骤。若需重建已核准的快照，保持相同的恢复 schema 名和输入，或使用核准的私有 snapshot 目录。

## 分阶段标准与历史证据

旧 Checkpoint 顶层 criteria 只作为原验收标准保留，逐项写入 validationRequirement.criteria。原有制作要求保留能力和输入，executionRequirement.criteria 显式为 null，缺失状态阻止开工。历史确认仍按原提交版本验收。原本只验收的 Checkpoint 保持纯验收。新开工须通过 plan_replace 明确填写真实制作标准，产生新版本，历史任务不会自动复活。

同一 Activity 数据库中已经存在的旧 Plan 和 Pipeline 经过[一次性标准迁移](checkpoint-cutover.md)，保全原 JSON TEXT、原签名和历史请求。混合两种字段的歧义记录会报错。新写入只接受按阶段划分的标准。重新迁移应复用原始快照和已核实的映射，在新 schema 重新预检、独验并批准新 receipt。旧包、旧 receipt 不能替代新格式的验收。

## 映射准则

| 旧事实 | 新位置 | 不确定时的处理 |
|---|---|---|
| Project 与逻辑仓库引用 | 原 ID、目标、仓库、状态和起止时间 | 旧 planVersion 和 provenance 留原档，禁止把模板来源当验收证明 |
| Activity、Thread、参与角色 | 原样保留 Activity，仅明确 discussion 的引用进入活动讨论 | 工作、验收、调度角色及其会话仅入原档，不改写成讨论 |
| 每个项目的一整条 Plan 版本链 | 明确指向一条已存在 Activity 和一个由负责人核准的 planId，保留原版本号、顺序、前置关系、标准、能力、人工门槛 | 缺版本、归属不清或跨活动拆分依据不足时整条链仅归档。单一 Activity 也不自动匹配 |
| 文件要求 | 操作员指定输入、额外验收参考、交付物的逻辑槽和用途。旧路径、固定提交、Save 与基线只进入相应 Task 事实和原档 | 无法确定用途时仅归档。不会从文件名推断业务语义或把第一个 Save 当作交付物 |
| Pipeline | 经核实的旧模板按相同标准映射，保留原 ID | 未核实的模板仅归档，不自动提升 Plan |
| Task 与历史提交 | 必须有原始 Activity、单个 Checkpoint、有效的工作及提交版本、确定的文件绑定与前置结果。保留原 Task ID、legacyState、legacyRef、历史结果和明确的人工操作 | 缺归属、旧导入记录、跨版本或歧义记录只保留原档。未完成任务逐条决定如何重新承接，不能自动续跑 |
| 原签名、外部身份、审批备注 | 完整保存在独立原档，按行及提交核对哈希 | 不补签、不伪造初始化、不把旧签名视作新授权。哈希对照证明内容一致，不能证明原签名有效。原签名需要时在隔离旧环境配合原公钥复核 |

每个 Plan 链、Pipeline 和 Task 单独填 `decision` 与 `basis`。只有 `map` 和 `archive` 为完成决策。依据应为可追溯的非敏感编号。不能默认批量填 map。仅归档仍保留原始完整记录。实际启用哪些历史链应按报告确认，禁止在无人审阅时把所有记录一律归档后上线。

例如，原 Project 有一条明确归属 brief 的计划，第一版 draft 检查点需要现有编辑源，只有一项正式输出且没有额外审核参考。下面是 `plans.<project>` 的示例，所有版本必须逐版映射。

```json
{
  "decision":"map", "basis":"review-record-17", "activity":"brief", "planId":"story",
  "versions":{"1":{"draft":{
    "inputs":[{"slot":"editable","purpose":"可编辑文本"}],
    "outputs":[{"slot":"copy","purpose":"正式文稿"}],
    "references":[]
  }}}
}
```

数组依原记录声明顺序对应。inputs 取旧执行输入，去除已存在输出基线。outputs 取正式导出，排除新建源的首次 Save。references 只包括额外固定 FileRef。上游关联必须可核实，填入 `upstream.checkpoint` 与 `upstream.slot` 时工具核对源文件及所选上游输出。模板为 null 说明旧布局不能安全解释，请保留原档。无法对应 Activity 的任务即使其他任务已映射也要选 archive。旧模板的同类槽位在 `pipelines.<id>.slots`，任务决策在 `tasks.<project>.<id>`。

## 预检、批准、导入和复验

```powershell
$Inputs = @("--snapshot",$Snapshot,"--mapping",$Map)
python -B -m ops.activity_migration preflight @Inputs --report $Report
if ($LASTEXITCODE) { throw "Review unresolved items before applying" }
```

预检只读文件。退出码 2 表示报告存在未决项，1 表示输入、结构或执行失败。每次重跑提供新报告路径。逐表检查 `sourceCounts`、`targetCounts`、`archiveOnlyCounts`，逐项核对 `items`。键为 SHA-256，输入为紧凑、键排序、ASCII 转义的 JSON 数组 `[table,row]`。原始 body 或 spec 的 UTF-8 字节另有 `textSha256`。每笔提交记录其版本、判定、验收与证据摘要。所有源行都进原档，`archivedRows` 必须等于源计数总和。对照会话角色时注意多角色可以共用同一条 discussion 引用。

重新从最终冻结备份采集至另一个新目录，确认 sourceHash 相等。若期间有新业务写入，重新采集、映射、审阅。将已独立批准的 receipt 作为 `$ApprovedReceipt`，不要未经复核直接从同一运行结果自动批准。

```powershell
$Schema = "nano_next_trial01"
$Target = @("--schema",$Schema,"--expect",$ApprovedReceipt)
python -B -m ops.activity_migration apply @Inputs @Target
if ($LASTEXITCODE) { throw "Apply failed, verify before retry" }
python -B -m ops.activity_migration verify @Inputs @Target
if ($LASTEXITCODE) { throw "Reconciliation failed" }
```

只允许创建新的 `nano_next_*` 和配对的 `*_archive` 两个 schema。新表、全量原档、映射、回执、序号及逐行读回在一个事务中完成。重复 apply 只有在完整一致时返回 already-applied。不同 receipt、缺少一侧、内容漂移或目标已接收新业务都拒绝覆盖。verify 运行只读事务，必须在首笔新业务之前完成。工具不改现有 schema，也不执行生产切换。

## 从已验收的离线包切换

本步骤供发布负责人独验后执行。旧 public 保留，禁止在它上面运行新初始化。先停止旧端业务写入，复核最终八表逐行哈希和原档是否一致。重新导出的 JSON 若只有行序变化，也要从隔离副本比较逐行摘要。若有真实新增或更改，必须重新映射和验收。

在隔离迁移库用 `pg_dump -Fc --no-owner --no-privileges --strict-names --schema $Schema --schema "${Schema}_archive" --file $Candidate` 生成仅有两个新 schema 的独立归档。另行保存旧恢复库，禁止把旧恢复库包作为新业务包恢复。检查归档清单和文件校验值，先在第二个全新本机库恢复并执行 verify，验证成功后才将同一个候选包交给发布负责人。

```powershell
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $Candidate).Hash -ne $ApprovedCandidateHash) { throw "Package mismatch" }
pg_restore --list $Candidate | Out-File -Encoding utf8 (Join-Path $Private "candidate.list")
if ($LASTEXITCODE) { throw "Inspect failed" }
# 确认两个 schema 均不存在、清单中无 public 对象，连接由发布负责人在私密环境提供
pg_restore --exit-on-error --single-transaction --no-owner --no-privileges --no-password --dbname $env:PGDATABASE $Candidate
if ($LASTEXITCODE) { throw "Restore failed" }
```

不要使用 clean、create database 或禁用触发器。默认权限要在恢复前核实。原档只授予审计角色权限。将**仅新业务 schema 及业务表**的所有权交给受限的新服务角色，以满足 Store 启动 DDL 和业务读写。此角色不得是备份及原档所有者，不继承旧服务或高权限角色。新服务使用独立连接参数，search_path 只填新的业务 schema，不带 public。不要修改旧角色或数据库全局 search_path。使用新服务账号连接后检查 current_schema、实际 plans 解析位置、旧 public 写入权限及归档不可读。正式启用业务写入前，再由迁移角色导出新建的两套 schema，在隔离库用相同快照、原映射和批准 receipt 执行 verify，确认逐项一致。恢复命令与业务读写启用分离，工具自身没有线上发布功能。

## 历史查阅和后续任务

- 在隔离候选服务的专用连接中只设置新业务 schema 的 search_path。通过 `project_get` 查找旧 Task ID、legacyState、legacyRef 和历史提交，通过 `plan_get(project,planId,version)` 查阅映射后的标准。映射后的历史记录在 task_history 表和 project_get.history 中单独列出，不能接单、审批、提升模板或充当新的已通过前置任务。原审批仍可查。
- 私有原档表 `records(sha256,payload)` 以来源行哈希为主键，payload 是原表名和行。manifest 保留迁移清单、映射与校验报告。原档只供离线审计。应用账号必须与归档所有者分开，撤销其归档 schema 及表权限，验证业务角色无法读取原档。两套备份以不可改写方式另存。
- 用下列命令把一条原始记录写入新的私有文件。若需继续处理，遵循当前标准和签名流程创建全新 Task。核准关联后用 crosswalk 导出明确对应关系。它只校验两端记录及同一项目，语义归属由操作员核实。这个文件不改变 Nano 事实、不构成审批。

```powershell
python -B -m ops.activity_migration extract --snapshot $Snapshot --row $OldTaskRowHash --out (Join-Path $Private "original.json")
python -B -m ops.activity_migration crosswalk --schema $Schema --project $Project --row $OldTaskRowHash --successor $NewTaskId --out (Join-Path $Private "link.json")
```

## 回滚和独立验收

事务失败后，先只读核对目标是否存在和内容是否一致。网络中断时提交结果可能未知，先 verify 再决定是否重试。禁止删除旧库或覆盖已有目标。正式切换由发布负责人单独决定，须通过新旧备份恢复演练、旧事实复核、私有权限验证及独立验收。切换前保留旧服务配置和不可改写的旧库。尚无新写入时可恢复旧服务及原连接。已有新写入时先冻结双方、分别备份并清点差异，由负责人核对新增事实后再决定回退，不自动逆向转换或丢弃。

独验需要可读取源提交的本地 Git 历史、Python 3.13、PostgreSQL 16 CLI 和一次性空白测试库。以下命令在 Linux 的私有测试环境运行，`STUDIO_TEST_POSTGRES_DSN` 仅指向本地可丢弃实例。不得使用真实库。

```bash
PYTHONPATH=tests STUDIO_TEST_MIGRATION_RESTORE=1 python -B -m unittest -v test_activity_migration
```

测试只从 e03d97ca 提取四个旧模块，运行旧逻辑生成合成记录。在独立 schema 核验事务回滚、重复执行、原始内容、旧审批隔离及新任务关联。恢复测试另启仅私有 Unix socket 可见的临时 PostgreSQL，真实执行 pg_dump 和 pg_restore，再比对旧库、目标与原档。没有实际业务映射或真实密钥。
