# UE Creator 常驻精修服务

适用于 Win64 UE 5.9 的 MetaHumanCharacter。编辑期间保留一个原生 Creator 视口，MCP 返回控制点、参数和会话版本。工作台只按需渲染已保存的源或候选。单次会话独占本机 Studio 的 UE 预览名额。保存、放弃、关闭窗口或空闲 15 分钟后结束会话。

## 接入

1. 按[原生预览约定](../../README.md)构建 StudioViewport，给工程的 `preview_ue_project` 绑定本机 Unreal 预览服务。
2. 用 `studio_service_manage` 配置本机接入点。选择 `kind=cli`，`address` 使用上述服务的同一个 UnrealEditor.exe 绝对路径。配置服务时设置该 endpoint、`capability=metahuman/engine_action`、`operation=creator.refine`。输入契约见[适配器 SCHEMA](../../mcp/infrastructure/services/adapters/creator.py)。运行时固定使用适配器的参数校验。
3. 用 `studio_service_bind` 将项目 `engine_action` 绑定到该服务。用 `studio_service_dispatch` 的 `probe=true` 检查本机程序和模块配置。探测不启动编辑器。
4. 角色与其唯一 .uproject 均需在同一 character 资产类型登记。精修任务选择角色的 fileId 和相应检查点。面部使用 `identity`，身体使用 `body_fit`。新项目的面部工作视图为 `creator_face_work`，身体为 `body_compare`。已有项目需单独在流程实例中声明视图及其检查项引用。

## 调用

通过 `studio_service_dispatch(project=项目名, key="engine_action", inputs=参数对象)` 调用。每次都传 task_id 和 action。除 begin 和 status 外还需传当前 session。修改和保存还需传上次回读的 revision，过期请求会被拒绝。先 inspect 再根据本角色的数据选择控制点或参数。

| action | 输入与结果 |
|---|---|
| begin | 默认显示原生窗口。可用 visible=false 在桌面会话中隐藏窗口，或传 from_candidate 从当前任务的同包路径候选继续。返回 session、revision 和窗口信息 |
| status | 查询本任务会话。连接中断后先检查状态和任务候选，避免重复操作 |
| inspect | 读取 landmarksMm 数组或 constraints 字典。身体数据是 UE 约束范围、激活状态和目标值 |
| view | frame 选 face、body 或 neck。yaw 为 −180 到 180 的整数度。只移动相机 |
| face | moves 为 1 到 32 项，每项包含不重复的零基 index 和三维 delta_mm。按 UE 坐标传入毫米增量，服务限制单轴单步不超过 5 mm。返回各点移动前后的读数 |
| body | constraint 选 inspect 返回的参数名。value 使用 Creator 的原生单位和范围，一次只设置一个参数 |
| reset | 关闭并重新打开工作副本的资产编辑器，核对初始控制点或约束，复位失败则结束会话 |
| save | candidate 使用新的名称，仅允许 1 到 64 位英文字母、数字、下划线和连字符。提交本次原生编辑、保存工作副本、关闭 UE 并更新任务候选索引 |
| discard | 不登记候选，结束会话 |

一次修改只涉及面部或身体。要连续调整两者，先保存面部结果并按项目要求复核 Save Pose，再以已选版本进行身体调整。只使用 Creator 公开控制点和 Body Constraints。不要向服务提交脚本、文件路径、DNA 或外部形体状态。

## 候选与复核

每次启动在任务 `Work/Creator/<session>/` 创建独立的 UE 工程，复制 Content 下的资产包及其附属文件。目录中同时保留会话日志。应预留足够的本机空间。工程使用内置 MetaHuman 与 Python 模块，不加载源工程的自定义启动脚本、插件或关卡。需要这些内容的检查继续使用对应的原生工程流程。

保存后重新读取 `studio_task_get.previews`，根据工作视图的参数声明将 candidate 传给 `studio_editable_preview`。工作帧不写入 Evidence。验收留证通过 `studio_artifact_preview` 单独读取。服务不替换登记源，不执行验收或发布。
