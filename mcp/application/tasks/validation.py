"""Capture the revision being validated and register only verified artifacts."""

from domain.artifacts.validation import validate_measurement, validate_outputs
from infrastructure.validators.content import CONTENT_CHECKS
from application.editable_sources import require_registered
from application.pipelines import type_registry
from domain.editable_sources.sources import validate_source
from infrastructure.storage.files import safe
from application.task_store import task_members
from application.project_manifest import manifest
from infrastructure.storage import source_versions, versions
from domain.acceptance import policy
from application.previews.receipts import require_previews


def collect(p, d, node, task):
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

    entries = manifest(p)["sourceFiles"] if task.get("fileId") else []
    native = task_members(p, task, entries)
    if task.get("fileId") and any(m["kind"] == "Source" for m, _ in candidates):
        raise ValueError("已绑定登记源的任务不能另附第二个源文件")
    require_registered(p, node, [r["path"] for r, _ in native])
    for r, source in native:
        if task.get("fileId"):
            source = source_versions.resolve(p, task, r["path"]).blob
        candidates.append(
            ({"path": r["path"], "kind": "Source", "project_member": True}, source)
        )

    return candidates


def capture(p, d, node, task, recorded, *, passing):
    registry = type_registry([node])
    candidates = collect(p, d, node, task)
    files = [meta for meta, _ in candidates]
    for item in files:
        if item["kind"] == "Source":
            validate_source(node, registry, item["path"])
    # A media check must inspect the actual candidate. Other exports may follow validation.
    if passing and any(item["path"].startswith("Output/") for item in files):
        validate_outputs(node, files, registry)
    expected = {}
    for cid, result in recorded.items():
        if passing:
            validate_measurement(registry["artifactTypes"], cid, result)
        measured = result.get("measuredOutput")
        if measured:
            # Reuse Git's normal write result. Never reopen or decode a measured file.
            if not measured.get("gitBlob"):
                raise ValueError(f"{cid} 为旧版检查记录，请重新检查")
            expected[cid] = (versions.task_path(d.name, measured), measured["gitBlob"])
    if expected and not candidates:
        raise ValueError("交付文件已变化，请重新检查")
    frozen = versions.snapshot(p, d.name, candidates, d.name + " validation", expected=expected)
    if passing:
        check_content(p, d.name, frozen, registry["artifactTypes"])
    return frozen


def check_content(p, task_id, files, contracts):
    """Check the exact frozen bytes on validation and again before publication."""
    for item in files:
        if not item["path"].startswith("Output/"):
            continue
        if item.get("kind") not in contracts:
            raise ValueError("交付类型已变化，请重新验收")
        key = contracts[item["kind"]].get("contentValidator")
        if key:
            with versions.materialize(p, task_id, item) as src:
                CONTENT_CHECKS[key](src, item["path"])


def register_artifact(p, d, node, task, validation):
    policy.check_candidate(task, validation)
    registry = type_registry([node])
    files = task["files"]
    if not any(f["path"].startswith("Output/") for f in files):
        # Exported after validation. Bind the export to the validated source, including
        # native project members. A changed or missing source requires revalidation.
        candidates = collect(p, d, node, task)
        sources = [f for f in files if f["kind"] == "Source"]
        expected = versions.inspect(p, task["id"], sources) if sources else {}
        current = {
            f["path"]: src.oid.encode() if isinstance(src, versions.Blob) else
                       versions.git(p, "hash-object", "--no-filters", "--", str(src)).strip()
            for f, src in candidates if f["kind"] == "Source"
        }
        if current != {path: oid for path, (_, oid) in expected.items()}:
            raise ValueError("源文件已变化，请退回复验后重新导出")
        outputs = [(item, path) for item, path in candidates if item["path"].startswith("Output/")]
        validate_outputs(node, [item for item, _ in outputs], registry)
        files = [*files, *versions.snapshot(p, task["id"], outputs, task["id"] + " artifact")]
    verified = verify_files(p, task["id"], node, files, registry)
    if "requiredOutputBlobs" in validation:
        outputs = [verified[f["path"]][1].decode() for f in files if f["path"].startswith("Output/")]
        for blob in validation["requiredOutputBlobs"]:
            if outputs != [blob]:
                raise ValueError("Artifact differs from the validated sheet")
    else:
        require_previews(d, validation.get("viewSnapshot", {}).get("checkpoints", []), files, verified, frozen_only=True)
    task["files"] = files


def verify_files(p, task_id, node, files, registry):
    validate_outputs(node, files, registry)
    verified = versions.inspect(p, task_id, files)
    for item in files:
        if item["path"].startswith("Output/") and not verified[item["path"]][0]:
            raise ValueError(f"产物文件为空: {item['path']}")
    check_content(p, task_id, files, registry["artifactTypes"])
    return verified
