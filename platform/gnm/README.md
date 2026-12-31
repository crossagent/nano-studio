# GNM Landmark Review

Independent GNM v4 Landmark Editor MCP for Nano Studio CP02/CP03. The browser is offline,
self-contained, and does not send images or corrections anywhere. Do not commit generated
HTML, private input images, models or review JSON containing the source images.

Use the official GNM environment after GLR + GMR initialization (inputs.json, fit/landmarks.npz, fit/initial.npz). Use --stage fitted only for a complete run with fit/optimized.npz and fit/projected.npz to diagnose reprojection.
Example:

    python platform/gnm/build_review.py --run <run-dir> --model-dir <official-model-dir> --output <private-review-dir>

The compact tier maps sparse-68 barycentric reference locations to same-region nearest
GLR vertices within 2.5 model mm, plus proposed ear-extremity anchors. They are candidates,
not exact Google per-point names. Professional tier covers dense facial features; full
tier retains all 729 landmark IDs. Counts are derived from the model, not hard-coded.
Self-occlusion is an estimate from projected fitted mesh depth. Human external occlusion
review is required. Teeth and tongue default hidden; only expose when requested.
Coordinates exported in original oriented source-image pixels, never browser crop pixels.
Unreviewed model observations are not equivalent to human approval.

CP03 reviewers open the generated HTML in Chrome, select same-number points and mark
visible/uncertain/hidden/corrected. Export JSON and attach to the Nano Studio task.
The import rejects mismatched image and model hashes. A trial import does not replace
the fitted head. CP04 applies only explicit review changes to a new observation file,
then runs the unmodified official optimizer to completion. `apply_review.py --run <run-dir> --model-dir <official-model-dir> --review <review.json> --output <new-landmarks.npz>` validates model/image hashes, initial coordinates and point IDs, converts corrected coordinates back to fitting canvas and excludes human-marked hidden/uncertain points. It never increases a weight or silently un-masks a point. The Task Agent loads the new NPZ into a fresh fitting collection through the official Landmarks API. No automatic fitting is invoked by the validation tool.

CP05 compares 729 canonical vertices and the 625 skin subgroup, plus other regions.
CP06 locks the accepted 253-dimensional identity, model/metadata hashes, neutral 17821
vertices and original 729 indices. No Mesh editing or production UE changes.

Nano Studio: project causal-stage-host, Activity gnm-landmark-review, Plan
gnm-neutral-head-workflow. Old Blender red-dot evidence remains historical.


## Independent Editor MCP

Run with the Nano Studio MCP Python dependency environment, one process per assigned task workspace:

    python -B platform/gnm/editor_server.py --workspace <task-review-workspace>

The stdio server is independent of Planner/Task Workflow. Tools: review_open, review_status, review_set_tier, review_get_point, review_propose, review_reset, review_import, review_save, review_export_html. The MCP App resource provides the same three-mode editor, with explicit save back to the Editor; offline HTML remains usable and can return a JSON file. Workspace-relative file access only, new files only. Agent proposals are not human signoff; the Nano Studio CP03 gate remains authoritative. Host configurations should bind the actual task workspace, not grant a global root.

### Boundary

    Nano Studio Planner / Task Workflow (unchanged)
       | binds source/outputs and human gates
       v
    Task Agent -> independent GNM Landmark Editor MCP
       | review observations / human UI / review JSON
       v
    Official GNM Fitter (separate external production tool) -> identity asset

The GNM Python environment is required only for data generation and applying review
coordinates; the MCP server itself uses the standard MCP Python package and stdlib.
A reviewer opens the actual approved task's review-data.json, not a test fixture.

## Final 3D semantic review

Use the same review Editor MCP, with private cached 3D review data prepared by build_3d_review.py. The default view is a freely rotatable native gray model and all visible observations from the selected template on the original photos. Single-point focus, filtering and manual correction are advanced; template switching never runs GLR or GNM. The projection fingerprint ties every exported decision to the exact Blender candidate. The initial observation-only review remains supported.
Batch AI corrections: review_get_batch reads point groups across images; review_propose_batch atomically stages only unconfirmed proposals and can replace an earlier unconfirmed set. Confirmed human edits cannot be silently overwritten. Right-hand photos are previews; switch between original observations and AI proposals and confirm explicitly. Final review JSON is bound to the exact Blender projection artifact and includes each reviewed projection coordinate.
