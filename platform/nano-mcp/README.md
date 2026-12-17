# Nano Studio MCP

`platform/nano-mcp/` is Nano Studio’s single maintained app source. It is an MCP App embedded in a host, with `制作` and `浏览`. It does not serve a standalone web workbench. `/` returns 404; `/health`, `/mcp`, and the pinned, same-service media range route are local protocol infrastructure, not a website. Business actions use `nano_artifact_manage` and `nano_artifact_edit`. Open, settings, and health checks are infrastructure.

## Windows clean checkout

From the repository root, with Python 3.11+ available, run:

```powershell
.\platform\nano-mcp\Start-Nano.ps1 -InstallDependencies
```

This creates an isolated venv under the ignored local runtime. Later runs can pass `-Python <runtime>\.venv\Scripts\python.exe`. Set `NANO_RUNTIME_DIR` for a different state root; set `NANO_PROJECT_ROOT` if operating on an approved separate project checkout. Do not aim a test at the live runtime. Bindings are loopback only, default 4292. Existing listeners are never stopped by the runner. Chromium/FastMCP host can connect to `http://127.0.0.1:4292/mcp`. For Codex use the local operator configuration example, without any account/restart automation. Stdio supports protocol tools; clickable review of actual image/video needs the same Nano HTTP media transport, not another server.

Copy `machine-profile.example.json` plus `production-bindings.example.json` and `production-pins.example.json` into the runtime as `machine-profile.json` and `production-pins.json` and `production-bindings.json`. Empty pins mean production capabilities stay blocked; the MCP workbench, categories and settings still work. Fill only independently reviewed local production provenance; don't paste credentials into either file. The ComfyUI adapter calls loopback ComfyUI directly; it never imports the retired Nano gateway or calls the old web server. It requires the checked-in H3 graph digest, approved first frame and reference guide bytes, an idle queue, and Windows resource gates. No Turbo/fallback generation. Configure Blender or FFmpeg by absolute local executable path in the private profile; active media operations verify their scope and pinned bytes.

## Upgrade from the old local installation

1. Keep the old running process and assets untouched while planning: `python platform/nano-mcp/migrate-state.py <old-runtime> <new-runtime>` (read-only).
2. At a safe cutover, pause producer writes, stop **only** the old Nano process and run the same command with `--apply`. It creates a SQLite backup/transfer preserving asset IDs, hashes and review history; it refuses to overwrite an existing destination. The old runtime remains untouched. Existing read-only output roots stay referencable; future outputs are configurable under the local runtime. Keep a protected copy of the old database. Install local pins and machine settings, then open the repository app on the agreed port.
3. Readiness: use a **new** state directory with `python platform/nano-mcp/smoke_mcp.py` from the pinned environment. It checks official MCP SDK initialization, exact tool surface, resource and `/` 404 without Blender, GPU, ComfyUI, Codex or edits to historical records. Read-only configure checks aren't evidence of an actual generation.
4. Rollback: stop only the new Nano process and return to the previously saved service and DB. Reconcile any new writes rather than replacing history blindly. No Codex, ComfyUI or Blender process is restarted automatically.

The old `frontend/`, `server/` and `local/` implementations were untracked and are not shipped or needed in a clean checkout. Do not delete someone's local folders as part of applying this repository change; retain private backups separately. Store state, tokens, installation profile, output media, and generated receipts only outside tracked source.

## Production scope

Existing exact 030/040 source variants, scoped H3 status/submit/collect/register, visual review, and rollback coexist. R6 historical and director motion are different profiles. Cockpit R02 is a separate Scene 02 Shot 03 motion-only preview, not the Scene 01 Shot 030 and not a generated or dubbed shot. The cockpit H3 readiness plan requires its native guide, independently approved aligned photo, workflow/output and dialogue verification; the app does not pretend the cockpit generation lane is released. `plan_reel` gives all five exact upstream shot requirements. `execute_reel` is gated by independently reviewed candidate IDs and SHA, does not auto-adopt, and leaves the original files untouched. A draft without checked Mandarin dialogue is explicitly marked unfinished; the caption cue can only be attached after approved same-SHA dialogue and must use the real formal text and in-cockpit frames.

## Formal H3 input preparation (010 / 020)

After an independent reviewer signs the aligned 608×256 PNG and the exact R6 guide in the configured task, use `nano_artifact_edit` with `operation:"h3_prepare"`, `source_key:"r6-original"`, and `shot_id:"S01-010"` or `"S01-020"`. Omit `confirmed` for a read-only checklist. With `confirmed:true`, Nano verifies the pinned F0 and guide, reuses or transfers those exact bytes to **loopback** ComfyUI, validates the installed input selectors, and writes the task’s new `work/input-receipt.json` and `work/batch.json`. Nothing is submitted for generation. Existing verified receipts are returned without writes; a partial pre-existing receipt is an explicit blocker, not an instruction to overwrite history. A separate reviewed `h3_submit` call still controls execution and resource gates. No private source files or additional web endpoint is needed.
