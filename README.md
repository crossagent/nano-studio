# Nano Studio

**Human-AI Collaborative AI Orchestration Framework for Real Production**
**面向真实生产的人机协作 AI 调度框架**

[Live Showcase (EN)](https://xstudiolab.top/en/nano-studio/) · [项目介绍页（中文）](https://xstudiolab.top/nano-studio/) · [Architecture](docs/studio-design.md) · [Protocol Spec](docs/protocol-design.md) · [Pipeline V8](docs/pipeline.md)

---

## Why Nano Studio

Generative AI often stalls at one-shot "prompt gacha" and fails to enter real production pipelines. **Nano Studio** bridges project pipeline definitions, quality gates, and execution tools into a structured human-AI workflow:

- **Editable Source as Truth** — Keeps native project files intact under Git versioning; Agents iterate on real editable assets instead of disposable exports.
- **Reusable Workflows & Automated Validation Gates** — Codifies team best practices into stage **Skills**, milestone **Checkpoints**, and independent **Validation** evidence so failures loop back locally before human final sign-off.
- **Quality Decoupled from Execution Tools** — Tasks own quality standards; Services own execution efficiency. Swap underlying models, local DCC/engine tools, cloud services, or external Agents without compromising acceptance criteria.

> **中文简介**：Nano Studio 是一个专门负责人机协作的 AI 调度框架，解决 AI 生成「只会反复抽卡、难以融入真实生产流程」的痛点。它在原生可编辑工程（Editable Source）上将团队最佳实践、阶段目标与质量标准沉淀为可复用流程与自动化验证门禁，把重复制作与阶段自动验收交给 AI 推进，把创意方向、关键决策与最终把关留给人，且更换模型或工具不影响整套交付标准。

---

## 5-Stage Production Lifecycle

```mermaid
flowchart LR
  A["01 Editable Source<br/>Native Git-tracked files"] --> B["02 Checkpoint<br/>Stage contract & deps"]
  B --> C["03 Stage Skill<br/>Reusable craft & rules"]
  C --> D["04 Validation<br/>Native preview & checks"]
  D -- "Failed: localize & revise" --> C
  D -- "Passed + Human sign-off" --> E["05 Deliverable<br/>Versioned release"]
```

| Stage | Role | Key Contract |
|---|---|---|
| **01 · Editable Source** | Native master files & references | Task pins `fileId` + `gitCommit` in `project.json` |
| **02 · Checkpoint** | Explicit milestone target | Defines input dependencies, boundaries, and required checks |
| **03 · Stage Skill** | Reusable production craft | Captures tool usage, domain conventions, and failure lessons |
| **04 · Validation** | Independent verification | Native-tool previews, quantitative checks, traceable evidence (`studio_task_validate`) |
| **05 · Deliverable** | Clean multi-target export | Exports only assets passing mandatory checkpoints under human approval |

---

## Software Architecture

Nano Studio enforces a strict **4-Layer Architecture** ([`docs/studio-design.md`](docs/studio-design.md)) with explicit protocol schemas ([`mcp/Schema/`](mcp/Schema/)). The **Domain** and **Infrastructure** layers never import each other.

```mermaid
flowchart TB
  subgraph Presentation["Presentation Layer"]
    Tools["mcp/tools (MCP API)"]
    UI["mcp/ui (Workbench App)"]
  end
  subgraph Application["Application Layer"]
    App["mcp/application (Project Management & Task Orchestration)"]
  end
  subgraph Core["Isolated Core Layers (No Cross-Import)"]
    Domain["mcp/domain<br/>Production State, Checkpoints & Permissions"]
    Infra["mcp/infrastructure<br/>Git Workspaces, Service Adapters & Native Preview"]
  end
  Schema["mcp/Schema (Pipeline V8 Contracts)"]

  Tools --> App
  UI --> App
  App --> Domain
  App --> Infra
  Schema -. validates .-> Presentation
  Schema -. validates .-> Core
```

### Repository Map

| Path | Purpose |
|---|---|
| [`mcp/tools/`](mcp/tools/) & [`mcp/ui/`](mcp/ui/) | Streamable HTTP MCP server entry (`mcp/server.py`) and interactive Workbench UI |
| [`mcp/application/`](mcp/application/) | Project initialization, task scheduling, validation & publishing orchestration |
| [`mcp/domain/`](mcp/domain/) | Pure production state machine, checkpoint dependencies & permission rules |
| [`mcp/infrastructure/`](mcp/infrastructure/) | Isolated Git workspace adapters, local/remote service bindings, native preview |
| [`mcp/Schema/`](mcp/Schema/) | Pipeline V8 JSON schemas validating templates, project manifests & tasks |
| [`pipelines/`](pipelines/) | Domain workflow templates (`metahuman`, `video`, `shared`) |
| [`platform/`](platform/) | Shared engine/tool adapters & native viewport helpers |
| [`docs/`](docs/) & [`architecture/`](architecture/) | Architecture specs, protocol design & generated service dependency graphs |
| [`tests/`](tests/) | Automated contract, schema & orchestration test suite |

---

## Quick Start (Local MCP Server)

Requires Python 3.12+ and Git. Copy `studio.example.json` to `studio.local.json`, configure your local project root, and start the Streamable HTTP MCP server:

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item studio.example.json studio.local.json
./Studio.ps1 start
codex mcp add studio --url http://127.0.0.1:14659/mcp
```

Service management commands: `./Studio.ps1 status` · `./Studio.ps1 restart` · `./Studio.ps1 stop`.
Credentials entered via Workbench (`studio_workbench_open`) are encrypted client-side (Web Crypto) and stored locally with Windows DPAPI—plaintext secrets never enter prompts or configs.

---

## Documentation Index

- **Architecture & Boundaries**: [`docs/studio-design.md`](docs/studio-design.md) · [`architecture/generated/services.md`](architecture/generated/services.md)
- **Protocol & Pipeline V8**: [`docs/protocol-design.md`](docs/protocol-design.md) · [`docs/pipeline.md`](docs/pipeline.md) · [`DIRECTORY.md`](DIRECTORY.md)
- **Services, Security & Cloud Execution**: [`docs/service-configuration.md`](docs/service-configuration.md) · [`docs/cloud-video.md`](docs/cloud-video.md) · [`docs/external-execution-contract.md`](docs/external-execution-contract.md)
- **Runtime & Agent Operations Runbook**: [`docs/operations-notes.md`](docs/operations-notes.md) · [`AGENTS.md`](AGENTS.md)

---

## Showcase

Live interactive outputs and architecture notes: **https://xstudiolab.top/en/nano-studio/** (EN) · **https://xstudiolab.top/nano-studio/** (ZH)
