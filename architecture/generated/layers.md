# 顶层包与入口的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

```mermaid
flowchart TD
  n0["Schema"]
  n1["application"]
  n2["compat"]
  n3["core"]
  n4["domain"]
  n5["exchange"]
  n6["infrastructure"]
  n7["migrate_checkpoints"]
  n8["migrate_editable_sources"]
  n9["migrate_git_history"]
  n10["migrate_validation"]
  n11["network"]
  n12["review_local"]
  n13["server"]
  n14["spatial"]
  n15["temporal"]
  n16["tools"]
  n17["transition"]
  n18["ui"]
  n1 --> n0
  n1 --> n2
  n1 --> n4
  n1 --> n6
  n2 --> n6
  n3 --> n1
  n3 --> n4
  n3 --> n6
  n4 --> n0
  n6 --> n0
  n7 --> n1
  n7 --> n2
  n7 --> n4
  n7 --> n6
  n8 --> n1
  n8 --> n4
  n8 --> n6
  n8 --> n7
  n9 --> n1
  n9 --> n6
  n10 --> n8
  n11 --> n6
  n12 --> n15
  n13 --> n5
  n13 --> n14
  n13 --> n15
  n14 --> n5
  n14 --> n6
  n15 --> n5
  n16 --> n0
  n16 --> n1
  n17 --> n0
  n17 --> n5
  n17 --> n6
  n17 --> n14
  n17 --> n15
```
