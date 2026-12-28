# 一级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

## planning 层内依赖

```mermaid
flowchart TD
  n0["planning.bindings"]
  n1["planning.config"]
  n2["planning.lifecycle"]
  n3["planning.models"]
  n4["planning.review_local"]
  n5["planning.service"]
  n6["planning.store"]
  n7["planning.tools"]
  n8["planning.workbench"]
  n0 --> n3
  n2 --> n0
  n2 --> n3
  n2 --> n6
  n4 --> n2
  n4 --> n3
  n4 --> n6
  n5 --> n6
  n5 --> n7
  n6 --> n3
  n7 --> n2
  n7 --> n3
  n7 --> n8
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
| `workflow.config` | `exchange` |
| `workflow.integration` | `exchange`、`spatial.repository` |
| `workflow.task` | `delivery`、`exchange`、`spatial.repository` |
| `workflow.tools` | `exchange` |
| `workflow.workspace` | `exchange`、`spatial.repository` |
