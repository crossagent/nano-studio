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

## Cockpit camera and 22-second assembly

The revised cockpit is the separate `cockpit-sync-r03` profile and formal `S02-03`, not S01-030 and not the older cockpit motion-only playback. Its source camera, approved neutral motion, speech-timing reference, 96 native frames, 107 padded frames and distinct appearance first frame are independently bound by local config and matching receipts. Public example values are intentionally empty. A timing reference is not approved dialogue.

Use `h3_prepare`, `h3_status`, `h3_submit`, `h3_collect` and `register_h3` through `nano_artifact_edit` with `source_key:"cockpit-sync-r03"`, `shot_id:"S02-03"`. The first of these prepares only; actual generation still requires confirmation and live resource gates. The input receipt protects the appearance approval, source animation, neutral/guide, exact camera/timing and formal script. The dialogue instruction must come from the formal source inside the runtime, never in this source package. Original generated MP4 is retained, and only the leading 96 formal frames enter the candidate.

Picture review and dialogue are distinct. In the cockpit candidate, use the optional same-version dialogue review only after actually hearing the approved Mandarin line and checking lip timing. The 528-frame/22-second assembly `plan_reel` / `execute_reel` requires exactly five current approved H3 pictures, four exterior plus the independent cockpit, never substitutes preview or older technical footage, and keeps each source SHA and real ComfyUI receipt. The explicitly unverified-dialogue path is a picture edit only. Optional approved same-dialogue SRT is a separate file, not burned in. Editing and volume continuity are still a separate human review; don't assume that assembling or hearing one shot automatically approves soundtrack level, broadcast mix, or final adoption.

## Register a bound local editorial derivative

Use `nano_artifact_edit {operation:"plan_h3_derivative", source_key:"local-editorial", artifact_id, media_sha256, shot_id, category:"shot"}` with `media_sha256` the **original generated parent** checksum. A machine operator may bind one already-created local edit, its receipt and its recipe hash in local configuration. This accepts no caller file paths or URLs, never executes the recipe, and requires the exact original signed return, actual render UUID and raw SHA, output SHA, formal scene interval and a real original-audio track. With `register_h3_derivative` and explicit confirmation, it stores a separate, fully decoded, timestamp/unique-frame checked candidate, not a new H3 inference. The original return and bytes remain intact. The new candidate needs its own same-SHA independent picture/audio review before it can feed a reel. A re-encode/no-op, an unbound manifest, or a material change outside the approved window does not qualify.
