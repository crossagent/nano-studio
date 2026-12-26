> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../../docs/protocol-design.md)。

# 维护详情中的展示组件

[业务术语](../../docs/studio-design-v8.md#0-业务术语数据类别呈现模式卡片与详情分开)区分 Card Preview、Reference View、Editor View 与 Artifact View。这里的组件目录不是详情路由。

维护现有组件时，在 `editors/<组件 ID>/` 或 `views/<组件 ID>/` 中修改 `render.js`。样式可放在同目录的 `style.css`，用组件自己的类名限制作用范围。双图示例见 [render.js](views/image_pair_compare/render.js) 和 [style.css](views/image_pair_compare/style.css)。

Editor View 使用工程详情中当前任务的 `editableSources[]` 展示各可编辑源及其原生入口 `nativeDocument`，按 `sourceTypes` 关联 `editableResources[]` 的工具槽和预览入口。类型归属、操作许可及候选由服务端解析，组件只决定显示方式。Agent 通过 `studio_task_get` 获取相同的可编辑源信息。

## 输入与输出

每个组件定义同步函数 `render(container, data, helpers)`。在 container 下创建 DOM，对预览等异步操作使用 click 回调。组件在独立函数作用域内运行。不要读取项目全局变量、调用 MCP 或根据审核状态推断权限。

| 参数 | 交付展示组件 | 可编辑源组件 |
|---|---|---|
| data | typeId、label、shape、files、props | typeId、label、taskId、sources、props |
| helpers | add、click、file、preview | add、click、shell |
| 空状态 | files 为空时可以显示占位说明 | 任务源文件始终来自当前 Task；创建前不读取任何源文件 |

- `add(parent, tag, text, className)` 创建并返回 DOM 节点，文字通过 textContent 写入。
- `click(parent, label, callback)` 创建按钮，外壳处理忙碌状态和错误。
- `file(parent, item)` 展示一个交付文件。`await preview(item)` 请求当前任务已冻结的图像或文稿，结果包含 image 或 text；已发布的 GLB 可返回 model。
- `shell(tags)` 绘制标准编辑器外框、当前类型匹配的源文件、空状态和创作工具接手预留位。组件只提供额外标签。

## 新建一个展示组件

创建 `views/compact_list/render.js`，示例如下。

```js
function render(container, { label, files }, { add, file }) {
  const card = add(container, 'article');
  add(card, 'h3', label);
  for (const item of files) file(card, item);
}
```

在 [views/bindings.json](views/bindings.json) 中将需要使用该视图的类型的 artifactView 改为 compact_list。新增 Editor 时对应修改 [editors/bindings.json](editors/bindings.json) 的 editorView。展示选项只放在 viewProps 中，禁止放入事件处理器和脚本。

[bundle.py](bundle.py) 只注册仓库内指定目录下的 render.js，组件 ID 使用小写字母、数字和下划线，以字母开头。MCP 读取资源时将组件与外壳组装成唯一的 `ui://studio/workbench.html`，无需启动前端服务器或提交生成物。重新读取 MCP 资源后可见修改。

## 独立验证

在仓库根目录运行 `node --test tests/test_components.mjs`。测试遍历所有组件，使用空数据和模拟 DOM，不加载工作台。需要交互时参考 [双图预览测试](../../tests/test_components.mjs)，用内存数据实现 preview。测试双图单个组件可运行以下命令。

```powershell
node --test --test-name-pattern=image_pair_compare tests/test_components.mjs
```

## 工作台导航与交付阅读器

MCP App View 是 AI 制作成果的只读汇报界面。项目导航为「参考｜进度｜任务｜产物」，另设只读的「交付标准」。管理和调度由 Agent 通过 MCP 工具执行。仅在 Editor 保留禁用的创作工具接手入口。默认打开任务集合，关卡只做筛选。集合与详情的入口分别用 render…Collection 和 render…View 命名。参考在 Reference View 只读查看；任务在 Editor View 打开；发布产物在 Artifact View 查看，不跳转编辑。卡片默认只渲染元信息；真正的 Card Preview 仅在 Gallery 且预览可用时按需加载。参考和产物默认画廊，任务默认列表，各自保存模式。

静态 GLB 阅读器仅读取已发布 Output 的原冻结快照，无 CDN 或外部资源请求。它只检查静态内嵌三角几何、节点变换、固定中性光照；不渲染贴图、动画、骨骼或压缩扩展。在线上限 8 MiB、15 万三角面；不能预览的仍可查阅交付元数据。在现有发布/导出流程中查询原文件，不通过网页编辑。

支持文件下载的 MCP 宿主通过协商的 `ui/download-file` 接收 PNG/JPEG/WebP 与 GLB 的原始冻结字节。不支持该能力的宿主明确提示使用现有本机导出；工作台不会改写宿主沙箱或尝试降级绕过限制。

### Card Preview 性能与部署

- 仅可视卡片在集合首屏渲染后隐式调用只读 `studio_card_preview`，无需等待预览进入详情；画廊为候选缩略图预留固定比例的区域，真实图像到达不会推移卡片按钮。List、非可见条目和无候选的条目不发送请求；前端最多 2 个预览同时在途、每次工作台快照最多缓存 96 个缩略图。
- 服务端另外限制 2 个同时生成任务并让媒体工作在线程内执行，不占住 MCP 请求主循环。图片和视频派生小型 WebP；已支持的静态 GLB 在服务端生成真实三角网格的简化线框 PNG。每张二进制不超过 24 KiB、最长边 240 px，同时设置输入上限与视频解码时限；不把原图、原模型或整段原视频传给卡片。模型缩略图是几何预览，不代表材质和灯光。
- 操作员可在现有未提交的 `studio.local.json` 中设置 `cardPreviewFfmpeg` 为可信本机 FFmpeg 绝对路径，重启后仍生效；可用 `STUDIO_PREVIEW_FFMPEG` 覆盖，未配置则查找运行 MCP 的 PATH。缺少可用解码器、格式不支持、对象过大或损坏时不假造预览。工作台保留只读详情；不会改源文件、创建发布记录或引入网络解码依赖。
