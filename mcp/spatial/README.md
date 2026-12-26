# Working Agent 执行端

一个 MCP 端点代表一个受信任执行身份。调用者通过 `agent_describe` 查能力和授权范围，通过 `agent_accept/status/cancel/deliver` 接受需求、观察和取回结果。目的 `work/validation` 与「谁在推理」无关。实例只由执行者拥有，不落入 Task、Plan 或权限证明。签名公钥按 work/validation 单独授权。

工具型端点支持 UTF-8 文字编辑及配置了本机 Blender 时的独立场景编辑、OBJ 导出；语义入口为 `agent_call/save/export/release`。没有任意 shell、外部路径或模型推理入口。只读端点拒绝工作。操作和交付核对租约、revision、请求及固定版本；未保存的更改必须显式放弃。进程只持一处工作槽位，同一物理槽位配置同一根目录；跨监听器由 OS 文件锁互斥。无活动 3600 秒退租，热编辑器最多保留 600 秒。重启只能从仓库版本续作，不能恢复未保存改动。

独立 Harness 部署承接同一 WorkRequest，自己负责模型会话、签名、资源、去重和终止。桥接仅转发操作员核准的回环协议，不持私钥或建立影子工作区。工作端点不维护集中式 Agent 注册表。未配置 UE、剪辑、模型或云视频时，不能宣称能做。生产请求限操作员审核过的 Git 内容仓库；原生文件解析不等于安全沙箱。

[签名与独立会话交接](../../docs/self-agent.md) · [配置及流程](../../docs/protocol-design.md) · [能力边界与进程图](../../docs/studio-design.md)

## Cutlass direct video editing

See [Cutlass Working Agent](../../docs/cutlass-working-agent.md). The new video capability is opt-in via an operator-pinned local executable; it uses the existing agent Call/Save/Export/Deliver lease, not the retired Service registry.
