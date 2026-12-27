# Cutlass Working Agent: direct native toolbox

This capability extends the existing split Planning / Working Agent design. It does not
restore a Service, adapter registry, legacy session business object or global editor.

```mermaid
flowchart LR
  P["Planning MCP: Task / Plan / Checkpoint, frozen versions and review gate"]
  D["External caller selects a local endpoint"]
  W["Working Agent MCP: video_editing, revision + local slot"]
  C["Cutlass 0.9.2: one native stdio MCP session"]
  G["Content repository: immutable .cutlass / MP4 / FCPXML"]
  R["Independent read-only Working Agent: inspect exact bytes"]
  P -->|WorkRequest| D -->|agent_init / call / save / deliver| W
  W -->|native editor commands only| C
  W -->|versioned outputs + signed proof| G
  G -->|separate replica| R
  R -->|signed inspection + reviewer decision| P
```

## Operator configuration (new candidate only, not a live migration)

The local Working Agent config may include the existing operator-verified Windows
Cutlass executable, for example:

```json
{
  "role": "working_agent",
  "agent": "worker",
  "root": "D:/isolated-editor-slot",
  "repositories": {"assets": "D:/content-replica"},
  "readOnly": false,
  "abilities": {"writing": 3, "modeling": 3, "video_editing": 2},
  "cutlass": "D:/nano-video-studio/local/cutlass/0.9.2/cutlass.exe"
}
```

The tool checks the historical pin, SHA-256
`bdb7eac60feea3368d5a256fa48b90ab4f13fcf1609b84e6c1d9bbe217de186b`.
It checks the actual native MCP server name/version/required operations again on
connection. Do not copy executables, secrets, or operator config to the source repo.
The independent validation endpoint declares `video_editing`, `readOnly: true`
and its own signing identity/repository; it does not require the editor.
No actual deployment configuration is modified by this candidate.

## First production request and subsequent saves

The request explicitly names the `.cutlass` source (with a version when resuming), pinned inputs and ordered outputs. An existing export target needs its own version. Only this local editor enforces the native source/media formats. The first Save cannot overwrite an existing source without a base.

The caller keeps the signed Init admission for submission with the actual result. Use
the returned lease and outer revision for every call. Direct semantic actions:

- `{"kind":"cutlass_inspect","query":"ops place trim"}` discovers real native edit
  syntax, or query `project`, `track main`, `segment ID`, `materials`.
- `{"kind":"cutlass_import","source":{"repository":"assets","file":"Input/clip.mp4","version":"<commit>"},"material_id":"shot","media_type":"video"}`
  imports only an auxiliary exact input ref from the same frozen request.
  It creates a private media copy. Absolute paths, repository metadata,
  ungranted versions, scripts, settings, speech/model/network tools and
  arbitrary native operations are not available.
- `{"kind":"cutlass_edit","requests":[{"op":"set_canvas_size","width":480,"height":480,"ratio":"1:1"},{"op":"set_frame_rate","fps":5}]}`
  applies an actual native batch; `dry_run:true` does not commit. Use native
  `ops` discovery for supported edit syntax.
- `{"kind":"cutlass_history","direction":"undo"}`, `redo`;
  `{"kind":"cutlass_look","time_us":200000}` requests a real native JPEG.
- `agent_save` serializes the genuine native project, pinned local media copies,
  and the same-version actual native MP4 into a portable `.cutlass` ZIP. This
  is not a generated CapCut `.draft`. Native render must succeed; a stub or
  CPU test input is never a production preview.
- `agent_deliver` produces a distinct declared MP4 (the native video, decoded to
  verify frames and audio) or the strict editable [FCPXML interchange subset](cutlass-interchange.md)
  from the exact pinned `.cutlass`. FCPXML is not native Cutlass rendering; unpack
  its same-version source's Media/ directory beside the XML. Unsupported
  timeline features fail instead of silently flattening or dropping edits.
- Deliver uses the saved version for every declared output. Planning verifies
  signer, same editable version, exact output destinations and later independent
  review. Native mutation after export is refused. Expired, cancelled or released
  Cutlass leases close the process and remove the private editor workspace.
  Only immutable repository versions survive; no task silently resumes a dirty
  session or reuses a private Cutlass project across callers.

Bounds: one local slot, 300-second native timeline, 1920-pixel maximum edge,
integer 1–30fps in the new direct actions, 256 MiB archive/transfer ceiling,
64 KiB/128 native operations per typed edit. The pinned binary internally
chooses graphics and codec backends. Do not infer a CPU-only render from
`CUDA_VISIBLE_DEVICES=-1`; the current isolated acceptance deliberately did
not invoke native preview/render on GPU-shared Home.

## Preview and review

The Working MCP workspace provider owns the edit lease. Use its current
revision, even when Cutlass reports a different native revision. If a change
loses its response, query the lease with `agent_status` before retrying.

- **Editing.** Compare the same microsecond position with `cutlass_look`
  before and after a change. For titles, inspect the actual glyphs after
  reopening on the target machine. The archive does not include system fonts.
- **Saved source.** The embedded `preview.mp4` belongs to that save. Further
  edits make it stale. Reopen the pinned source to check the timeline and
  text placement.
- **Review.** For video review declare an MP4 output. Inspect the exact
  delivered version on an authorized read-only endpoint. A source reference
  alone grants no access to the editable project or its embedded preview.
  Keep the original inspection tied to that submission across later edits.

## Verification

`STUDIO_TEST_CUTLASS=<verified local executable>` with
`python -B -m unittest discover -s tests -p "test_cutlass*.py"` exercises real
native project creation/inspect, native dry-run revision, genuine pinned media
import/cut, undo/redo, native JSON/ZIP member transport and reopen (without
render), first-lease projected WorkRequest and actual independent FCPXML
signature/receipt/approval on isolated loopback MCP instances. The synthetic
CPU-generated MP4 is an input/transport test fixture, not a native render.

Only in a separately approved idle render window set
`STUDIO_TEST_CUTLASS_RENDER=1` for the full native MP4 + FCPXML handoff test,
including real `agent_save`, same-frame readback after reopening the native
source, and independent full MP4 decode. The optional render fixture has a non-musical
calibration pulse in a retained source range and a different one in the omitted
range; waveform/envelope timing and removed-frequency rejection, then actual
reopen/re-export picture/audio comparison, are required. The detector itself
has executed positive and negative CPU-only controls. This remains a release blocker until
observed PASS. No real project/CP04–07 migration or production load is performed.
