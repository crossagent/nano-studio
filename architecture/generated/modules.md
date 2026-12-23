# 一级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

[infrastructure.services 二级模块图](services.md)

## application 层内依赖

```mermaid
flowchart TD
  n0["application.assets"]
  n1["application.credential_entry"]
  n2["application.export"]
  n3["application.pipelines"]
  n4["application.previews"]
  n5["application.projects"]
  n6["application.reference_registration"]
  n7["application.references"]
  n8["application.services"]
  n9["application.task_inputs"]
  n10["application.task_store"]
  n11["application.tasks"]
  n12["application.workspace"]
  n0 --> n3
  n0 --> n10
  n0 --> n12
  n2 --> n10
  n2 --> n12
  n4 --> n3
  n4 --> n7
  n4 --> n8
  n4 --> n10
  n4 --> n12
  n5 --> n3
  n5 --> n4
  n5 --> n7
  n5 --> n10
  n5 --> n12
  n6 --> n7
  n6 --> n12
  n7 --> n12
  n8 --> n3
  n8 --> n9
  n8 --> n10
  n8 --> n12
  n9 --> n7
  n10 --> n12
  n11 --> n0
  n11 --> n3
  n11 --> n4
  n11 --> n7
  n11 --> n9
  n11 --> n10
  n11 --> n12
  n12 --> n3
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
| `application.credential_entry` | `infrastructure.services` |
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
| `credential` | `infrastructure.services` |
| `domain.acceptance` | `Schema` |
| `domain.assets` | `Schema` |
| `domain.checkpoints` | `Schema` |
| `domain.contracts` | `Schema` |
| `domain.pipelines` | `Schema` |
| `domain.previews` | `Schema` |
| `domain.projects` | `Schema` |
| `domain.tasks` | `Schema` |
| `infrastructure.storage` | `Schema` |
| `infrastructure.validators` | `Schema` |
| `migrate_git_history` | `application.task_store`、`application.workspace`、`infrastructure.storage` |
| `migrate_validation` | `application.task_store`、`application.workspace`、`domain.projects`、`infrastructure.storage` |
| `network` | `infrastructure.storage` |
| `review_local` | `application.projects`、`application.tasks`、`domain.acceptance` |
| `server` | `Schema`、`application.projects`、`infrastructure.renderers`、`network`、`tools`、`ui` |
| `tools` | `Schema`、`application.assets`、`application.credential_entry`、`application.export`、`application.pipelines`、`application.previews`、`application.projects`、`application.reference_registration`、`application.services`、`application.tasks` |
