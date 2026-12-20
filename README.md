# nano-video-studio

工程按资产与任务管理。`project/<项目名>/` 分别保存各创作项目的小说、资产和任务；当前项目为 `project/starcraft/`。`platform/` 和技能由各项目共享。各工种依据实际输入和交付物协作。

## 目录结构

`pipelines/` 定义 `video`（影视）和 `metahuman`（角色制作），`contracts/` 定义可编辑源与交付类型，`platform/` 提供共享工具。项目根目录由本机配置；项目 ID 就是该目录下的项目文件夹名，例如 `starcraft`。Studio 管理项目中的 `References/`、`Pipeline/` 和 `Objects/`。旧项目的已采用文件按原清单只读查阅，不把旧目录或名称当成新建任务的规范。详见[目录与归档规则](DIRECTORY.md)。

## 制作服务与导出

**Service 只服务于 Editable Source（可编辑源）。** 只有 `contracts/editable/` 可以声明 `serviceSlots`，项目在 `project.json` 的 `services` 中按工具能力选择服务提供者。需要特殊制作能力时，优先细分可编辑源类型。

Pipeline 通过 `editable` 和 `exports` 指定源类型与交付类型，不直接指定服务。Artifact 文件是从可编辑源 Export 导出的结果，交付契约只约束文件格式、数量和组合，不参与服务绑定。详见[服务绑定规则](docs/studio-design.md#service-只服务于-editable-source)。

## Studio MCP App

`mcp/server.py` 是仓库内唯一的 MCP 服务与工作台入口，流程定义位于 `pipelines/`，源文件和交付物契约位于 `contracts/`。修改前可按需求查阅 [模块索引](docs/studio-design.md) 和 [Editor 与 View 开发示例](mcp/ui/README.md)。复制 `studio.example.json` 为 `studio.local.json` 并配置本机项目根目录后，注册 MCP：

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item studio.example.json studio.local.json
./Studio.ps1 start
codex mcp add studio --url http://127.0.0.1:14659/mcp
```

Studio 通过 Streamable HTTP 独立运行。Codex 只需注册一次 URL。更新代码后执行 `./Studio.ps1 restart`，用 `./Studio.ps1 status` 查看监听，`./Studio.ps1 stop` 停止。电脑重启后需要再次 start。本机制作服务管理器使用独立的 14658 端口，由 studio.local.json 的 serviceManagerPort 指定。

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

根目录配置项只包含 `path`、`default`（对应 `pipelines/` 中的流程 ID）。各根目录之间的项目目录名须唯一；旧目录前缀不是项目 ID 的一部分。通过 MCP App 工作台创建项目或给 `studio_project_init` 的 `root` 传入项目目录清单提供的根目录键。新任务在工作台创建，候选文件、验收证据和发布快照按[正式目录规则](DIRECTORY.md)登记；工具仓库不提交本机项目媒体。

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
