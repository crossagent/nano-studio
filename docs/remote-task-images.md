# Remote task images

Use the existing register_source, stage_output, and attach_evidence tools. Supply exactly one of source_path, content (Markdown or plain text), or content_base64 (images). Image uploads must include target_name, a plain basename ending in .png, .jpg, .jpeg or .webp. Send canonical Base64 only, without MIME prefixes or whitespace. The encoded payload is bounded to fit the MCP HTTP 4 MiB request cap: at most 2.75 MiB decoded and 16 megapixels per static image. File contents are validated and stored byte-for-byte. Checkpoint source and typed candidate output contracts still apply. Use the artifact kind requested by the checkpoint (for example turnaround_pair). No URL fetch, arbitrary filesystem path, video, or automatic submission/publishing.

Identical retry is safe. Replacing changed bytes needs expected_sha256 from the previous receipt and is allowed only while editable.
