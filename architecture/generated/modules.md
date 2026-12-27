# 一级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

[infrastructure.services 二级模块图](services.md)

## temporal 层内依赖

```mermaid
flowchart TD
  n0["temporal.bindings"]
  n1["temporal.lifecycle"]
  n2["temporal.migrate_sqlite"]
  n3["temporal.models"]
  n4["temporal.registry"]
  n5["temporal.store"]
  n6["temporal.tools"]
  n7["temporal.workbench"]
  n0 --> n3
  n1 --> n0
  n1 --> n3
  n1 --> n5
  n2 --> n5
  n5 --> n3
  n6 --> n1
  n6 --> n3
  n6 --> n4
  n6 --> n7
```

## spatial 层内依赖

```mermaid
flowchart TD
  n0["spatial.actions"]
  n1["spatial.blender_worker"]
  n2["spatial.cutlass_bundle"]
  n3["spatial.cutlass_editor"]
  n4["spatial.cutlass_fcpxml"]
  n5["spatial.editor"]
  n6["spatial.harness"]
  n7["spatial.provider"]
  n8["spatial.repository"]
  n9["spatial.tools"]
  n10["spatial.validator"]
  n3 --> n2
  n4 --> n2
  n6 --> n8
  n7 --> n0
  n7 --> n2
  n7 --> n3
  n7 --> n4
  n7 --> n5
  n7 --> n8
  n9 --> n0
  n9 --> n6
  n9 --> n7
```

## application 层内依赖

```mermaid
flowchart TD
  n0["application.editable_sources"]
  n1["application.export"]
  n2["application.pipelines"]
  n3["application.previews"]
  n4["application.project_manifest"]
  n5["application.projects"]
  n6["application.reference_registration"]
  n7["application.references"]
  n8["application.services"]
  n9["application.source_saves"]
  n10["application.task_inputs"]
  n11["application.task_store"]
  n12["application.tasks"]
  n0 --> n2
  n0 --> n4
  n1 --> n4
  n1 --> n11
  n3 --> n2
  n3 --> n4
  n3 --> n7
  n3 --> n8
  n3 --> n11
  n4 --> n2
  n5 --> n2
  n5 --> n4
  n5 --> n7
  n5 --> n11
  n6 --> n4
  n6 --> n7
  n7 --> n4
  n8 --> n2
  n8 --> n4
  n8 --> n9
  n8 --> n10
  n8 --> n11
  n9 --> n2
  n9 --> n4
  n9 --> n11
  n10 --> n7
  n11 --> n4
  n12 --> n0
  n12 --> n2
  n12 --> n3
  n12 --> n4
  n12 --> n7
  n12 --> n10
  n12 --> n11
```

## domain 层内依赖

```mermaid
flowchart TD
  n0["domain.acceptance"]
  n1["domain.artifacts"]
  n2["domain.checkpoints"]
  n3["domain.contracts"]
  n4["domain.editable_sources"]
  n5["domain.pipelines"]
  n6["domain.previews"]
  n7["domain.projects"]
  n8["domain.tasks"]
  n0 --> n6
  n2 --> n3
  n4 --> n6
  n5 --> n0
  n5 --> n2
  n5 --> n3
  n8 --> n0
  n8 --> n1
  n8 --> n2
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
| `application.editable_sources` | `domain.editable_sources`、`infrastructure.storage` |
| `application.export` | `domain.tasks`、`infrastructure.storage` |
| `application.pipelines` | `Schema`、`domain.contracts`、`domain.pipelines`、`infrastructure.storage` |
| `application.previews` | `Schema`、`compat`、`domain.acceptance`、`domain.editable_sources`、`domain.pipelines`、`domain.previews`、`domain.tasks`、`infrastructure.renderers`、`infrastructure.storage` |
| `application.project_manifest` | `Schema`、`domain.pipelines`、`domain.projects`、`infrastructure.storage` |
| `application.projects` | `compat`、`domain.checkpoints`、`domain.pipelines`、`domain.previews`、`domain.tasks`、`infrastructure.storage` |
| `application.reference_registration` | `infrastructure.storage`、`infrastructure.validators` |
| `application.references` | `infrastructure.storage` |
| `application.services` | `domain.editable_sources`、`domain.pipelines`、`domain.tasks`、`infrastructure.renderers`、`infrastructure.services`、`infrastructure.storage` |
| `application.source_saves` | `domain.editable_sources`、`domain.pipelines`、`domain.tasks`、`infrastructure.storage` |
| `application.task_inputs` | `domain.tasks`、`infrastructure.storage` |
| `application.task_store` | `Schema`、`domain.editable_sources`、`domain.tasks`、`infrastructure.storage` |
| `application.tasks` | `Schema`、`domain.acceptance`、`domain.artifacts`、`domain.checkpoints`、`domain.editable_sources`、`domain.pipelines`、`domain.previews`、`domain.tasks`、`infrastructure.storage`、`infrastructure.validators` |
| `compat` | `infrastructure.storage` |
| `core` | `application.export`、`application.pipelines`、`application.previews`、`application.project_manifest`、`application.projects`、`application.tasks`、`domain.artifacts`、`domain.pipelines`、`infrastructure.storage` |
| `domain.acceptance` | `Schema` |
| `domain.checkpoints` | `Schema` |
| `domain.contracts` | `Schema` |
| `domain.editable_sources` | `Schema` |
| `domain.pipelines` | `Schema` |
| `domain.previews` | `Schema` |
| `domain.projects` | `Schema` |
| `domain.tasks` | `Schema` |
| `infrastructure.services` | `Schema` |
| `infrastructure.storage` | `Schema` |
| `infrastructure.validators` | `Schema` |
| `migrate_checkpoints` | `application.project_manifest`、`application.task_store`、`compat`、`domain.projects`、`infrastructure.storage` |
| `migrate_editable_sources` | `application.project_manifest`、`application.task_store`、`domain.projects`、`domain.tasks`、`infrastructure.storage`、`migrate_checkpoints` |
| `migrate_git_history` | `application.project_manifest`、`application.task_store`、`infrastructure.storage` |
| `migrate_validation` | `migrate_editable_sources` |
| `network` | `infrastructure.storage` |
| `review_local` | `temporal.lifecycle`、`temporal.models`、`temporal.store` |
| `server` | `exchange`、`spatial.harness`、`spatial.provider`、`spatial.repository`、`spatial.tools`、`spatial.validator`、`temporal.registry`、`temporal.store`、`temporal.tools` |
| `spatial.actions` | `exchange` |
| `spatial.harness` | `exchange` |
| `spatial.provider` | `exchange` |
| `spatial.tools` | `exchange` |
| `spatial.validator` | `exchange` |
| `temporal.bindings` | `exchange` |
| `temporal.lifecycle` | `exchange` |
| `temporal.models` | `exchange` |
| `temporal.registry` | `exchange` |
| `temporal.store` | `exchange` |
| `temporal.tools` | `exchange` |
| `temporal.workbench` | `exchange` |
| `tools` | `Schema`、`application.editable_sources`、`application.export`、`application.pipelines`、`application.previews`、`application.projects`、`application.reference_registration`、`application.services`、`application.tasks` |
| `transition` | `Schema`、`exchange`、`infrastructure.storage`、`spatial.repository` |
