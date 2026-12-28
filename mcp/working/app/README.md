# 编辑 App · EditView

本目录预留给 Task Workflow，目前没有独立页面。页面只使用 Task Workflow 当前实例和工具，不跨目录加载规划或验收页面。

- 展示工作副本时标明当前 revision 和未保存状态。用 Task Workflow 返回的 revision 发起下一次操作。
- 区分当前帧、上次保存的预览与已交付版本。修改后保留旧预览的版本标记，不能将其标为实时画面或验收结果。
- 由 [Task Workflow](../../workflow/workspace.py) 管理工作槽、保存和导出。[Cutlass](../../../docs/cutlass-tools.md) 是其中的本机编辑器，页面不启动进程、不解包工程。

视频预览应保留原始宽高比，限制播放器高度，支持行内播放，并在可访问名称中标明画面来源。
