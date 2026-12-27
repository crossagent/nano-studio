# 本机制作和验收工具

本机端点按能力和仓库授权。agent_describe 只列出能力、用途、格式和配置范围，不探测工作槽。由 agent_init 打开精确请求，工作槽已占用时明确报错。编辑与检查用 agent_call，保存用 agent_save，交付用 agent_deliver，放弃用 agent_cancel。agent_status 仅用于本机查询。实例句柄、revision 和资源锁不写入 Task。

工作端支持 UTF-8 文字、本机 Blender 以及显式配置的 [Cutlass](../../docs/cutlass-working-agent.md)。Deliver 从已保存版本生成声明的文件，输出受 Repository 的基线检查保护。原生工具或固定版本不可用时明确失败。单个工作槽有 OS 互斥锁，未活动 3600 秒后退租，热编辑器最多保留 600 秒。

验收请求仅允许 inspect 和验收交付。单次授权验证器只读指定 Git 文件，生成包含观测、逐条判定和签名的验收物。原生 UE 检查要求实际安装的专用 MCP。

[调用契约](../../docs/protocol-design.md) · [原生验收](../../docs/native-validation.md) · [架构](../../docs/studio-design.md)

## Role lifecycle

`tools.py` publishes the Working MCP flow: describe → init → call/status → save → deliver, or cancel. `provider.py` owns the local Git workspace, lease and revision; the editors and format modules supply its concrete abilities. Its existing read-only mode, evidence formats and tool surfaces remain unchanged. A Home stdio wrapper separately pins its source and work-slot policy; future upgrades must adjust its imports and separately validate it.
