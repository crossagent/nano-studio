# Remote text staging

A remote producer can supply UTF-8 text directly to the same MCP tools as local file producers. Use exactly one of `content` or `source_path`. In content mode, `target_name` is required and must be a plain .md or .txt filename. Maximum 256 KiB in UTF-8. Content is stored exactly (no auto-appended newline, BOM, or Markdown transformation). Existing stage and file type contracts still apply.

- `studio_task_register_source(project, task_id, target_name, content)` writes an editable task source.
- `studio_task_stage_output(project, task_id, asset_kind, target_name, content)` writes a candidate of the declared artifact type. For a Video outline use `asset_kind="markdown_doc"`.
- `studio_task_attach_evidence(project, task_id, target_name, content)` records a real, separately authored text QA note. A file's presence does not imply approval.

A successful response returns the task-relative path, UTF-8 byte count and SHA-256. Repeating identical content is a no-op. To replace changed text in the same slot, pass the `expected_sha256` returned for the prior revision. A stale edit fails unless its exact desired content is already present. Only editable tasks accept writes. These tools do not submit, approve, publish, or bypass the operator's review policy.
