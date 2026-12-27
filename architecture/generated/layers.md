# 顶层包与入口的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

```mermaid
flowchart TD
  n0["exchange"]
  n1["review_local"]
  n2["server"]
  n3["spatial"]
  n4["temporal"]
  n1 --> n4
  n2 --> n0
  n2 --> n3
  n2 --> n4
  n3 --> n0
  n4 --> n0
```
