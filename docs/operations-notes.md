> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# Nano Studio Operations & Runtime Notes

> Detailed runtime conventions moved out of the top-level `README.md` to keep the repository front door concise. All protocol specs remain authoritative in [`docs/studio-design-v8.md`](studio-design-v8.md), [`docs/protocol-design-v8.md`](protocol-design-v8.md), [`docs/pipeline.md`](pipeline.md), and [`docs/service-configuration.md`](service-configuration.md).

## Preview Service Native Rendering Conventions

MetaHumanCharacter 单角色静帧只读取 MetaHuman Creator 资产编辑器的原生视口。服务在独立 UE 编辑器进程中打开角色，按请求设置 Creator 环境、灯光、质量和机位，曝光交给 Creator，开启已用纹理完整加载。返回的 `telemetry.capturePath` 为 `creator_viewport`。需要可运行 Slate 和 GPU 渲染的桌面会话。无法加载模块、打开视口或读帧时直接报错，禁止改走 SceneCapture。拟合双网格、Save Pose 基准、动画及关卡和蓝图预览各用独立的 UE 场景流程。

首次部署或切换 UE 版本时，使用服务配置中的 `UnrealEditor.exe` 路径运行 `./platform/preview/StudioViewportBuild/Build.ps1 -UnrealEditor <路径>`。需要匹配的 Win64 C++ 构建工具。模块由预览进程按命令行加载，无需安装到角色工程。

[Blender 常驻编辑](service-configuration.md#blender-常驻编辑)用同一个 Task 完成连续调整。通过 `studio_service_dispatch` 传 `key="blender"`，先 `begin`，再反复 `execute`、`inspect` 和 `capture`。用 `save` 保留候选后可继续编辑。完成时 `release`，放弃未保存修改用 `discard`。省略 `action` 仍为独立单次脚本。

制作中的角色可用 [Creator 常驻精修服务](../platform/unreal/README.md)。通过 `engine_action` 的 `status` 探测视口，`begin` 打开或复用任务工作副本，`capture` 直接读取未保存的当前画面。工作帧仅供调整时对照。关闭 UE 前用 `save` 保留候选，或用 `discard` 放弃修改。服务不接管手动打开的 UE。

检查点验收先读 `studio_task_get.previews`。工作台和 MCP 按同一 View 选择两种入口。实时查看登记源或可编辑候选用 `studio_editable_preview`，读取任务文件、留证或指定历史验收版本用 `studio_artifact_preview`。缺少执行配置、输入或留证时说明原因，不用另一种来源补位。详见 [检查点预览协议](pipeline.md#检查点预览协议)。

MetaHuman 全身三视图验收统一使用 UE 原生预览的 Body 档。读取当前角色，固定姿态、材质、画幅和相对光照，按角色轴取正面 0°、侧面 90°、背面 180°，俯仰角为 0°。三视图只调整相机 yaw，Creator 默认由灯架父节点跟随相机，子灯架手动偏移 `lightRotation` 固定为 0°。转身前按 Creator 的头身合并包围盒、默认视场角和取景半径计算机距，统一后退 4% 留出脚尖空间。检查头顶与脚底完整可见。三张图保持同尺度，不逐张裁切放大。Far 用于补充远景，Face、Hands、Feet 用于局部检查。初始拟合和 Save Pose 对照仍按各自专用规则取景。

视频剪辑任务使用 `preview_timeline_edit` 槽和 `video_preview` 协议。打开任务后点击「查看候选视频」，按取回时间和运行 ID 选择版本，再点「预览候选视频」。列表按文件修改时间倒序排列。候选文件需要先通过生成服务取回到任务的 `Work/<run_id>/candidate.mp4`。预览不会登记源、核验或发布。

## MCP Reading Previs & Shot Candidates

调用 `studio_video_candidates(project, task_id)`，传入视频所属任务的 ID。检查 `candidates`，按 `source` 选中一项，将该项的 `preview.arguments` 原样传给 `preview.tool` 指定的工具。列表为空时查看 `previewHelp`。视频读取无需调用 `studio_artifact_preview`。

| 目标 | 传入的任务 | 选中后如何读取 |
|---|---|---|
| 白模原片 | 已发布的 previs 任务 | `preview.tool` 直接指向 `studio_preview_media_read`，读取经校验的 `Output/video_clip/*.mp4` 发布快照 |
| 镜头候选 | 已取回候选的 shot 任务 | `preview.tool` 指向 `studio_editable_preview`。再将返回的 `next.arguments` 传给 `next.tool` 指定的 `studio_preview_media_read` |

每次将 `dataBase64` 单独解码为字节，按顺序追加到同一 MP4。若 `eof=false`，沿用本次读取的 token，将 `offset` 设为响应中的 `offset + length`，继续调用 `studio_preview_media_read`。当 `eof=true` 时，核对累计字节数与 `totalBytes` 一致。token 过期后重新查询并选中同一原片，从头读取。播放依赖宿主支持原视频编码。

剪辑任务也可用 `studio_editable_preview` 直接预览当前任务的 `Source/*.mp4`，传入项目、资产 ID、任务 ID、`source_type="timeline_edit"` 和源文件相对路径。

所有制作工程的预览必须由源工具原生渲染。工作台提交明确的源文件引用、视图模板及渲染参数。服务在本机解析已授权路径，使用服务配置保存的工具路径调用对应工具，并返回原生画面与来源记录。工作台只展示结果。禁止将工程导出后改用第三方渲染器、网页重建或外部拟合来替代原生预览。

UE 自动拟合对照使用 `preview_ue_project` 的 `still` 模式。角色与 `fitTarget` 均须登记在同任务同工程中。`fitLayer` 选择 `both`、`external` 或 `fitted`。初始拟合姿态 View 默认读取已验收任务 `Evidence/SolveUE/frames/` 的五张 UE 原生正交帧。Save Pose 基准网格 View 读取 `Evidence/AnchorUE/frames/` 和 `save_pose.txt`。

## Endpoints, Credentials & LAN Allowlist

- **Endpoint / Service / Credential 绑定**统一通过 MCP API（`studio_service_list`、`studio_service_manage`、`studio_service_bind`）管理；详见 [MCP 服务配置协议](service-configuration.md)。
- **API Key 安全录入**：调用 `studio_workbench_open` 打开凭证表单，前端经 Web Crypto 加密提交，本机由 Windows DPAPI 加密保存，密钥明文不进入聊天或配置文件。
- **网络访问白名单**：在 `studio.local.json` 的 `studioListeners` 中配置监听地址与允许访问的客户端 IPv4 / CIDR（默认仅 `127.0.0.1`），修改后运行 `./Studio.ps1 restart`。仅授权可信来源，禁止将端口暴露至公网。
- **云端镜头生成**：使用[单次运行绑定](cloud-video.md)，预检、授权、上传排队与下载分开执行。

## Desktop Timeline Editing & Asset Registration

- 本地桌面剪辑适配器位于 `platform/capcut-local/`；操作草稿前请先备份并关闭目标草稿再写入。镜头输入与本机验收详见 [镜头素材与审核](mcp-shot-sources.md)。
- 首次在工程 `Source/` 下创建原生文件后，调用 `studio_source_register(project, asset_type_id, file_id, path)` 登记；远程 Agent 可通过 `studio_task_read_source` / `studio_task_update_source` 及 `upload_chunk` 分块修订。详见 [登记和任务示例](pipeline.md#登记可编辑源)。
- 同时变更 Schema 和业务配置时应先停止 Studio MCP，切换整套代码与配置后再启动，并用 `studio_project_list` 核对 `errors`。
