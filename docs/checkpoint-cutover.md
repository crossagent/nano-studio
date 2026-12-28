# Checkpoint 去除环境绑定：一次性数据库切换

本次改变的是标准所在的位置，不是任务的完成情况。先停止规划端写入并备份/还原到独立的本地 PostgreSQL，再彩排。工具只接受显式指定的本机还原库，不读取在线规划服务的 DSN。

```shell
# STUDIO_MIGRATION_TARGET_DSN 在本机私密注入。schema 为还原后要切换的准确 schema。
python -B -m ops.checkpoint_cutover --schema <schema>
python -B -m ops.checkpoint_cutover --schema <schema> --apply
```

不带 `--apply` 时执行相同校验，结束时回滚。应用时在单一事务中锁定 Plan 和 Pipeline 表，只删两份 requirement 中的 `ability`、`abilityLevel`，保留标准、文件、依赖、人工门和版本。更早的共享标准按原语义归入验收；没有明确制作标准时仍阻止制作。无法解释的混合数据会使整次事务回滚；不会猜标准。新规划端遇未迁移的旧规格即拒绝启动。

改变的 Plan/Pipeline 原始 `spec TEXT` 分别原样留在 `checkpoint_plan_spec_archive`、`checkpoint_pipeline_spec_archive`。不更新 Task body；旧签名、原始请求快照（若已存）、交付版本、验收物、人工决定和状态不重写。旧待验交付继续待验；可按旧选择重建同一请求摘要，或为尚未发生的验收选择另一种工具。属于旧请求的签名不能用于不同请求。新提交才把实际签过的完整请求连同结果保存。

应用后核对各版本和 Task 数与状态、原文哈希、提交与验收签名；再次运行应报告零条待变更。验证通过后再安排目标切换。不在运行时读取旧 schema 或从旧标准猜工具。回滚应使用经过验证的升级前一致性备份；若已产生新结果，先停写并保存它们，不要覆盖。
