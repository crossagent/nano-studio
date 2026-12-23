# infrastructure.services 二级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

公开入口为 `dispatch`、`registry`、`vault`。动态加载的适配器不产生静态导入边。

```mermaid
flowchart TD
  n0["adapters"]
  n1["dispatch"]
  n2["manager_client"]
  n3["registry"]
  n4["runs"]
  n5["sessions"]
  n6["store"]
  n7["vault"]
  n0 --> n2
  n0 --> n4
  n0 --> n5
  n0 --> n6
  n0 --> n7
  n1 --> n0
  n1 --> n4
  n3 --> n1
  n3 --> n6
  n4 --> n6
  n6 --> n2
  n7 --> n6
```

## 跨二级模块的文件依赖

| 导入方 | 直接依赖 |
| --- | --- |
| `adapters.blender` | `store` |
| `adapters.cloud_video` | `runs.ledger` |
| `adapters.cloud_video` | `runs.queued` |
| `adapters.creator` | `sessions.connection` |
| `adapters.creator` | `sessions.lifecycle` |
| `adapters.fal_queue` | `vault` |
| `adapters.h3` | `runs.local` |
| `adapters.http` | `vault` |
| `adapters.manager` | `manager_client` |
| `dispatch` | `adapters` |
| `dispatch` | `runs.queued` |
| `registry` | `dispatch` |
| `registry` | `store` |
| `runs.ledger` | `store` |
| `store` | `manager_client` |
| `vault` | `store` |
