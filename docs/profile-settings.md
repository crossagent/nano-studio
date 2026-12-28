# Settings 与静态 Profile

配置示例见 [profiles.example.json](../ops/cloud/profiles.example.json)。把审核后的 profiles 放进规划端私有文件。按可用工具组合填写，Task Agent 通过同一入口读取配置。示例名称用于说明填法，实际能力须由本机规范工具确认后登记。

| 字段 | 用法 |
|---|---|
| label | 便于区分的静态名称 |
| capabilities | work、validation 各自支持的能力与等级 1–5 |
| rules | 与 capabilities 使用相同的工具组键。Preferred 优先、Allowed 允许、Forbidden 禁止使用 |

Task Agent 通过 `registry_list(group="validation")` 等调用读取相应能力和规则。禁止项也会显示，缺少工具组表示未声明。选用规则与工具公钥授权分开。规划服务没有自动匹配、实时可用性、接单保证或模型账户记录。

例如 Dot 即使能使用多台机器也只需一个 Profile。Codex on Home 和 Codex on Mac 可以分开配置。笔记本若只有通用文件检查工具，只能登记 artifact_review。完成原生验证后才可加入 ue_level_validation。两个并发检查无需添加 Profile。
