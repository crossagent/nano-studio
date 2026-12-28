# Working Tools（MCP）

Working Tools（`tool: "working"`）是制作侧的**标准 Git 交付流程底座**，不是能力集条目。它负责固定输入、临时 detached Git worktree、保存不可变版本（`agent_save`）、交付并签署 `DeliveryProof`（`agent_deliver`）以及取消清理（`agent_cancel`）。

具体制作能力由外部 Harness 与专业工具承担。`abilities` 配置项可选，用于静态限制允许接单的能力与等级；未设置时，底座承接配置仓库内的任意 `mode: "work"` 请求。

工具：`agent_describe`、`agent_init`、`agent_status`、`agent_call`、`agent_save`、`agent_deliver`、`agent_cancel`。

[本机配置说明](../../docs/local-tools.md) · [调用契约](../../docs/protocol-design.md) · [架构](../../docs/studio-design.md)
