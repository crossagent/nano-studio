# 修改一个 Editor 或 View

维护现有组件时，在 `editors/<组件 ID>/` 或 `views/<组件 ID>/` 中修改 `render.js`。样式可放在同目录的 `style.css`，用组件自己的类名限制作用范围。双图示例见 [render.js](views/image_pair_compare/render.js) 和 [style.css](views/image_pair_compare/style.css)。

## 输入与输出

每个组件定义同步函数 `render(container, data, helpers)`。在 container 下创建 DOM，对预览等异步操作使用 click 回调。组件在独立函数作用域内运行。不要读取项目全局变量、调用 MCP 或根据审核状态推断权限。

| 参数 | View | Editor |
|---|---|---|
| data | typeId、label、shape、files、props | typeId、label、taskId、sources、props |
| helpers | add、click、file、preview | add、click、shell |
| 空状态 | files 为空时可以显示占位说明 | 无当前任务时 taskId 可为空，sources 可能来自项目历史源文件 |

- `add(parent, tag, text, className)` 创建并返回 DOM 节点，文字通过 textContent 写入。
- `click(parent, label, callback)` 创建按钮，外壳处理忙碌状态和错误。
- `file(parent, item)` 展示一个交付文件。`await preview(item)` 请求当前任务已冻结的图像或文稿，结果包含 image 或 text。
- `shell(tags)` 绘制标准编辑器外框、当前类型匹配的源文件、空状态和服务槽。组件只提供额外标签。

## 新建一个视图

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

在仓库根目录运行 `node --test tests/test_components.mjs`。测试遍历所有组件，使用空数据和模拟 DOM，不加载工作台。需要交互时参考 [双图与审核测试](../../tests/test_components.mjs)，用内存数据实现 preview 或 change。测试双图单个组件可运行以下命令。

```powershell
node --test --test-name-pattern=image_pair_compare tests/test_components.mjs
```
