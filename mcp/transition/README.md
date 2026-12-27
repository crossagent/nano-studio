# 从 V8 工程导入规划与验收 MCP

> 以下为历史操作说明。Activity 版本只保留离线盘点，禁用写入。见[切换前决策](../../docs/activity-cutover.md)。

迁移是操作员在本机执行的一次性导入。两个 MCP 都不接收工程目录、映射文件路径或备份目录。

## 服务和工程分开处理

旧服务目录仅供私下归档备查。离线导入不读取或变更旧注册数据库。继续保留原库和受限备份，不向新目录复制未配置的地址、旧绑定或密钥。按[新契约](../../docs/protocol-design.md#服务注册和缺少能力)独立登记确实可用的提供方。旧关联不会自动授权新服务。没有剪辑提供方时仍须保存原工程的 Plan、任务、已交付版本和逐次审核，保持可查。暂停对应的新制作请求，不得自动改用其他工具或改变审核结论。

## 迁移前

1. 暂停旧工程与目标规划数据库的写入。核对受信任工程中 `project.json`、Git 的 `refs/heads/studio-versions`、`refs/studio/sources/*`、`refs/studio/edits/*`、所需 Git LFS 对象及本地原稿。克隆默认分支可能遗漏私有引用。另行保留完整工程备份。
2. 审查业务描述、规则、任务和验收备注。迁移器会删去历史备注中部分常见的本机路径和凭证标记，不能识别所有自由文本中的隐私信息。在向服务商授权前检查整个 Repository 的内容。
3. 选择该工程对应的逻辑 Repository ID。下例把一个 V8 工程导入一个新 Project。多个 Project 可以指向同一个 Repository。操作员须单独为 Working Agent MCP 配置仓库访问权限。
4. 为当前和各历史 Plan 内出现过的每个 Checkpoint 填写映射。核对文件 ID、语义能力与服务能力等级。可通过 `agent_describe` 确认实际服务能力。验收标准来自 V8 自身。

示例 `mapping.json` 中的 `draft` 表示一个检查点。首个输入只指定了文件名，创建新任务时还须提供该文件的确切版本。也可以在映射中加入 `version` 固定输入。

```json
{
  "project": "revision-2",
  "repository": "catalog",
  "goal": "完成第二版产品说明",
  "checkpoints": {
    "draft": {
      "executionRequirement": {
        "file": [{"repository": "catalog", "file": "Source/manual.md"}],
        "ability": "writing",
        "abilityLevel": 2
      },
      "validationRequirement": {
        "file": [{"repository": "catalog", "file": "Exports/manual.md"}],
        "ability": "writing",
        "abilityLevel": 2
      },
      "outputs": [{"repository": "catalog", "file": "Exports/manual.md"}]
    }
  }
}
```

## 预检、写入与恢复

在仓库根目录运行。目标 PostgreSQL 数据库和专用规划 schema 必须已经建立并初始化（先启动规划端，然后停止全部写入）。从操作员的私有环境设置 `STUDIO_POSTGRES_DSN`，不要将 DSN 放入命令参数、日志或 Git。安装与 PostgreSQL 版本兼容的 `pg_dump` / `pg_restore`，并确保它们在 PATH 中。源工程之外的操作员私有备份目录需要已有的父目录，备份目录本身必须尚不存在。

```powershell
$env:PYTHONPATH = 'mcp'
.venv/Scripts/python.exe -X utf8 -B -m transition D:/V8/Manual D:/Private/mapping.json D:/Private/before-manual --dry-run
.venv/Scripts/python.exe -X utf8 -B -m transition D:/V8/Manual D:/Private/mapping.json D:/Private/before-manual --apply
```

默认只预检。在 PostgreSQL 目标 schema 中运行并回滚完整导入事务，检查所有映射、引用和目标 Project ID 冲突。预检不提交业务记录（身份序列可能推进）。`--apply` 再次预检，保留原始 `project.json`、逐版本的 Plan JSON、Git 引用清单和操作员映射。使用 `pg_dump` 保存当前目标 schema 的自定义格式备份 `before.dump`。仅在备份成功后继续。随后使用单个事务写入规划数据库。原工程、工作目录、Git 分支和索引保持原样，文件内容继续由 Repository 管理。

操作员应在恢复其他写入前，用 `project_get` 核对计划版本和历史任务。若需撤销本次导入，先关闭规划进程，并保留新数据库。由数据库管理员在隔离环境中使用 `pg_restore` 验证 `before.dump`，再依照部署的 PostgreSQL 恢复流程恢复原 schema。不得覆盖其他 schema 或共享数据。恢复整个 schema 会撤销备份后的所有其他修改。

## 结果解释

- `savedCandidates` 统计由 V8 持久化的原生 Save 候选版本。用 `project_get` 查看任务的 `savedCandidates[]`，按 Git 历史查找每次写入 `Tasks/<任务ID>/Work/Saved/<文件>` 的 Repository、文件和精确提交。没有登记源或还没验收的任务也保留这些引用。迁移器只查 `studio-versions`，不扫描本机工作目录，不读取临时候选索引。
- `revisions` 统计登记源的修订引用。任务的 `baseline` 是创建时版本，`source` 是迁移时的编辑版本。任务的 `revisions[]` 按 `refs/studio/edits/<任务ID>` 的 Git 祖先链从早到晚列出基线之后的每一次 Save，再补入原有修订记录中未列入的提交。相同内容的不同提交也各自保留。历史验收的 `history[].source` 仍指向当时冻结的版本。
- 续作时从以上列表选择 `{repository, file, version}`，在新任务中显式绑定。Save 候选不能替代 Export 或人工审批。迁移后须保留仓库历史、私有引用与 LFS 对象，规划库只保存版本引用。
- `unpinned` 统计没有提交时 Plan 引用的历史验收，保留空引用。待审、已发布及其他旧任务全部只读，不能作为新计划的自动放行依据。继续生产时显式选择已保存的源或交付版本创建新任务。
- 历史验收保留逐项结果、证据版本、终审模式与对应交付文件。可用 `provenance.plans` 查找原始 Plan 的提交和 revision。精确的旧模板、视图、操作记录与扩展字段保存在私有备份中。
- 人工检查与人工终审保留人工门槛。V8 警告项不升级为新计划的阻断条件。`blocked` 列出当前仍依赖旧自动阻断检查、或仅有警告项的检查点。操作员需明确处理验收条件并创建新的计划版本后方可继续。
