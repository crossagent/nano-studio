"""Project commands and query projections. No MCP or HTML dependencies."""

from collections import Counter
from datetime import datetime, timezone

from legacy_assets import adopted

from core import contracts
from core.projects import references
from core.contracts import type_registry
from core.assets.inventory import inventory
from core.checkpoints.status import stale_checks
from core.editors.members import members
from core.storage.files import safe
from core.projects.roots import ROOTS, create_folder, projects, root
from core.acceptance import policy
from core.tasks.store import LOCK, tasks
from core.tasks.checks import current
from core.tasks.transitions import PUBLISHED, SUBMITTED, available_actions
from core.editors.preview import body_candidates
from core.projects.manifest import definition, manifest
from core.pipelines.definition import options, specification
from core.pipelines.targets import task_target
from core.tasks.dependencies import resolve_inputs


def catalog(project=""):
    if project:
        return view(project)
    templates, errors, entries = {}, {}, {}
    for path in sorted(contracts.ROOT.glob("*/pipeline.json")):
        name = path.parent.name
        if name == "shared":
            continue
        try:
            templates[name] = options(specification(name))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            errors[f"{name}/pipeline.json"] = f"流程定义无效: {exc}"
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


def _existing_assets(p, files):
    paths = []
    for entry in files:
        try:
            references.contained_file(p, entry["path"], "Source")
        except (ValueError, OSError):
            continue
        paths.append(entry["path"])
    return paths


def _task_files(directory, folder):
    paths = safe(directory / folder).rglob("*")
    if folder != "Source":
        paths = sorted(paths)
    return [
        safe(f).relative_to(directory).as_posix()
        for f in paths
        if f.is_file()
    ]


def _add_task_files(p, task):
    directory = p / "Tasks" / task["id"]
    try:
        task["editableCandidates"] = list(body_candidates(p, task))
    except (ValueError, OSError) as exc:
        task["candidateError"] = str(exc)
    task["source"] = _task_files(directory, "Source")
    try:
        task["source"].extend(r["path"] for r, _ in members(p, task))
    except (ValueError, OSError) as exc:
        task["source_error"] = str(exc)
    if task["state"] != PUBLISHED:
        task["working_files"] = {
            folder: _task_files(directory, folder)
            for folder in ("Output", "Evidence")
        }


def _add_task_status(t, node, rows, invalidations):
    try:
        t["current_inputs"] = resolve_inputs(rows, t)
    except ValueError as e:
        t["input_blocker"] = str(e)
        t["current_inputs"] = {}
    t["checks"] = node["checks"]
    if any(c.get("mode") for c in node["checks"]):
        t["checkResults"] = current(t, node)
    t["checkpoints"] = node["checkpoints"]
    t["availableActions"] = available_actions(t, node)
    if t.get("submission"):
        candidate = t["submission"]
        stale = stale_checks(
            invalidations, t["assetId"], candidate["capturedAt"]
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


def view(project):
    p = root(project)
    with LOCK:
        info = manifest(p)
        spec, nodes = definition(p, info)
        registry = type_registry(nodes)
        name = spec["pipelineId"]
        rows = tasks(p, spec, nodes, info)
        sources = adopted(p, info)
        deliverable_ids = {node["deliverableId"] for node in nodes}
        result = {
            "existingAssetPaths": _existing_assets(p, info.get("assetFiles", [])),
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
                if d["deliverableId"] in deliverable_ids
            ],
            "types": registry,
            "directory": p.as_posix(),
            "tasks": rows,
            "adoptedSources": sources,
            "references": [],
        }
        try:
            result["references"] = references.catalog(p, info, include_mtime=True)
        except (ValueError, OSError, TypeError) as exc:
            result["reference_error"] = str(exc)
        result["invalidations"] = info["invalidations"]
        for t in rows:
            _add_task_files(p, t)
            _add_task_status(t, task_target(spec, nodes, t), rows, info["invalidations"])
        result["assets"] = inventory(spec, rows, result["invalidations"], result["assetFiles"])
        return result
