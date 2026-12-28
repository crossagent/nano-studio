# 一级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

## planning 层内依赖

```mermaid
flowchart TD
  n0["planning.bindings"]
  n1["planning.config"]
  n2["planning.lifecycle"]
  n3["planning.models"]
  n4["planning.registry"]
  n5["planning.review_local"]
  n6["planning.service"]
  n7["planning.store"]
  n8["planning.tools"]
  n9["planning.workbench"]
  n0 --> n3
  n2 --> n0
  n2 --> n3
  n2 --> n7
  n5 --> n2
  n5 --> n3
  n5 --> n7
  n6 --> n7
  n6 --> n8
  n7 --> n3
  n8 --> n2
  n8 --> n3
  n8 --> n4
  n8 --> n9
```

## workflow 层内依赖

```mermaid
flowchart TD
  n0["workflow.config"]
  n1["workflow.integration"]
  n2["workflow.task"]
  n3["workflow.tools"]
  n4["workflow.workspace"]
  n2 --> n0
  n2 --> n1
  n2 --> n4
  n3 --> n0
  n3 --> n2
  n4 --> n0
```

## working 层内依赖

```mermaid
flowchart TD
  n0["working.actions"]
  n1["working.blender_worker"]
  n2["working.cutlass_bundle"]
  n3["working.cutlass_editor"]
  n4["working.cutlass_fcpxml"]
  n5["working.editor"]
  n6["working.measure"]
  n7["working.tools"]
  n3 --> n2
  n4 --> n2
  n6 --> n2
  n6 --> n4
  n7 --> n0
  n7 --> n3
  n7 --> n4
  n7 --> n5
```

## validation 层内依赖

```mermaid
flowchart TD
  n0["validation.artifacts"]
  n1["validation.evidence"]
  n2["validation.native"]
  n3["validation.report"]
  n2 --> n1
  n3 --> n0
  n3 --> n2
```

## spatial 层内依赖

```mermaid
flowchart TD
  n0["spatial.repository"]
```

## 跨包导入明细

| 导入方 | 直接依赖 |
| --- | --- |
| `planning.bindings` | `exchange` |
| `planning.config` | `exchange` |
| `planning.lifecycle` | `exchange` |
| `planning.models` | `exchange` |
| `planning.service` | `transport` |
| `planning.store` | `exchange` |
| `planning.tools` | `exchange` |
| `planning.workbench` | `exchange` |
| `review_local` | `planning.review_local` |
| `server` | `planning.config`、`planning.service`、`planning.workbench`、`transport`、`workflow.config`、`workflow.tools` |
| `transport` | `exchange` |
| `validation.native` | `delivery`、`spatial.repository` |
| `validation.report` | `exchange` |
| `workflow.config` | `exchange` |
| `workflow.integration` | `exchange`、`spatial.repository` |
| `workflow.task` | `delivery`、`exchange`、`spatial.repository`、`validation.report` |
| `workflow.tools` | `exchange`、`working.actions`、`working.measure`、`working.tools` |
| `workflow.workspace` | `exchange`、`spatial.repository`、`working.tools` |
| `working.actions` | `exchange` |
