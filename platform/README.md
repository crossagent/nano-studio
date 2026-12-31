# 独立制作素材与工具

本目录不属于 Nano Studio MCP 的运行时或发布包。Task Agent 直接使用本机工具，交付流程见[本机说明](../docs/local-tools.md)。

- [Blender 分镜预演](blender/README.md)：供 [storyboarding](../.agents/skills/storyboarding/SKILL.md) 制作脚本使用的预演函数与运行器。
- [GNM Landmark Editor](gnm/README.md)：独立 Editor MCP Server，支持多图可见点/三档联动、人工纠点与审核记录。由 Task Agent 按任务空间配置直接启动；不进入 Planner 或 Task Workflow 运行时。
- [ComfyUI](comfyui/README.md)：保存已提交的工作流图与参数示例，仅作内容参考，不注册到 Nano。
- [Seedance 参数样例](seedance/job.example.json)：保留既有分镜输入范例，不提供软件适配或网络提交入口。

退役 MCP 服务与旧预览适配器不在本目录启动。历史版本按[离线盘点说明](../docs/activity-cutover.md)查阅。
