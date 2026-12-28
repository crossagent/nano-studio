# Validation Tools（MCP）

Validation Tools（`tool: "validation"`）是验收侧的**固定版本观测、报告与显式合并工具**，按 `request.ability` 路由到进程内挂载的能力模块：

- **底座自身（通用只读审查）**：观测固定 Git/LFS 字节，提供 `agent_read_artifact` 文本摘录读取，将报告写入独立 `evidence` 仓库并签署 `Inspection`。
- **能力模块（`capabilities`）**：当前内置 `ue_level_validation`（`mcp/validation/native.py`），在进程内直接驱动 `ops/tools/validation/ue/runtime/ue_workspace.py`（无嵌套 MCP），通过独立 Windows Job 托管 UE5 `-game -d3d12` 与 `ClockScoped.exe`，校验 PID/HWND/QPC/WASAPI 音画完整性与 `av/review.mp4`。未挂载对应能力时明确拒绝，绝不降级冒充签字。

工具：`agent_describe`、`agent_preflight`、`agent_init`、`agent_read_artifact`、`agent_materialize`、`agent_validate`、`agent_deliver`、`agent_cancel`、`agent_merge`。

观测只读。同一会话可直接使用保留的制作工作树作为本机仓库，也可使用独立仓库。始终按验收请求读取固定提交，不读未保存的 Edit。查看编译产物或录像时可单独取出固定文件，取消或交付时释放本次临时副本。签发通过的回执后，Validation Agent 可显式尝试合入准确的制作差异。合并错误交给 Agent 用原生 Git 处理，改变验收内容须重验。

[本机配置说明](../../docs/local-tools.md) · [调用契约](../../docs/protocol-design.md) · [架构](../../docs/studio-design.md)
