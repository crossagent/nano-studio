# UE Creator 常驻精修服务

适用于 Win64 UE 5.9 的 MetaHumanCharacter。编辑期间保留一个原生 Creator 视口，支持直接读取未保存修改的当前帧。每个会话拥有独立进程、连接、原生工程工作副本与版本号。CLI 接入点的 `maxSessions` 默认为 1，可在 Studio MCP 配置为 2。仅在内存和显存允许时提高上限。Studio 进程内的 Creator 会话组共同占用 UE 预览名额。无需提前启动 UE 或让它长期运行。

同一原生工程的两个角色由两个 Task 分别引用各自的 `.uasset`。Creator 打开两份独立的工程副本，`save` 只登记当前任务的角色候选。两个会话可以使用相同候选名。单个 UE 进程内的多视口并行和共享工程原位写入不在此能力范围内。

## 接入

1. 按[原生预览约定](../../README.md)构建 StudioViewport，给工程的 `preview_ue_project` 绑定本机 Unreal 预览服务。
2. 用 `studio_service_manage` 配置本机接入点。选择 `kind=cli`，`address` 使用上述服务的同一个 UnrealEditor.exe 绝对路径。配置服务时设置该 endpoint、`capability=metahuman/engine_action`、`operation=creator.refine`。输入契约见[适配器 SCHEMA](../../mcp/infrastructure/services/adapters/creator.py)。运行时固定使用适配器的参数校验。
3. 用 `studio_service_bind` 将项目 `engine_action` 绑定到该服务。用 `studio_service_dispatch` 的 `probe=true` 检查本机程序和模块配置。探测不启动编辑器。
4. 角色与其唯一 .uproject 均需在同一 character 资产类型登记。精修任务选择角色的 fileId 和相应检查点。按[角色资产授权](../../pipelines/metahuman/asset-types/character.json)，面部使用 `identity`，身体使用 `body_fit`。仅显式选中的目标授予操作。UE 接收 `face` 或 `body` 操作列表。新项目的面部工作视图为 `creator_face_work`，身体为 `body_compare`。已有项目需单独在流程实例中声明视图及其检查项引用。

## 检查点工作预览

在任务里用 `engine_action` 的 `begin` 打开工作副本后，工作台的「Creator 常驻视口」和 `studio_editable_preview` 默认读取同一任务的当前版本，包含未保存修改。打开面板和切换来源都不会发起渲染。点击角度或「读取常驻视口」时，服务探测当前会话，按指定机位取景并读取原生帧。只想读取手动移动后的画面时，直接使用下方的 `capture`。

| 检查点 | 工作视图 | 常驻视口可选参数示例 |
| --- | --- | --- |
| `identity` | `creator_face_work` | `{"angle":45}` |
| `body_fit` | `body_compare` | `{"cameraFrame":"neck","angle":45}` |

`editablePreview.sessionFrames` 限定常驻视口机位。会话未就绪时先查 `status`。工作预览不会启动或结束会话。登记源独立渲染传 `params.useSession=false`，已保存版本传 `params.candidate`。这两种来源支持视图声明的材质和手脚机位，需等常驻会话释放 UE 预览名额。初始拟合的双网格叠图仍由 `neutral_compare` 单独渲染。

## 调用

通过 `studio_service_dispatch(project=项目名, key="engine_action", inputs=参数对象)` 调用。每次都传 task_id 和 action。除 begin 和 status 外还需传当前 session。修改、读帧和保存还需传上次回读的 revision，过期请求会被拒绝。先 inspect 再根据本角色的数据选择控制点或参数。Service 内部管理进程、连接和独占名额，外部通过 status 判断能否继续。

| action | 输入与结果 |
|---|---|
| begin | 新建时默认显示窗口，visible=false 可隐藏。传 from_candidate 从当前任务的同包路径候选继续。重复请求同一任务、绑定与起点时探测并复用就绪的会话，返回 session、revision 和 reused。显式要求不同的窗口模式会报错 |
| status | 实时探测本任务的 Creator，返回 state。活动会话包含 dirty、revision、fromCandidate、lastView 和 idleRemainingSec。查询状态不延长空闲时间 |
| inspect | 读取 landmarksMm 数组或 constraints 字典。身体数据是 UE 约束范围、激活状态和目标值 |
| view | frame 选 face、body 或 neck。yaw 为 −180 到 180 的整数度。只移动相机 |
| capture | 传 session 和 revision。等待视口稳定后直接读取当前原生像素，不移动相机。返回 PNG 数据地址 image、工作帧相对路径 path、sha256、画幅 viewport、最近一次服务取景 lastView 和 dirty。窗口尺寸变化时先重新 view |
| face | moves 为 1 到 32 项，每项包含不重复的零基 index 和三维 delta_mm。按 UE 坐标传入毫米增量，服务限制单轴单步不超过 5 mm。返回各点移动前后的读数 |
| body | constraint 选 inspect 返回的参数名。value 使用 Creator 的原生单位和范围，一次只设置一个参数 |
| reset | 关闭并重新打开工作副本的资产编辑器，核对初始控制点或约束，复位失败则结束会话 |
| save | candidate 使用新的名称，仅允许 1 到 64 位英文字母、数字、下划线和连字符。提交本次原生编辑、保存工作副本、关闭 UE 并更新任务候选索引 |
| discard | 不登记候选，结束会话 |

一次修改只涉及面部或身体。要连续调整两者，先保存面部结果并按项目要求复核 Save Pose，再以已选版本进行身体调整。只使用 Creator 公开控制点和 Body Constraints。不要向服务提交脚本、文件路径、DNA 或外部形体状态。

## 会话状态和退出

Studio 为工作副本临时监听 `127.0.0.1` 的系统分配端口。UE 工作脚本主动连接，核对会话、一次性密钥和本次启动的进程 ID 后立刻关闭监听。后续命令复用这条连接。UE 的通用 MCP 端口是否开放无法说明指定角色是否可用。Studio 只管理自己启动的副本，手动打开的 UE 不参与复用或退出。

| status 返回的 state | 操作 |
|---|---|
| idle、closed | 可用 begin 打开登记源或已保存候选。closed 的 reason 和 unsaved 描述本任务最近一次结束的会话 |
| starting、busy、closing | 正在启动、处理命令或退出，等待后再查。并发查询只读当前状态 |
| ready | UE 主线程已响应且存在唯一的角色预览视口，可继续操作 |
| viewport_unavailable、unresponsive、disconnected | 视口缺失、探测超时或连接异常。先检查窗口和会话日志，再查状态。不要自动重放修改 |
| occupied | 其他任务已占满当前会话名额。等待释放，不返回其他任务的会话详情 |

典型顺序为 `begin → inspect → face → capture → view → capture → save`。在同一会话中可以重复调整和读帧，`capture` 不改变 revision。读帧超时后先查 status。服务返回的 dirty 和 lastView 反映通过本服务执行的编辑与取景。手动拖动镜头后 capture 读取实际画面，复核固定角度前应重新 view。

保留修改请先 save。discard、手动关闭 UE、关闭角色视口超过约 5 秒、服务断开或空闲 15 分钟均会结束工作会话，未保存的修改无法恢复。最后一个会话退出后由 Studio 释放预览名额，等下一次 begin 才启动新的编辑器。Studio 重启后不保留上次会话状态，可从任务候选索引选取已保存的版本。

## 候选与复核

本机 Creator 每次新建会话，在任务 `Work/Creator/<session>/UE/` 检出独立的 Git Worktree。基线来自当前 Content 下的资产包及附属文件和受控的工程配置，两个任务可以共享同一个基线提交。源工程的自定义启动脚本、插件和关卡不会加载。需要这些内容的检查继续使用对应的原生工程流程。

保存时只把选定角色包和相应的附属文件变更写入 Git。候选索引和会话日志在检出目录外。工作副本占用实际磁盘空间，首次准备大型工程还需写入 Git 对象。结束会话后可通过 [Service 管理接口](../../docs/service-configuration.md#本机工作副本的回收与恢复) 回收或恢复副本。

会话读帧保存在 `Work/Creator/<session>/Frames/`，单帧 PNG 上限为 8 MiB。保存后重新读取 `studio_task_get.previews`，根据工作视图的参数声明将 candidate 传给 `studio_editable_preview`。工作帧不写入 Evidence。验收留证通过 `studio_artifact_preview` 单独读取。服务不替换登记源，不执行验收或发布。
