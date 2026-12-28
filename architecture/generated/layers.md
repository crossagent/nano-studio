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
  n6["task_closeout"]
  n7["transport"]
  n8["validation"]
  n9["working"]
  n0 --> n1
  n2 --> n1
  n2 --> n7
  n3 --> n2
  n4 --> n2
  n4 --> n7
  n4 --> n8
  n4 --> n9
  n6 --> n0
  n6 --> n1
  n6 --> n5
  n6 --> n9
  n7 --> n1
  n8 --> n0
  n8 --> n1
  n8 --> n5
  n9 --> n0
  n9 --> n1
  n9 --> n5
```
