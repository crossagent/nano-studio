> **V8 参考**　本文描述旧版目录、模板或运行方式。新候选的入口、配置和传输约定见[双 MCP 协议](../docs/protocol-design.md)。

# Nano Studio 架构设计：View ↔ 工作流模板 ↔ 资源池

> 历史范围：本文描述原 platform/nano-mcp 的编排方案，原文 Editor View 指制作参数入口。现行 Nano Studio MCP App 的业务命名见 [Nano Studio 设计概念与执行边界](studio-design-v8.md) 中的术语表；现行 Editor View 指一个选定 Task 的详情。

> 本文档定义 Nano Studio（`platform/nano-mcp/`）在**无完整账号体系**前提下，以 **「Editor View（参数入口与预览） ↔ Workflow Template（工作流即桥接与模板） ↔ Resource Pool（跨机资源池）」** 为核心的三层配置与编排架构。

---

## 1. 核心理念：从“工具配置”收口为三层同构模型

无论是本机 Blender 3D 预演、4090 工作站上的 ComfyUI，还是云端 OpenRouter / 火山方舟 Seedance API，对创作工作台来说本质完全同构：

```mermaid
flowchart LR
  EV["Layer 3: Editor View（制作页）\n参数对话框 + 实时图像/视频/对照预览"]
  WT["Layer 2: Workflow Template（工作流模板）\nview(inputs, preview) + resource(capability, adapter, params)"]
  RP["Layer 1: Resource Pool（设置页资源池）\nNodes(机器节点) + Tools(API/本地资源) + Secrets(密钥) + Profiles(环境方案)"]

  EV -- "按 view.inputs 动态渲染表单" --> WT
  WT -- "按能力/桥接优先级解析目标" --> RP
  EV -. "调优后另存/单模板导出" .-> WT
```

1. **Layer 1 · Resource Pool（资源池）— 在「⚙ 设置」中维护**
   - 把所有云端 API、局域网/隧道 HTTP 服务、控制机本地 CLI 可执行程序统一视为**带能力标签的计算资源（Tool Resource）**，挂载到**计算节点（Node：`cloud` / `local` / 远程机器）**上。
   - **只描述资源本身与连接方式**（在哪台机器、如何鉴权、支持什么能力），不混入具体创作任务的参数。
   - **Profiles（环境方案）** 用于一键切换当前机器偏好的资源组合（如 `all-api` 全云端便携、`local-default` 本地主力、`hybrid-studio` 混合模式）。
2. **Layer 2 · Workflow Template（工作流即自定义桥接）— 核心可移植资产**
   - **工作流本身就是前端参数与底层资源之间的桥接定义**，无需额外堆叠独立的 `Bridge` 概念。
   - 每个模板由两部分组成：
     - `view`：声明在制作页呈现的预览形式（`preview`：`image` / `image_compare` / `video` / `video_compare` / `text` / `audio`）与参数入口列表（`inputs`：字段键名、标签、类型、默认值、范围或枚举选项）。
     - `resource`：声明所需能力槽位（`capability`）、可选首选资源（`preferred_tool_id`）、默认模型（`model`）、执行适配器标识（`adapter`）、固定参数（`fixed_params`）及输入映射（`bindings`）。
   - **单模板可独立导出 / 导入**：只携带流程的 `view` 与 `resource` 抽象要求，**绝不携带本机路径、局域网 IP 或密钥**；导入另一台机器时可直接重绑定（`rebind_tool_id`）到目标机器资源池，或自动回退到当前方案对应能力的默认资源。
3. **Layer 3 · Editor View（制作页参数入口）**
   - 选中一个工作流模板后，工作台依据 `template.view.inputs` 动态渲染参数输入对话框，并联动上方图像/视频预览区。
   - 支持执行前**按同能力临时切换目标资源**，调参验证满意后一键 **「另存为新模板」**，将当前参数默认值与资源绑定固化进模板库。

---

## 2. 数据结构与字段规范

### 2.1 `nodes`（执行节点）
- 内置节点 `cloud`（云端）与 `local`（本机）受保护不可删除。
- 自定义远程节点（`type: "remote"`，如 `gpu-4090`）必填合法的 `http://` / `https://` `host`（不允许内嵌 `user:pass@`），可选 `auth_credential_ref`。

### 2.2 `tools`（异构资源实例）
按 `transport` 统一纳管四类资源：
- `api`：云端 HTTP API（OpenRouter、火山方舟 Seedance、OpenAI 兼容接口）→ 绑定 `cloud` 节点，必填 `base_url` 与 `credential_ref`。
- `http_service`：局域网/本机 HTTP 服务（如本机或 4090 机器的 ComfyUI）→ 必填 `endpoint`，可选 `credential_ref`（优先于节点级 `auth_credential_ref`）。
- `local_cli`：控制机本地可执行程序（Blender、FFmpeg）→ 必须绑定 `local` 节点，`executable` 禁止 UNC `\\` 与重解析点。
- `remote_runner`：预留远端 CLI 执行代理 → 必填 `endpoint`（`/health` 探活），支持工具级或节点级凭证。

### 2.3 `templates`（工作流模板）
示例（Blender 单帧构图微调与云端视频生成在结构上完全同构）：

```json
{
  "id": "blender-camera-reframe",
  "label": "Blender · 镜头构图微调",
  "category": "key",
  "description": "锁定 R6 白模与 Look 场景，调整相机帧号与焦距并输出对比单帧。",
  "view": {
    "preview": "image_compare",
    "editable_source": {
      "label": "用 Blender 打开原工程精修",
      "kind": "local_app",
      "resource_id": "blender-local",
      "source_binding": "preview_source_blend",
      "enabled": false
    },
    "inputs": [
      { "key": "frame", "label": "场景帧", "type": "number", "default": 276, "min": 270, "max": 285, "step": 1 },
      { "key": "zoom", "label": "焦距倍率", "type": "number", "default": 1.12, "min": 1.0, "max": 1.2, "step": 0.01 },
      { "key": "shift_x", "label": "横向微移", "type": "number", "default": 0, "min": -0.04, "max": 0.04, "step": 0.01 }
    ]
  },
  "resource": {
    "capability": "previs_3d",
    "preferred_tool_id": "blender-local",
    "model": "",
    "adapter": "blender_compose_s030",
    "fixed_params": { "width": 320, "height": 134 },
    "bindings": { "frame": "frame", "zoom": "zoom", "shift_x": "shift_x" }
  }
}
```

### 2.4 `profiles`（环境方案与覆盖参数）
- `defaults[capability]`：`{ "tool_id": "...", "model": "...", "params": {} }`
- `workflows[template_or_slot_id]`：支持对任意模板 ID 或标准工作流槽位做方案级覆盖 `{ "tool_id": "...", "model": "...", "params": {} }`。

### 2.5 `secrets`（独立凭证存储）
- `studio-config.json` 严禁出现 `api_key`、`secret`、`token`、`password` 等敏感字段，仅存 `credential_ref` 标识符。
- 真实凭证独立保存于 `secrets.json`，且进程环境变量优先级更高（`OPENROUTER_API_KEY`、`ARK_API_KEY`、`NANO_SECRET_<REF>`）。

---

## 3. 解析优先级与就绪判定

当制作页或调度器解析模板 `template_id` 时，按如下顺序确定最终资源与参数：

1. **资源解析优先级**（均校验具备该模板声明的 `capability`）：
   `制作页临时指定 override_tool_id` → `active_profile.workflows[template_id]` → `active_profile.defaults[capability]` → `template.resource.preferred_tool_id`
2. **参数合并优先级**（后者覆盖前者）：
   `template.resource.fixed_params` ＜ `profile 绑定中的 params` ＜ `单次运行传入的 override_params`
3. **静态配置就绪 vs 在线探测**：
   - `config_ready`（`ready`）：仅校验工具/节点已启用、凭证已配置、本地 CLI 文件存在等**静态前提**；
   - `online`（连通性探测）：通过非计费探测（`--version`、`/system_stats`、`/models`、`/health`）确认远程/本地服务当前真实可达，二者在 UI 中明确区分显示。

---

## 4. 安全边界、无账号过渡与存储分层

1. **App 独占可见性**：`nano_save_settings` 与 `nano_integrations` 严格限定 `meta={"ui":{"visibility":["app"]}}`，**大模型不可调用配置读写或密钥管理接口**；`nano_state` 与导出 JSON 仅返回掩码（如 `sk-o***daf2`）和来源标记。
2. **显式节点白名单**：允许连接到已登记并通过 URL 校验的远程节点（替换旧版死写 `127.0.0.1:8xxx` 的限制），禁止重定向与任意未登记 URL，禁止 CLI 使用 UNC `\\` 或重解析点。
3. **无账号体系平滑演进**：保留 `owner_id`（默认 `"local"`）与 `node_id`，不引入注册/登录摩擦；保持外部 5 个 MCP Tool 名称与 `requirements.lock` / `smoke_mcp.py` 兼容。
4. **存储位置**：`studio-config.json` 与 `secrets.json` 存放于 `${NANO_CONFIG_DIR}` 或 `${NANO_RUNTIME_DIR}`（默认 `local/nano-mcp/`），均不进入 Git；首次启动自动兼容迁移旧版 `machine-profile.json` 与 SQLite `settings`。

---

## 5. 界面分工（设置页 × 制作页）

- **⚙ 设置页（资源与模板管理）**：
  - 顶部方案切换栏：直观展示全部方案（当前方案标明生效状态，非激活方案直接提供切换与删除按钮，支持复制新建与全部连通性检查）。
  - **资源池（`resources`）**：节点管理 + 云端 API / 本地与跨机服务工具管理 + 本机工具自动探测一键填入 + 单资源非计费测试连接。
  - **工作流模板与方案路由（`templates`）**：当前方案默认能力绑定 + 模板目录编辑 + **单模板便携导出 / 导入（支持资源重绑定）**。
  - **密钥与存储（`secrets`）**：只写不回显凭证表 + 输出目录与 Blender 96×64 隔离验证 + 整份脱敏配置备份导入/导出。
- **制作页（Editor View）**：
  - 在「制作」工作台内提供 **工作流模板入口（View ↔ Resource）**：按当前交付分类筛选模板、按 `view.inputs` 动态渲染参数框、显示资源就绪状态与同能力资源切换下拉、支持一键 **另存为新模板**。
  - **人机协同扩展点（框架占位）**：模板 `view.editable_source` 预留 `kind`（`local_app` / `web_ui` / `reveal_folder`）、`resource_id`、`source_binding` 与 `enabled` 字段（当前默认 `false` 仅作界面占位）；未来启用时须严格限定为 `APP` 界面触发并做白名单路径校验。
