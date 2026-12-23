# 顶层包与入口的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

```mermaid
flowchart TD
  n0["Schema"]
  n1["application"]
  n2["compat"]
  n3["core"]
  n4["domain"]
  n5["infrastructure"]
  n6["migrate_git_history"]
  n7["migrate_validation"]
  n8["network"]
  n9["review_local"]
  n10["server"]
  n11["tools"]
  n12["ui"]
  n1 --> n0
  n1 --> n2
  n1 --> n4
  n1 --> n5
  n2 --> n5
  n3 --> n1
  n3 --> n4
  n3 --> n5
  n4 --> n0
  n5 --> n0
  n6 --> n1
  n6 --> n5
  n7 --> n1
  n7 --> n4
  n7 --> n5
  n8 --> n5
  n9 --> n1
  n9 --> n4
  n10 --> n0
  n10 --> n1
  n10 --> n5
  n10 --> n8
  n10 --> n11
  n10 --> n12
  n11 --> n0
  n11 --> n1
```
