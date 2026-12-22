# Remote task images

Use `studio_task_register_source`, `studio_task_stage_output`, or `studio_task_attach_evidence` with `target_name` and `content_base64`. For an existing registered source, use `studio_task_read_source` and `studio_task_update_source` with the bound file ID and the prior SHA-256. See the [shared upload and revision protocol](pipeline.md#远程文件上传和修订).

For static PNG, JPEG or WebP images use a plain filename with a matching extension. The image limit is 16 megapixels. Send canonical Base64 without a MIME prefix or whitespace. The 2.75 MiB decoded limit applies per request. Send larger files in independently encoded blocks with `upload_chunk`. Only a completed upload returns a path. Contents are checked and stored byte-for-byte.

Use the artifact kind requested by the deliverable, such as `turnaround_sheet` for one full-look PNG containing the front, side and back views. Identical retries are safe. Changing bytes requires the previous `expected_sha256` and a writable slot. After validation only an export without a previously validated candidate may be staged. Uploading a file never validates, approves or publishes it.
