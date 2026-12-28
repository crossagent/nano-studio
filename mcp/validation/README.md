# Validation Tools（MCP）

Validation Tools（`tool: "validation"`）是验收侧的**标准只读观测与报告流程底座**，按 `request.ability` 路由到进程内挂载的能力模块：

- **底座自身（通用只读审查）**：观测固定 Git/LFS 字节，提供 `agent_read_artifact` 文本摘录读取，将报告写入独立 `evidence` 仓库并签署 `Inspection`。
- **能力模块（`capabilities`）**：当前内置 `ue_level_validation`（`mcp/validation/native.py`），在进程内直接驱动 `ops/tools/validation/ue/runtime/ue_workspace.py`（无嵌套 MCP），通过独立 Windows Job 托管 UE5 `-game -d3d12` 与 `ClockScoped.exe`，校验 PID/HWND/QPC/WASAPI 音画完整性与 `av/review.mp4`。未挂载对应能力时明确拒绝，绝不降级冒充签字。

工具：`agent_describe`、`agent_preflight`、`agent_init`、`agent_read_artifact`、`agent_validate`、`agent_deliver`、`agent_cancel`。

[本机配置说明](../../docs/local-tools.md) · [调用契约](../../docs/protocol-design.md) · [架构](../../docs/studio-design.md)
