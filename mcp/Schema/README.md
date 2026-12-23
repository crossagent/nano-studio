# Studio 当前协议

这里维护 MCP 执行生产时使用的协议字段和结构约束。每种结构只定义一次。修改协议时直接更新当前定义，旧格式样本只用于验证拒绝和迁移行为。

| 文件 | 职责 |
| --- | --- |
| [pipeline.py](pipeline.py) | Pipeline 版本、资产类型引用、组件、检查点、制作方法、验收视图、检查与交付 |
| [transfer.py](transfer.py) | 通用文件分块、传输上限、完整文件摘要和注册源修订记录 |
| [project.py](project.py) | 工程清单、可编辑源登记、类型和文件范围的失效记录、Task 的工作流绑定、输入锁定、验收结果和终审记录 |
| [asset_type.py](asset_type.py) | 资产类型、原生资源、组件和导出声明 |
| [validators.py](validators.py) | 自动检查器的输入、可读目录和指标，以及可选用的内容校验 ID |
| [file_types.py](file_types.py) | 可编辑源和交付文件的格式、数量及服务槽约束 |
| [preview.py](preview.py) 与 [previews/](previews/) | 预览协议、参数和载荷。显示名和默认值由业务配置提供 |
| [execution.py](execution.py) | 外部执行交接与回执及其 [导出 Schema](execution/v2.schema.json)，版本独立于 Pipeline |
| [common.py](common.py) | 通用标识符、字段与严格校验基类 |

[协议设计总纲](../../docs/protocol-design.md) 规定演进方向。[共享模板](../../pipelines/) 表达制作经验。工程可以保留定制规范，所有实例均使用同一份 Pipeline Schema。Task 的执行日志与历史快照保留原始内容，不参与旧版规则推断。

模型只负责数据约束。[pipelines](../domain/pipelines/) 编译流程并校验跨文件引用，[checkpoints](../domain/checkpoints/) 校验检查点图和核验范围。MCP 启动时检查当前模板与工程，在 `studio_project_list.errors` 查看异常。修改协议后，应覆盖当前模板、工程实例、旧格式拒绝和同版本缺字段四类测试。
