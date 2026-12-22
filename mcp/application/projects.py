"""Project commands and query projections. No MCP or HTML dependencies."""

from collections import Counter
from datetime import datetime, timezone

from compat.legacy_assets import adopted

from infrastructure.storage import catalog as pipeline_catalog
from application import references
from application.pipelines import type_registry
from domain.assets.inventory import inventory
from domain.checkpoints.status import stale_checks
from infrastructure.storage.members import members
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.roots import ROOTS, new_folder, projects, root
from domain.acceptance import policy
from domain.previews.selection import projected
from infrastructure.storage.locks import CREATE_LOCK, project_lock
from application.task_store import tasks
from domain.tasks.check_results import current
from domain.tasks.transitions import PUBLISHED, SUBMITTED, available_actions, editable
from application.previews.candidates import candidates
from application.workspace import definition, manifest, save_manifest
from application.pipelines import compile_definition, specification, template_source
from domain.pipelines.definition import graph, options
from domain.pipelines.targets import task_target
from domain.tasks.dependencies import resolve_inputs


def reference_preview(project, reference_id):
    return references.preview(root(project), reference_id)


def catalog(project=""):
    if project:
        return view(project)
    templates, errors, entries = {}, {}, {}
    for path in sorted(pipeline_catalog.ROOT.glob("*/pipeline.json")):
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


def create_folder(name, root_key, config):
    with new_folder(name, root_key) as folder:
        template = config["pipeline"]
        source = template_source(template)
        graph(compile_definition(template, source), config.get("enabled", []))
        document = dict(config, pipeline=source, tasks=[], invalidations=[], references=[])
        save_manifest(folder, document)
    return {"project": name}


def create(name, template, root_key, enabled=(), description=""):
    with CREATE_LOCK:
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
            contained_file(p, entry["path"], "Source")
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


def _add_task_files(p, task, node, types):
    directory = p / "Tasks" / task["id"]
    try:
        task.update(candidates(p, task, node, types))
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
    submission = None if editable(t) else t.get("submission")
    t["checkpoints"] = projected(node, submission)
    if submission:
        t["viewSubmissionId"] = submission["id"]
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
    with project_lock(p):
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
            node = task_target(spec, nodes, t)
            _add_task_files(p, t, node, registry["editableTypes"])
            _add_task_status(t, node, rows, info["invalidations"])
        result["assets"] = inventory(spec, rows, result["invalidations"], result["assetFiles"])
        return result
