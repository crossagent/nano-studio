# Remote text staging

A remote producer can supply UTF-8 text directly to the same MCP tools as local file producers. Send `content` with a plain text filename such as `outline.md` in `target_name`. The limit is 256 KiB in UTF-8. For larger files use `content_base64` with `upload_chunk`. For a registered source use `studio_task_read_source` and `studio_task_update_source` with the bound file ID. See [shared upload and revision protocol](pipeline.md#远程文件上传和修订). Content is stored exactly (no auto-appended newline, BOM, or Markdown transformation). Existing stage and file type contracts still apply.

- `studio_task_register_source(project, task_id, target_name, content)` writes an editable task source.
- `studio_task_stage_output(project, task_id, asset_kind, target_name, content)` writes a candidate of the declared artifact type. For a Video outline use `asset_kind="markdown_doc"`.
- `studio_task_attach_evidence(project, task_id, target_name, content)` records a real, separately authored text QA note. A file's presence does not imply approval.

A successful response returns the task-relative path, UTF-8 byte count and SHA-256. Repeating identical content is a no-op. To replace changed text in the same slot, pass the `expected_sha256` returned for the prior revision. A stale edit fails unless its exact desired content is already present. Sources and evidence require an editable task. A delivery awaiting final review accepts outputs if validation did not already capture a candidate. These tools do not validate, approve, publish, or bypass the operator's review policy.
