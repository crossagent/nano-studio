"""Gather candidates once. Validate all contracts before the first snapshot."""

from core.artifacts.validation import validate_outputs
from core.artifacts.audio import validate_audio
from core.asset_files import require_registered
from core.contracts import type_registry
from core.editors.sources import validate_source
from core.files import safe
from core.resources import freeze, verify
from core.review import policy


def submit(p, d, node, task=None):
    registry = type_registry([node])
    candidates = []
    for folder in ("Source", "Output", "Evidence"):
        for f in sorted(safe(d / folder).rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(d)
            if folder == "Output" and len(rel.parts) < 3:
                raise ValueError("请按 Output/资产类型/文件 放置交付物")
            candidates.append(
                (
                    dict(
                        path=rel.as_posix(),
                        kind=rel.parts[1] if folder == "Output" else folder,
                    ),
                    f,
                )
            )

    from core.editors.members import members

    native = members(p, task or {})
    if task and task.get("fileId") and any(m["kind"] == "Source" for m, _ in candidates):
        raise ValueError("已绑定实例的任务不能另附第二个源文件")
    require_registered(p, node, [r["path"] for r, _ in native])
    for r, source in native:
        candidates.append(
            ({"path": r["path"], "kind": "Source", "project_member": True}, source)
        )

    files = [meta for meta, _ in candidates]
    for item in files:
        if item["kind"] == "Source":
            validate_source(node, registry, item["path"])
    if node["exports"] and not any(
        item["path"].startswith("Output/") for item in files
    ):
        raise ValueError("请放入交付文件和验收证据")
    validate_outputs(node, files, registry)
    policy.validate_evidence(files)
    frozen = [dict(meta, key=freeze(p, safe(f))) for meta, f in candidates]
    for item in frozen:
        if item["kind"] == "audio_track":
            validate_audio(verify(p, item["key"]), item["path"])
    return frozen
