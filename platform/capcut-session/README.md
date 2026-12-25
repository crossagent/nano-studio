# CapCut 后台剪辑会话

适用于 video 流程的 edit_timeline 工具。安装同级 capcut-local 及其 Node 依赖，使用 Nano Studio 自带的 Python 环境。通过 studio_service_manage 注册 mcp_stdio 接入点，address 指向本机 platform/capcut-local/src/server.js 的绝对路径。注册服务时填入该接入点、capability `video/edit_timeline`、operation `capcut.session`、schema `{"type":"object"}`。适配器提供详细参数契约。用 studio_service_bind 将服务绑定到项目 edit_timeline。

## 使用

调用 studio_service_dispatch，传 project、key 为 edit_timeline、inputs 为以下操作之一。探测时传 probe 为 true 和空 inputs。已启动的服务进程需要加载新适配器。也可在仓库根目录用 `.venv/Scripts/python.exe platform/capcut-session/run.py <项目名>` 从标准输入读取单个 UTF-8 JSON 对象，或加 `--probe` 检查本机连接。此命令调用同一个 Studio 工具，不另开 HTTP 服务。

1. 在可编辑的时间线任务中登记原生草稿 JSON 副本 Source/base.draft。素材限定在本任务的 Work/Media 或 Inputs。加入音频、文字需要相应的原生片段模板，缺失时整批拒绝。媒体文件名使用普通文字、数字、空格、括号、点、连字符或下划线。
2. begin 返回 session 和 revision。empty 为 true 时保留模板，清空工作副本，设置 1080 × 1920 画布。默认从原时间线继续。
3. edit 接收 1 至 128 个 edits。每项传 tool 和 args，工具名省略 capcut_ 前缀。支持 add_video、add_image、add_audio、add_text、split_segment、trim_segment、move_segment、set_props、delete_segment。参数时间单位为秒，返回的 span 单位为微秒。使用 inspect 读取当前版本和片段 ID。
4. snapshot 保存到任务 Work/CapCut 下的版本化 .draft 文件，后续仍可继续编辑。release 只关闭已保存会话。discard 回滚到最近的快照并关闭，没有快照时放弃工作副本。所有修改均须提供最新 revision，超时后先 inspect。

每个 JSON 对象是一条独立请求，示例 ID 应替换为实际返回值。

```json
{"task_id":"T-0123456789abcdef","action":"begin","source":"Source/base.draft","empty":true}
```

```json
{"task_id":"T-0123456789abcdef","action":"edit","session":"0123456789abcdef0123456789abcdef","revision":0,"edits":[{"tool":"add_video","args":{"file":"Work/Media/shot.mp4","atSec":0,"durSec":2}}]}
```

## 持久化与边界

会话状态存于任务 Work/CapCut/<session>/session.json。Studio 保留版本和工作草稿，每个 edit 批次独立启动 CapCut stdio MCP 子进程，在一条 MCP 连接内顺序编辑、验证和保存。子进程只写全新临时目录，退出后清理。回写时复查版本，冲突或失败不会推进会话。素材仍由任务管理。快照不包含媒体文件。

音轨与素材的类型分别验证。本地 WAV 素材可以沿用 audio 轨道中的 music 子类型。适配器只在临时传输副本中为 MCP 映射类型，落盘时还原子类型并更新本地文件名和时长。保存快照时再次检查音频文件是否存在。

此适配器不启动前台应用。探测结果中 exportTools 列出 MCP 实际声明的 export 或 render 类工具。exportStatus 为 not_advertised 表示未声明，unverified 表示有候选工具但尚未验证。当前 nativeExport 为 false。工作快照不能替代原生预览、成片和验收证据。
