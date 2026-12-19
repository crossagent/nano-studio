# Studio

[Studio 设计概念与执行边界](docs/studio-design.md) · 项目、流程、关卡、修改服务、终端与交付

Studio 是一个 MCP App。工作台由宿主加载原生 HTML、CSS 和 JavaScript。项目和流程由同一套 5 个工具管理。生产软件由人工或其他独立工具操作。流程里的工具名、文件格式和验收标准都是说明文字，不会触发程序执行。

## 安装与打开

在仓库根目录用 Python 3.12 执行以下命令。首次运行才需要复制配置。编辑 studio.local.json，填写本机真实的项目根目录，再注册 MCP。

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item studio.example.json studio.local.json
codex mcp add studio -- "$PWD/.venv/Scripts/python.exe" "$PWD/mcp/server.py"
```

调用 `studio_open()` 选择项目，或用 `studio_open(project="films/demo")` 直达。项目标识由根目录前缀和一级目录名组成。前缀用来区分同名目录。配置中的 default 只用于新建表单的初选，已有项目始终按自己的声明打开。根目录不得互相嵌套，须与工具仓库分开。可用 STUDIO_CONFIG 指定配置文件绝对路径。

## 项目声明

每个项目根目录只用一个 project.json。目录缺少声明、流程不存在或声明损坏时，控制台显示修复提示，其他项目可以正常打开。

```json
{
  "name": "demo",
  "description": "短片镜头与声音制作",
  "pipeline": "nano",
  "enabled": []
}
```

name 和 pipeline 必填。enabled 列出该流程启用的可选节点开关。sources 可按节点序号关联项目 Source 下的源文件。项目自己的其他字段不参与流程选择。

## 流程与交付

- `pipelines/*.json` 与工具同仓。文件名与 id 一致。按 checkpoints 顺序展示，requires 只能引用前面的节点 id。已有任务保存了节点 id 和序号，勿在原流程中重排，结构变更时创建新流程。
- `studio_list` 浏览项目与节点，`studio_project` 创建项目。创建时指定 template、prefix、name，可附 description 和 enabled。
- `studio_task` 支持 create、prepare、submit、reject、approve、publish。项目内 Pipeline/任务ID/Source 保留可编辑源，Inputs 接收上游副本，Output/资产类型/ 存放交付，Evidence 放验收证据。可编辑源格式和艺术标准由人核验。
- 提交时冻结文件到项目 Objects。退回后可重交。验收通过后单独发布，上游版本变化时须重新提取和验收。`studio_preview` 在工作台内预览任务所属的 PNG 或 JPEG，最大 5 MiB。
- 旧素材目录仅供查阅，每个目录最多显示 30 项。历史制作数据库不会自动导入或标记为已发布。新版本按整个项目记录，各镜头可分别创建任务，依赖取上游节点最新发布版本。

## 验证

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests
.venv/Scripts/python.exe tests/test_ui.py
```

浏览器测试需要 Node、Playwright、Chrome 和编译好的 MCP Apps Host。设置 STUDIO_HOST_DIST 指向含 index.html 和 sandbox.html 的目录，可用 PLAYWRIGHT_MODULE 和 CHROME_PATH 指定本机安装位置。测试临时启用同一 MCP 服务的 HTTP 传输，所有写入限于临时项目。
