"""Project commands and query projections. No MCP or HTML dependencies."""

from collections import Counter
from datetime import datetime, timezone

from legacy_assets import adopted

from core import references
from core.contracts import type_registry
from core.editors.assets import inventory, stale_checks
from core.editors.members import members
from core.files import safe
from core.project import ROOTS, create_folder, projects, root
from core.review import policy
from core.tasks.store import LOCK, tasks
from core.tasks.checks import current
from core.tasks.transitions import PUBLISHED, SUBMITTED, available_actions
from core.workflow import definition as workflow
from core.editors.preview import body_candidates
from core.workflow.definition import (
    definition,
    manifest,
    options,
    specification,
    task_target,
)
from core.workflow.dependencies import resolve_inputs


def catalog(project=""):
    if project:
        return view(project)
    templates, errors, entries = {}, {}, {}
    valid_nodes = []
    for f in sorted(workflow.DEFINITIONS.glob("*.json")):
        if f.name == "types.json":
            continue
        try:
            spec = specification(f.stem)
            templates[f.stem] = options(spec)
            valid_nodes.extend(spec["targets"])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            errors[f.name] = f"流程定义无效: {exc}"
    discovered = list(projects())
    counts = Counter(key.casefold() for key, _, _ in discovered)
    for key, p, _ in discovered:
        if counts[key.casefold()] > 1:
            errors[key] = "两个根目录下有同名项目，请改名"
            continue
        try:
            data = manifest(p)
            definition(p, data)
            entries[key] = {
                k: data.get(k, "") for k in ("name", "description")
            }
            entries[key]["pipeline"] = data["pipeline"]["pipelineId"]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            errors[key] = f"请检查 project.json: {exc}"
    return dict(
        projects=entries,
        errors=errors,
        pipelines=list(templates),
        options=templates,
        types=type_registry(valid_nodes),
        roots={
            key: dict(path=path.as_posix(), default=d)
            for key, (path, d) in ROOTS.items()
        },
    )


def create(name, template, root_key, enabled=(), description=""):
    with LOCK:
        return create_folder(
            name,
            root_key,
            dict(
                name=name,
                description=description,
                pipeline=template,
                enabled=list(enabled),
                services={},
            ),
        )


def _record_mtime_utc(path):
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(
            timespec="seconds"
        )
    except (OSError, OverflowError, ValueError):
        return None


def _published_utc(task):
    if task.get("state") != PUBLISHED:
        return None
    reviews = task.get("reviews")
    if not isinstance(reviews, list):
        return None
    for event in reversed(reviews):
        if not isinstance(event, dict) or event.get("action") != "publish":
            continue
        try:
            time = datetime.fromisoformat(event["utc"])
            return time.astimezone(timezone.utc).isoformat() if time.tzinfo else None
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
    return None


def view(project):
    p = root(project)
    with LOCK:
        info = manifest(p)
        spec, nodes = definition(p, info)
        registry = type_registry(nodes)
        name = spec["pipelineId"]
        rows = tasks(p, spec, nodes, info)
        sources = adopted(p, info)
        existing = []
        for entry in info.get("assetFiles", []):
            try:
                references.contained_file(p, entry["path"], "Source")
            except (ValueError, OSError):
                continue
            existing.append(entry["path"])
        result = {
            "existingAssetPaths": existing,
            "project": project,
            "name": info["name"],
            "description": info.get("description", ""),
            "services": info.get("services", {}),
            "pipeline": name,
            "pipelineVersion": spec["version"],
            "targets": nodes,
            "assetFiles": info.get("assetFiles", []),
            "deliverables": [
                d
                for d in spec["deliverables"]
                if d["deliverableId"] in {n["deliverableId"] for n in nodes}
            ],
            "types": registry,
            "directory": p.as_posix(),
            "tasks": rows,
            "adoptedSources": sources,
            "references": [],
        }
        try:
            result["references"] = references.catalog(p, info)
            for reference in result["references"]:
                path = references.contained_file(
                    p, reference["path"], "References", require=False
                )
                reference["file_modified_utc"] = (
                    _record_mtime_utc(path) if reference["available"] else None
                )
        except (ValueError, OSError, TypeError) as exc:
            result["reference_error"] = str(exc)
        result["invalidations"] = info["invalidations"]
        for t in rows:
            d = p / "Tasks" / t["id"]
            try:
                t["editableCandidates"]=list(body_candidates(p,t))
            except (ValueError,OSError) as exc:
                t["candidateError"]=str(exc)
            t["source"] = [
                safe(f).relative_to(d).as_posix()
                for f in safe(d / "Source").rglob("*")
                if f.is_file()
            ]
            try:
                t["source"].extend(r["path"] for r, _ in members(p, t))
            except (ValueError, OSError) as exc:
                t["source_error"] = str(exc)
            if t["state"] != PUBLISHED:
                t["working_files"] = {
                    folder: [
                        safe(f).relative_to(d).as_posix()
                        for f in sorted(safe(d / folder).rglob("*"))
                        if f.is_file()
                    ]
                    for folder in ("Output", "Evidence")
                }
            try:
                t["current_inputs"] = resolve_inputs(rows, t)
            except ValueError as e:
                t["input_blocker"] = str(e)
                t["current_inputs"] = {}
            node = task_target(spec, nodes, t)
            t["checks"] = node["checks"]
            if any(c.get("mode") for c in node["checks"]):
                t["checkResults"] = current(t, node)
            t["checkpoints"] = node["checkpoints"]
            t["availableActions"] = available_actions(t, node)
            if t.get("submission"):
                candidate = t["submission"]
                stale = stale_checks(
                    result["invalidations"], t["assetId"], candidate["capturedAt"]
                )
                t["staleCheckIds"] = [
                    c["id"] for c in candidate["criteria"] if c["id"] in stale
                ]
                if t["staleCheckIds"]:
                    for action in t["availableActions"]:
                        if action["id"] in ("validate_pass", "approve", "publish"):
                            action["disabled"] = True
            if t["state"] == SUBMITTED:
                t["candidateValidation"] = policy.candidate(t, node)
            t["published"] = t["state"] == PUBLISHED
            t.setdefault("record_updated_utc", None)
            t["published_utc"] = _published_utc(t)
        result["assets"] = inventory(spec, rows, result["invalidations"], result["assetFiles"])
        return result
