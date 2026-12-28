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

## working 层内依赖

```mermaid
flowchart TD
  n0["working.actions"]
  n1["working.blender_worker"]
  n2["working.config"]
  n3["working.cutlass_bundle"]
  n4["working.cutlass_editor"]
  n5["working.cutlass_fcpxml"]
  n6["working.editor"]
  n7["working.service"]
  n8["working.tools"]
  n9["working.workspace"]
  n4 --> n3
  n5 --> n3
  n7 --> n8
  n7 --> n9
  n8 --> n0
  n8 --> n9
  n9 --> n0
  n9 --> n3
  n9 --> n4
  n9 --> n5
  n9 --> n6
```

## validation 层内依赖

```mermaid
flowchart TD
  n0["validation.artifacts"]
  n1["validation.config"]
  n2["validation.evidence"]
  n3["validation.native"]
  n4["validation.report"]
  n5["validation.service"]
  n6["validation.tools"]
  n3 --> n2
  n4 --> n0
  n4 --> n3
  n5 --> n4
  n5 --> n6
  n6 --> n0
```

## spatial 层内依赖

```mermaid
flowchart TD
  n0["spatial.repository"]
```

## 跨包导入明细

| 导入方 | 直接依赖 |
| --- | --- |
| `delivery` | `exchange` |
| `planning.bindings` | `exchange` |
| `planning.config` | `exchange` |
| `planning.lifecycle` | `exchange` |
| `planning.models` | `exchange` |
| `planning.service` | `transport` |
| `planning.store` | `exchange` |
| `planning.tools` | `exchange` |
| `planning.workbench` | `exchange` |
| `review_local` | `planning.review_local` |
| `server` | `planning.config`、`planning.service`、`planning.workbench`、`transport`、`validation.config`、`validation.service`、`working.config`、`working.service` |
| `task_closeout` | `delivery`、`exchange`、`spatial.repository`、`working.config`、`working.workspace` |
| `transport` | `exchange` |
| `validation.config` | `delivery`、`exchange` |
| `validation.native` | `delivery`、`spatial.repository` |
| `validation.report` | `exchange` |
| `validation.service` | `delivery`、`spatial.repository` |
| `validation.tools` | `exchange` |
| `working.actions` | `exchange` |
| `working.config` | `delivery`、`exchange` |
| `working.service` | `delivery`、`spatial.repository` |
| `working.tools` | `exchange` |
| `working.workspace` | `exchange`、`spatial.repository` |
