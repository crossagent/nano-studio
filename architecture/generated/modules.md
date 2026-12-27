# 一级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

## temporal 层内依赖

```mermaid
flowchart TD
  n0["temporal.bindings"]
  n1["temporal.lifecycle"]
  n2["temporal.models"]
  n3["temporal.registry"]
  n4["temporal.store"]
  n5["temporal.tools"]
  n6["temporal.workbench"]
  n0 --> n2
  n1 --> n0
  n1 --> n2
  n1 --> n4
  n4 --> n2
  n5 --> n1
  n5 --> n2
  n5 --> n3
  n5 --> n6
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
  n6["spatial.provider"]
  n7["spatial.repository"]
  n8["spatial.tools"]
  n9["spatial.validator"]
  n3 --> n2
  n4 --> n2
  n6 --> n0
  n6 --> n2
  n6 --> n3
  n6 --> n4
  n6 --> n5
  n6 --> n7
  n8 --> n0
  n8 --> n6
```

## 跨包导入明细

| 导入方 | 直接依赖 |
| --- | --- |
| `review_local` | `temporal.lifecycle`、`temporal.models`、`temporal.store` |
| `server` | `exchange`、`spatial.provider`、`spatial.repository`、`spatial.tools`、`spatial.validator`、`temporal.store`、`temporal.tools` |
| `spatial.actions` | `exchange` |
| `spatial.provider` | `exchange` |
| `spatial.tools` | `exchange` |
| `spatial.validator` | `exchange` |
| `temporal.bindings` | `exchange` |
| `temporal.lifecycle` | `exchange` |
| `temporal.models` | `exchange` |
| `temporal.store` | `exchange` |
| `temporal.tools` | `exchange` |
| `temporal.workbench` | `exchange` |
