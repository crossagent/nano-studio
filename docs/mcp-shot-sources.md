> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# Nano Studio：接入已采用素材与本机审核

## 接入现有正式版本

1. 本机 `studio.local.json` 先注册项目根。如用 `STUDIO_CONFIG` 指定其他位置，把 `studio.adopted.local.json` 放在它旁边。`*.local.json` 已被 Git 忽略；不要提交项目正文、制作媒体、真实版本清单或凭据。
2. 本机映射的 `projects` 键是 `project.json` 的 `name`，不是界面显示的带根前缀项目 ID。每张已采用视觉板对应一个 `paired_chapters` 条目，其中 `chapter_id`、`board_artifact`、`board_release`、`text_artifact`、`batch` 对应项目发布记录；`scope` 声明幕、场、镜表和上游文字发布版本；`shots` 按该板实际录入完整镜号的后缀。
3. 对已经核验的文字分镜、视觉板、白模和首帧，在 `pins` 按发布 ID 记录每个 `release.json` **原始字节**的 SHA-256。运行 `Get-FileHash -LiteralPath <发布清单> -Algorithm SHA256`。程序也核对文件路径与内容摘要、两边同一完整镜号、相同审核收据和白模/首帧互链。不要把“看到文件”当作采用。
4. `studio_project_get(project=...)` 的 `adoptedSources` 返回可用版本；在「交付结果」可读文本、看图和播放小视频。若需要检查异常，按顺序核对记录状态、作用域、清单 pin、实物摘要。不将目录名、文件名、最新时间戳或相同尾号当作证据。

### 本机映射示例

下例全是占位示例。真实条目放在项目所在机器的本机映射，不放到工具源码。

~~~json
{
  "projects": {
    "example": {
      "marker_sources": [],
      "paired_chapters": [
        {
          "chapter_id": "CH01",
          "text_artifact": "SCRIPT1",
          "board_artifact": "CH01-BOARD-B",
          "board_release": "CH01-BOARD-B-R01",
          "batch": "APPROVED-SET-R01",
          "scope": {
            "act": "act01",
            "scene": "example-scene-b",
            "shot_table": "CH01",
            "shot_table_version": "SCRIPT1-R02"
          },
          "shots": ["B010"],
          "pins": {
            "SCRIPT1-R02": "<64 位小写 SHA-256>",
            "CH01-BOARD-B-R01": "<64 位小写 SHA-256>",
            "CH01-B010-PREVIS-R01": "<64 位小写 SHA-256>",
            "CH01-B010-KEY-R01": "<64 位小写 SHA-256>"
          }
        }
      ]
    }
  }
}
~~~

- 同章多块板分别映射，可共用上游文字分镜。`scene` 是该板稳定的项目作用域，不匹配时要用明确镜表映射，不能猜。当前发布清单适配 `-PREVIS-R01` / `-KEY-R01`；新版本格式先升级声明与测试，不改原文件名硬套。
- `marker_sources` 只给没有 release.json、但现存 Markdown 内有明确采用记录的历史定稿用：每条填 `id/title/version/path/sha256/scope/marker`。限本项目 `assets/` 下文本，只读浏览，不能顶替成套镜头视频输入。
- 章节合片、旧工作工程、候选和“当前版”指针不自动转成单镜产物或新任务。预览上限为文本 256 KiB、PNG 5 MiB、小 MP4 2 MiB；超限不自动转码。新增组先在隔离项目测试，不批量改老任务或补写审核历史。

## 提取镜头输入

通过 `studio_task_create` 创建镜头任务（`target_id="shot"`）。用 `file_id` 选择注册文件，用 `input_task_ids` 按顺序指定同镜白模和首帧的已发布任务 ID，再调用 `studio_task_pull_inputs` 锁定输入。剪辑同样按顺序指定已发布任务。历史采用清单仅供只读查阅，不能代替发布任务。

提取不修改正式媒体、不运行 Blender 或 H3、不代表新镜头生成。正式写入前另加人工审核；Nano Studio 的内部交付发布不等同于复制进项目正式资产目录。

## 本机人工审核

交付要求标明 `human` 时，操作员在本机终审。批准后调用 `studio_task_publish`，传入对应的 `validation_id` 发布。操作员先看核验记录、证据与待交付的产物，在工具工程根目录打开**本机交互式终端**，选择相应动作：

~~~powershell
.venv/Scripts/python.exe -B mcp/review_local.py 'example' 'T-0123456789abcdef' approve
~~~

可选动作 `approve`、`reject`、`publish`。终端列出项目、任务、类型与登记源、上游、验收版本和候选导出。写核验意见，并照提示输入动作和完整任务 ID。终审通过后可另行发布。只有写任务状态/记录，不替换原项目资产。若显示项目正在修改，先刷新并重试；若进程确已退出仍被阻塞，由维护者查清无其他工作再处理残留锁。该方式限制 MCP 的入口，不是通用身份认证；应由有权操作该本机项目的人运行。

逐项核验与最终验收见 [Nano Studio 设计](studio-design-v8.md#核验与终审)。隔离集成测试运行 tests/test_graph.py；浏览器回归见 tests/test_ui.py。
