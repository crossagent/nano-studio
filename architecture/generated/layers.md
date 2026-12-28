# 顶层包与入口的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

```mermaid
flowchart TD
  n0["delivery"]
  n1["exchange"]
  n2["planning"]
  n3["review_local"]
  n4["server"]
  n5["spatial"]
  n6["transport"]
  n7["validation"]
  n8["workflow"]
  n9["working"]
  n2 --> n1
  n2 --> n6
  n3 --> n2
  n4 --> n2
  n4 --> n6
  n4 --> n8
  n6 --> n1
  n7 --> n0
  n7 --> n1
  n7 --> n5
  n8 --> n0
  n8 --> n1
  n8 --> n5
  n8 --> n7
  n8 --> n9
  n9 --> n1
```
