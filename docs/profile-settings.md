# Settings 与静态 Profile 范本

打开 `studio_workbench_open()`。Working Agent 与 Validation Agent 从同一份 `profiles` 按角色筛选。Project Settings 仅列出当前项目引用的逻辑 Repository。页面只读，更新由操作员编辑规划端私有 JSON，重新加载配置。

[可直接检查结构的 JSON 范本](../ops/cloud/profiles.example.json) 是配置片段，示例值没有接入真实账号或设备。把已核实的条目合并到 [planning.example.json](../ops/cloud/planning.example.json) 的同级 `profiles` 字段，缺省为空。示例中的能力、等级、环境与作用域都要按现场证据替换。

| Profile | 原生入口提示 | 可启动的工作环境示例 | 声明能力示例 |
|---|---|---|---|
| Dot | native_call | Home、Mac、Notebook | 文字制作与校验 |
| Codex on Home | native_send | Home | 文字、建模及相应检查 |
| Codex on Mac | native_send | Mac | 文字校验，展示仅验收角色 |
| Codex on xicel-laptop | native_send | xicel-laptop | 既有文件独验，artifact_review 等级 1 |

在 xicel-laptop 上用两个独立原生会话时，只需一个已核实的验收 Profile。参见[既有产物验收与只读网页](native-validation.md)。

一行代表一个手工维护的承接者。Dot 使用三处工具仍是一行。Notebook 在此为工作环境，只有存在另一套独立承接能力时才另配 Profile。同一个 Profile 可以使用多个会话，按不同角色声明不同能力。

1. `harness`、`scope` 只写原生宿主及非敏感别名。`entry` 提示从当前会话、原生 send 或原生调用进入。禁止在配置中写命令、URL、凭据、用户名密码、会话正文或模型预算。
2. `workspaces` 只填已验证能够启动、使用并释放工作区的环境。能 ping 通、能连 SSH、安装了编辑器都不足以证明能交付。
3. `capabilities.work` 只填已验证能 Init、工作、Save、Export、交付的能力和等级。`capabilities.validation` 只填能只读打开固定版本并生成检查回执的能力。未测试的角色或环境应省略。没有可验证能力时不登记该条。
4. 外部总调度 Agent 用 `registry_list(role="work")` 或 `registry_list(role="validation")` 查询说明，自行确认可用性、资源和发起方式。实际能否承接由接收端决定。Settings 无实时在线标志、实例统计、自动调度与心跳。
5. Profile 和信任根分离。配置能力不会授权任何签名者。承接需本次请求的真实工具初始化签名，交付再验导出或检查签名。外部角色还要匹配操作员独立配置的 attestor 和冻结的交接。

工作台的进度来自任务和结果。Profile 修改不会改写已提交版本、验收或在途工作请求。
