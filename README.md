# Nano Studio

[Self / Agent 工作入口与复现验证](docs/self-agent.md)

**规划与验收 MCP** 管理目标、计划、提交和外部决定。**Service MCP** 在提供方的机器上租用资源、操作原生编辑器并保存版本。两者运行在不同进程，外部调度者按需求选择提供方。

[架构与模块图](docs/studio-design.md) · [协议与启动](docs/protocol-design.md) · [V8 迁移](mcp/transition/README.md) · [能力边界](mcp/spatial/README.md) · [架构检查](architecture/README.md)

## 开始

1. 用 Python 3.12 创建独立环境，安装 [requirements.txt](requirements.txt)。原生建模测试另需 Blender 5.2。
2. 参照[启动说明](docs/protocol-design.md#启动与信任边界)为每个进程准备独立的操作员配置、端口和临时环境。配置文件和密钥保存在仓库之外。
3. Windows 在独立终端分别执行 `./Studio.ps1 -Config <绝对配置路径> -Port <端口>`。其他系统执行 `python -B mcp/server.py --config <配置路径> --port <端口>`。连接地址固定为 `http://127.0.0.1:<端口>/mcp`。客户端须提供对应凭证。
4. 从规划侧的 `pipeline_create` 和 `project_start` 开始，或离线迁移已有记录。唯一的工作台入口是规划端 `studio_workbench_open`。当前工作台只读。

本候选只验证合成文本和独立 Blender 场景的闭环。未提供 UE、云视频、剪辑、旧凭证管理等能力的生产切换。V8 资料与测试用于离线迁移、对照和回归，旧工具集只在测试夹具中注册。不要将原有项目直接交给新服务写入。

[原有展示](https://xstudiolab.top/nano-studio/) · [目录与归档](DIRECTORY.md)
