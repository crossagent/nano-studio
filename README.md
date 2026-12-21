# Nano Studio

Nano Studio 是一个通用工作流适配器，将项目的流程定义、交付要求与执行工具连接起来。各项目可按需选择流程，绑定本机工具、远程服务或外部 Agent。

## 目录结构

`pipelines/` 定义 `video`（影视）和 `metahuman`（角色制作），`contracts/` 定义可编辑源与交付类型，`platform/` 提供共享工具。项目根目录由本机配置；项目 ID 就是该目录下的项目文件夹名，例如 `starcraft`。Nano Studio 管理项目中的 `References/`、`Tasks/` 和 `Objects/`。旧项目的已采用文件按原清单只读查阅，不把旧目录或名称当成新建任务的规范。详见[目录与归档规则](DIRECTORY.md)。

## 制作流程和服务

[Pipeline 结构审核](docs/pipeline.md) · [MetaHuman 流程](pipelines/metahuman.json) · [Video 流程](pipelines/video.json)

新建项目依赖 Git。每个项目使用独立目录与独立 Git 仓库。通过 `studio_project_init` 创建时，项目将全局模板复制到 `project.json` 的 `pipeline` 字段，任务、参考和失效记录初始化为空数组。[可编辑资产类型](contracts/asset-types/) 定义原生资源适配器、物理组件与导出能力。模板在资产及组件上声明输入、目标和检查项，单独列出交付要求。调用 `studio_pipeline_get` 可读取完整模板。在项目「交付标准」查看该工程自己的实例。在工作台「进度」页可检查各目标的依赖、证据要求和实例状态，查看关联任务和已发布产物。Agent 可通过 [studio_pipeline_update 修改共享交付标准](docs/pipeline.md#agent-修改交付标准)，只影响未来创建的工程。当前工程由 Agent 直接编辑工程根目录 `project.json` 的 `pipeline` 字段，不提供工程实例读写接口。v3 不自动迁移旧任务。

只有 `contracts/editable/` 可以声明制作槽 `serviceSlots` 和必填的独立预览槽 `previewSlot`。具体提供者由项目 `services` 绑定。预览读取明确指定的工作源，导出、验收和发布各自独立。

## Nano Studio MCP App

`mcp/server.py` 是仓库内唯一的 MCP 服务与工作台入口，流程定义位于 `pipelines/`，源文件和交付物契约位于 `contracts/`。修改前可按需求查阅 [模块索引](docs/studio-design.md) 和 [Editor 与 View 开发示例](mcp/ui/README.md)。复制 `studio.example.json` 为 `studio.local.json` 并配置本机项目根目录后，注册 MCP：

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item studio.example.json studio.local.json
./Studio.ps1 start
codex mcp add studio --url http://127.0.0.1:14659/mcp
```

Nano Studio 通过 Streamable HTTP 独立运行。Codex 只需注册一次 URL。更新代码后执行 `./Studio.ps1 restart`，用 `./Studio.ps1 status` 查看监听，`./Studio.ps1 stop` 停止。电脑重启后需要再次 start。已有安装通过 `serviceManagerPort` 连接旧管理器（通常为 14658），用于首次导入及原有执行适配器。新安装可省略。

### 管理接入点和 API Key

MCP App 只用于成果汇报。Agent 通过 `studio_service_manage` 管理接入点、服务和凭证引用，通过 `studio_service_bind` 绑定工程服务。所有客户端共用管理员 `owner`，只允许可信管理员访问。工具可见性不能替代鉴权。

密钥由操作员在本机运行 `.venv/Scripts/python.exe mcp/credential.py <凭证ID> <HTTPS地址>` 后通过不回显提示录入。环境变量型凭证也需本机授权。不要把密钥发到聊天、普通 MCP 工具、URL、命令参数或项目文件。

### 网络访问白名单

在 `studio.local.json` 的 `studioListeners` 中维护白名单。左侧是台式机监听地址，右侧是允许从该入口连接的客户端 IPv4 地址或 CIDR 网段。默认包含 `127.0.0.1`，无需填写。省略此配置或设为 `{}` 时仅允许本机访问。

```json
{
  "studioListeners": {
    "192.168.1.10": ["192.168.1.0/24"],
    "100.100.10.20": ["100.100.10.21", "100.100.10.22"]
  }
}
```

示例允许整个物理局域网和两台指定的 Tailscale 设备。按实际地址配置，删除某行或清空对应数组即可关闭该远程入口。兼容旧版单个字符串。修改后运行 `./Studio.ps1 restart`。启动时所有启用的监听地址均须可用，Windows 防火墙也需要允许对应入站连接。

**白名单内的设备可以写入项目并运行 Blender 脚本。** 仅填写可信来源，避免将端口公开到互联网。客户端使用 `codex mcp add studio --url http://<台式机地址>:14659/mcp`。

在 Codex 中调用 `studio` → `studio_workbench_open` 打开项目工作台（留空显示项目列表，或传入项目标识直达）。不要启动已退役的独立网页或旧版 v1/v2 服务。

## 项目创建、任务与发布

根目录配置项只包含 `path`、`default`（对应 `pipelines/` 中的流程 ID）。各根目录之间的项目目录名须唯一；旧目录前缀不是项目 ID 的一部分。由 Agent 给 `studio_project_init` 的 `root` 传入项目目录清单提供的根目录键。新任务由 Agent 通过 `studio_task_create` 创建，候选文件、验收证据和发布快照按[正式目录规则](DIRECTORY.md)登记；工具仓库不提交本机项目媒体。

## 专业工种协同

故事创作、编剧、美术风格、角色设计、场景设计、分镜（含 3D 预演）作为核心工种，均可独立接单、并行工作并双向迭代。

## 标准制作流程

| 制作方式 | 交付物 | 下游用途 |
| --- | --- | --- |
| 文生图 | 角色、场景和美术风格设定 | 为分镜和视频生成提供统一的视觉参考。 |
| 文生图 | 分镜参考帧 | 按镜头生成首帧或关键帧，交给视频生成模型。 |
| 文生白模 | 白模视频 | 根据文字镜头需求搭建白模、设置动作和运镜，再渲染视频，供空间和运动审阅或下游参考。 |
| 图生视频 | 剪辑片段 | 依据分镜参考帧生成独立镜头。工作流需要运动参考时引用白模视频。经采用的片段归入「镜头素材」。 |
| 剪辑 | 剪辑成品 | 组接已采用的镜头素材和音轨，交付剪辑时间线、可恢复工程及成片。 |

## CapCut 桌面剪辑

使用本机 CapCut 国际版和 `capcut_local` stdio MCP 操作本地草稿，不使用 CapCut Web 或云端草稿。服务代码及上游说明位于 `platform/capcut-local/`；本机草稿目录为 `D:/CapCut Drafts`。调用前确认草稿版本和锁定状态，先备份，关闭目标草稿后再写入，并在桌面版重新打开验证。文字等素材可能需要已有草稿模板；MCP 的本地列表可用不代表所有剪辑和导出能力已验证。

迁移已发布素材、镜头输入和本机验收，参见 [镜头素材与审核](docs/mcp-shot-sources.md)。
