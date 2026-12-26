# infrastructure.services 二级模块的实际依赖

由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。仅统计仓库内显式 Python 导入，含函数内导入。

公开入口为 `credentials`、`dispatch`、`registry`。动态加载的适配器不产生静态导入边。

```mermaid
flowchart TD
  n0["adapters"]
  n1["credentials"]
  n2["dispatch"]
  n3["registry"]
  n4["resources"]
  n5["runs"]
  n6["sessions"]
  n7["store"]
  n8["vault"]
  n0 --> n5
  n0 --> n6
  n0 --> n7
  n0 --> n8
  n1 --> n7
  n1 --> n8
  n2 --> n0
  n2 --> n4
  n2 --> n5
  n3 --> n2
  n3 --> n4
  n3 --> n7
  n5 --> n7
  n6 --> n4
  n8 --> n7
```

## 跨二级模块的文件依赖

| 导入方 | 直接依赖 |
| --- | --- |
| `adapters.blender` | `sessions.blender` |
| `adapters.blender` | `store` |
| `adapters.capcut` | `sessions.capcut` |
| `adapters.cloud_video` | `runs.ledger` |
| `adapters.cloud_video` | `runs.queued` |
| `adapters.creator` | `sessions.connection` |
| `adapters.creator` | `sessions.lifecycle` |
| `adapters.fal_queue` | `vault` |
| `adapters.h3` | `runs.local` |
| `adapters.http` | `vault` |
| `credentials` | `store` |
| `credentials` | `vault` |
| `dispatch` | `adapters` |
| `dispatch` | `resources` |
| `dispatch` | `runs.queued` |
| `registry` | `dispatch` |
| `registry` | `resources` |
| `registry` | `store` |
| `runs.ledger` | `store` |
| `sessions.blender` | `resources` |
| `sessions.lifecycle` | `resources` |
| `vault` | `store` |
