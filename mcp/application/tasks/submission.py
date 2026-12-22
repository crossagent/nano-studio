"""Gather candidates once. Validate all contracts before the first snapshot."""

from domain.artifacts.validation import validate_measurement, validate_outputs
from infrastructure.validators.content import CONTENT_CHECKS
from application.assets import require_registered
from application.pipelines import type_registry
from domain.assets.sources import validate_source
from infrastructure.storage.files import safe
from infrastructure.storage import versions
from domain.acceptance import policy


def submit(p, d, node, task=None, *, recorded=None):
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

    from infrastructure.storage.members import members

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
    expected = {}
    for cid, result in (recorded or {}).items():
        validate_measurement(registry["artifactTypes"], cid, result)
        measured = result.get("measuredOutput")
        if measured:
            # Reuse Git's normal write result. Never reopen or decode a submitted file.
            if not measured.get("gitBlob"):
                raise ValueError(f"{cid} 为旧版检查记录，请重新检查")
            expected[cid] = (versions.task_path(d.name, measured), measured["gitBlob"])
    frozen = versions.snapshot(p, d.name, candidates, d.name + " submission", expected=expected)
    check_content(p, d.name, frozen, registry["artifactTypes"])
    return frozen


def check_content(p, task_id, files, contracts):
    """Check the exact frozen bytes on submission and again before publication."""
    for item in files:
        if not item["path"].startswith("Output/"):
            continue
        if item.get("kind") not in contracts:
            raise ValueError("交付类型已变化，请重新提交")
        key = contracts[item["kind"]].get("contentValidator")
        if key:
            with versions.materialize(p, task_id, item) as src:
                CONTENT_CHECKS[key](src, item["path"])


def inspect_candidate(p, task, submission, *, publish_node=None):
    policy.check_candidate(task, submission)
    verified = versions.inspect(p, task["id"], submission["files"])
    if publish_node is not None:
        check_content(p, task["id"], submission["files"], type_registry([publish_node])["artifactTypes"])
    return verified
