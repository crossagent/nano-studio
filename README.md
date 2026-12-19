# nano-video-studio

工程按资产与任务管理。`project/<项目名>/` 分别保存各创作项目的小说、资产和任务；当前项目为 `project/starcraft/`。`platform/` 和技能由各项目共享。各工种依据实际输入和交付物协作。

## 目录结构

目录边界、定稿入库和第一幕试点见[目录与归档规则](DIRECTORY.md)。现有任务可从[工具索引](project/starcraft/tasks/README.md)查找。

- `project/starcraft/novels/`：原著小说资源与参考文件。
- `project/starcraft/assets/story/`：采用的小说正文、故事梗概、大纲和人物弧线。
- `project/starcraft/assets/scripts/`：采用的分场大纲与电影文学剧本。
- `project/starcraft/assets/settings/style/`：影视美术风格与视觉规范。
- `project/starcraft/assets/settings/characters/`：核心角色设定集与设计图。
- `project/starcraft/assets/settings/scenes/`：场景设定集、空间与光影基准。
- `project/starcraft/assets/storyboards/`：供视频生成模型参考的镜头首帧和关键帧，以及配套镜头表与预演资料。
- `project/starcraft/assets/clips/`：正式采用的动态与视频片段。
- `project/starcraft/assets/audio/`：配音、配乐、音效素材。
- `project/starcraft/assets/edits/`：采用的剪辑工程、时间线与交付导出。
- `project/starcraft/tasks/`：按主工具组织的制作任务、专用脚本、工作流和候选结果。
- `platform/`：共享软件接口、运行器和可复用工作流模板。
- `.agents/skills/`：资产管理、任务管理及各专业工种技能库。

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

默认仅监听本机。要允许可信网络访问，在 `studio.local.json` 增加 `"studioListeners": {"192.168.1.10": "192.168.1.0/24", "100.100.10.20": "100.64.0.0/10"}`，按实际网卡地址调整，并配置相应的 Windows 入站规则。启动时所有指定地址均须可用。客户端使用 `codex mcp add studio --url http://<台式机地址>:14659/mcp`。服务按来源网段限制访问，没有单独用户认证，范围内设备可以调用写入工具。

在 Codex 中调用 `studio` → `studio_workbench_open` 打开项目工作台（留空显示项目列表，或传入项目标识直达）。不要启动已退役的独立网页或旧版 v1/v2 服务。

## 资产管理规范

`project/starcraft/assets/` 是下游取用的正式资产库。每项资产只留当前定稿，采用结论须明确到具体文件及用途。
每项资产均配有说明文档（同名 `.md` 或专用规格），记录用途、版本、来源任务及关联资产：
- 角色设定保留视觉锚点、服装细节与色板 Hex；
- 场景设定保留空间关系、摄影构图与光影基准；
- 分镜参考帧记录镜头 ID、首帧或关键帧用途、对应时刻和引用资产，配套镜头表记录时长、景别和运动。

草稿、过程文件、候选导出和历史定稿留在任务档案。只有确定供后续流程使用的文件才复制入库。替换定稿时先确认旧版可从任务档案恢复，再更新正式资产和清单。

Git 保存目录 README、规格、任务档案和可共享工作流。生成的图像、视频、音频及制作工程保存在本机或独立存储。克隆仓库后，按资产说明恢复实际媒体。

## 任务执行规范

任务使用独立目录 `project/starcraft/tasks/<主工具>/<task-id>/`，例如 `project/starcraft/tasks/blender/<task-id>/`。纯文本创作归 `project/starcraft/tasks/writing/`。现有任务按[工具索引](project/starcraft/tasks/README.md)查找。

- `task.md`：任务目标、要求、主工具及辅助工具、输入资产路径及版本、验收标准与依赖。
- `workflow.md`：本任务的执行步骤、工具、参数或预演方案。
- `log.md`：执行过程记录、重试日志、评审结论与资产去向。
- `inputs/`：任务专用参考。
- `work/`：工程文件、草稿与中间文件。
- `output/`：生成结果与候选导出。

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
