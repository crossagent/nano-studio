# 一级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

[infrastructure.services 二级模块图](services.md)

## application 层内依赖

```mermaid
flowchart TD
  n0["application.assets"]
  n1["application.export"]
  n2["application.pipelines"]
  n3["application.previews"]
  n4["application.projects"]
  n5["application.reference_registration"]
  n6["application.references"]
  n7["application.services"]
  n8["application.task_inputs"]
  n9["application.task_store"]
  n10["application.tasks"]
  n11["application.workspace"]
  n0 --> n2
  n0 --> n9
  n0 --> n11
  n1 --> n9
  n1 --> n11
  n3 --> n2
  n3 --> n6
  n3 --> n7
  n3 --> n9
  n3 --> n11
  n4 --> n2
  n4 --> n3
  n4 --> n6
  n4 --> n9
  n4 --> n11
  n5 --> n6
  n5 --> n11
  n6 --> n11
  n7 --> n2
  n7 --> n8
  n7 --> n9
  n7 --> n11
  n8 --> n6
  n9 --> n11
  n10 --> n0
  n10 --> n2
  n10 --> n3
  n10 --> n6
  n10 --> n8
  n10 --> n9
  n10 --> n11
  n11 --> n2
```

## domain 层内依赖

```mermaid
flowchart TD
  n0["domain.acceptance"]
  n1["domain.artifacts"]
  n2["domain.assets"]
  n3["domain.checkpoints"]
  n4["domain.contracts"]
  n5["domain.pipelines"]
  n6["domain.previews"]
  n7["domain.projects"]
  n8["domain.tasks"]
  n0 --> n6
  n2 --> n3
  n3 --> n4
  n5 --> n0
  n5 --> n3
  n5 --> n4
  n8 --> n0
  n8 --> n1
  n8 --> n2
  n8 --> n3
  n8 --> n5
```

## infrastructure 层内依赖

```mermaid
flowchart TD
  n0["infrastructure.renderers"]
  n1["infrastructure.services"]
  n2["infrastructure.storage"]
  n3["infrastructure.validators"]
  n0 --> n2
  n1 --> n2
  n3 --> n2
```

## 跨包导入明细

| 导入方 | 直接依赖 |
| --- | --- |
| `application.assets` | `domain.assets`、`infrastructure.storage` |
| `application.export` | `infrastructure.storage` |
| `application.pipelines` | `Schema`、`domain.contracts`、`domain.pipelines`、`infrastructure.storage` |
| `application.previews` | `Schema`、`compat`、`domain.acceptance`、`domain.pipelines`、`domain.previews`、`domain.tasks`、`infrastructure.renderers`、`infrastructure.storage` |
| `application.projects` | `compat`、`domain.assets`、`domain.checkpoints`、`domain.pipelines`、`domain.previews`、`domain.tasks`、`infrastructure.storage` |
| `application.reference_registration` | `infrastructure.storage`、`infrastructure.validators` |
| `application.references` | `infrastructure.storage` |
| `application.services` | `domain.tasks`、`infrastructure.renderers`、`infrastructure.services`、`infrastructure.storage` |
| `application.task_inputs` | `domain.tasks`、`infrastructure.storage` |
| `application.task_store` | `Schema`、`domain.tasks`、`infrastructure.storage` |
| `application.tasks` | `Schema`、`domain.acceptance`、`domain.artifacts`、`domain.assets`、`domain.pipelines`、`domain.previews`、`domain.tasks`、`infrastructure.storage`、`infrastructure.validators` |
| `application.workspace` | `domain.pipelines`、`domain.projects`、`infrastructure.storage` |
| `compat` | `infrastructure.storage` |
| `core` | `application.export`、`application.pipelines`、`application.previews`、`application.projects`、`application.tasks`、`application.workspace`、`domain.artifacts`、`domain.pipelines`、`infrastructure.storage` |
| `domain.acceptance` | `Schema` |
| `domain.assets` | `Schema` |
| `domain.checkpoints` | `Schema` |
| `domain.contracts` | `Schema` |
| `domain.pipelines` | `Schema` |
| `domain.previews` | `Schema` |
| `domain.projects` | `Schema` |
| `domain.tasks` | `Schema` |
| `infrastructure.services` | `Schema` |
| `infrastructure.storage` | `Schema` |
| `infrastructure.validators` | `Schema` |
| `migrate_git_history` | `application.task_store`、`application.workspace`、`infrastructure.storage` |
| `migrate_validation` | `application.task_store`、`application.workspace`、`domain.projects`、`infrastructure.storage` |
| `network` | `infrastructure.storage` |
| `review_local` | `application.projects`、`application.tasks`、`domain.acceptance` |
| `server` | `Schema`、`application.projects`、`infrastructure.renderers`、`network`、`tools`、`ui` |
| `tools` | `Schema`、`application.assets`、`application.export`、`application.pipelines`、`application.previews`、`application.projects`、`application.reference_registration`、`application.services`、`application.tasks` |
