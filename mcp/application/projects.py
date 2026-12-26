"""Project commands and query projections. No MCP or HTML dependencies."""

from collections import Counter
from datetime import datetime, timezone
import re


from compat.legacy_assets import adopted

from infrastructure.storage import catalog as pipeline_catalog
from application import references
from application.pipelines import type_registry
from domain.checkpoints.progress import progress
from domain.checkpoints.status import stale_checks
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.roots import ROOTS, new_folder, projects, root
from domain.previews.selection import projected
from infrastructure.storage.locks import CREATE_LOCK, project_lock, mutation_lock
from application.task_store import candidates, tasks, editable_data
from domain.tasks.check_results import current, human_handoff
from domain.tasks.transitions import (APPROVED, PUBLISHED, COMPLETED, REVIEW, RETURNED,
                                      available_actions, editable, bound_review)
from application.project_manifest import (definition, manifest, save_manifest, plan_payload,
                                          read_plan, pin_plan, matching_plan_commit)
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
            entries[key]["planRevision"] = data.get("planRevision", 1)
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
        source = template_source(template) if isinstance(template, str) else template
        graph(compile_definition(source["pipelineId"], source), config.get("enabled", []))
        document = dict(config, pipeline=source, tasks=[], invalidations=[], references=[])
        pin_plan(folder, document)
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
                planRevision=1,
                enabled=list(enabled),
                services={},
            ),
        )


def plan(project, plan_commit=None):
    p = root(project)
    with project_lock(p):
        if plan_commit is not None:
            return dict(project=project, planCommit=plan_commit, **read_plan(p, plan_commit))
        data = manifest(p)
        definition(p, data)
        return dict(project=project, planCommit=matching_plan_commit(p, data), **plan_payload(data))


def revise_plan(project, expected_revision, instance, enabled):
    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        revision = data.get("planRevision", 1)
        if expected_revision != revision:
            raise ValueError("Plan revision changed; reload before editing")
        old_spec, old_nodes = definition(p, data)
        if instance["pipelineId"] != old_spec["pipelineId"]:
            raise ValueError("Plan cannot change the resource namespace")
        new_spec = compile_definition(instance["pipelineId"], instance)
        new_nodes = graph(new_spec, enabled)
        # Preserve references and historical tasks; no validation or publication
        # data is rewritten by a Plan change.
        tasks(p, old_spec, old_nodes, data)
        tasks(p, new_spec, new_nodes, data)
        # Archive the previous actual definition if this is an old or manually
        # edited manifest; no backdated Task association is fabricated.
        pin_plan(p, data)
        data.update(pipeline=instance, enabled=enabled, planRevision=revision+1)
        pin_plan(p, data)
        save_manifest(p, data)
    return plan(project)


def extract_pipeline(project, expected_revision):
    """Return a validated reusable definition, never overwrite a template."""
    current = plan(project)
    if current["revision"] != expected_revision:
        raise ValueError("Plan revision changed; reload before extraction")
    try:
        seed = template_source(current["definition"]["pipelineId"])
    except (ValueError, OSError):
        seed = {}
    def reference_roles(value):
        if isinstance(value, dict):
            return ({value["referenceFileId"]} if value.get("referenceFileId") else set()).union(
                *(reference_roles(v) for v in value.values()))
        if isinstance(value, list):
            return set().union(*(reference_roles(v) for v in value))
        return set()
    reusable_roles = reference_roles(seed)
    def reusable(value):
        if isinstance(value, dict):
            if value.get("referenceFileId") and value["referenceFileId"] not in reusable_roles:
                raise ValueError("Remove project-specific referenceFileId before extracting Pipeline")
            for nested in value.values():
                reusable(nested)
        elif isinstance(value, list):
            for nested in value:
                reusable(nested)
        elif isinstance(value, str) and re.search(
            r"(?:[A-Za-z]:/|(?<!:)//[^/]+/|/(?:Users|home|mnt|tmp)/|T-[a-fA-F0-9]{16}|Tasks/)",
            value.replace(chr(92), "/")
        ):
            raise ValueError("Remove private path or Task ID before extracting Pipeline")
    reusable(current["definition"])
    return dict(pipeline=current["definition"], enabled=current["enabled"],
                sourcePlanRevision=expected_revision, saved=False)


def review_queue():
    """Light cross-project projection. Never inspect media, sources or candidate files."""
    entries, errors = [], {}
    discovered = list(projects())
    counts = Counter(key.casefold() for key, _, _ in discovered)
    for project, p, _ in discovered:
        if counts[project.casefold()] != 1:
            errors[project] = "Duplicate project identity"
            continue
        try:
            with project_lock(p):
                info = manifest(p)
                spec, nodes = definition(p, info)
                rows = tasks(p, spec, nodes, info)
                for task in rows:
                    if task["state"] in (PUBLISHED, COMPLETED):
                        continue
                    node = task_target(spec, nodes, task)
                    _add_task_status(task, node, rows, info["invalidations"])
                    result = task.get("checkResults", {})
                    handoff = human_handoff(project, task, node, result)
                    actions = task["availableActions"]
                    action_by_id = {a["id"]: a for a in actions}
                    categories = []
                    if handoff:
                        categories.append("human_check")
                    if task["state"] == REVIEW and action_by_id.get("approve", {}).get("localOnly") and not action_by_id["approve"]["disabled"]:
                        categories.append("human_review")
                    if task["state"] == RETURNED or (task.get("planOrphaned") and not bound_review(task)) or task.get("input_blocker") or task.get("staleCheckIds") or task.get("planChangedSinceValidation") or any(
                        r["status"] in ("failed", "error", "stale")
                        and r["criterion"].get("severity") != "warning" for r in result.values()
                    ):
                        categories.append("blocked")
                    if any(not action_by_id[key]["disabled"] for key in ("validate_pass", "approve") if
                           key in action_by_id and not action_by_id[key].get("localOnly")) and not handoff and "blocked" not in categories:
                        categories.append("agent_validation")
                    if task["state"] == APPROVED and "publish" in action_by_id and not action_by_id["publish"]["disabled"]:
                        categories.append("ready_publish")
                    if not categories:
                        continue
                    entries.append(dict(project=project, id=task["id"], issue=task["issue"],
                                        state=task["state"], target=node["title"], categories=categories,
                                        humanHandoff=handoff, availableActions=actions,
                                        staleCheckIds=task.get("staleCheckIds", []),
                                        inputBlocker=task.get("input_blocker"),
                                        planChanged=task.get("planChangedSinceValidation", False),
                                        planOrphaned=bool(task.get("planOrphaned")),
                                        boundPlanReview=bound_review(task),
                                        validationId=(task.get("validation") or {}).get("id"),
                                        updated=task.get("record_updated_utc")))
        except FileNotFoundError:
            errors[project] = "工程数据文件缺失，请检查 project.json。"
        except (ValueError, KeyError, TypeError, OSError) as exc:
            errors[project] = str(exc)
    return dict(tasks=entries, errors=errors)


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


def _existing_sources(p, files):
    paths = []
    for entry in files:
        try:
            contained_file(p, entry["path"], "Source")
        except (ValueError, OSError):
            continue
        paths.append(entry["path"])
    return paths


def _task_files(directory, folder):
    # Match the historical Windows display order on Linux without touching any file.
    paths = sorted(safe(directory / folder).rglob("*"), key=lambda p: (p.as_posix().casefold(), p.as_posix()))
    return [
        safe(f).relative_to(directory).as_posix()
        for f in paths
        if f.is_file()
    ]


def _add_task_files(p, spec, task, node, types, source_files):
    # A frozen task is projected from the submitted version, not from the
    # editor, Source or Work. Optional post-validation exports stay drafts
    # until approved under the existing review protocol.
    if not editable(task) and task.get("validation"):
        task.update(source=[], editableSources=[], editableResources=[], editable=False,
                    outputTypes=node["exports"], candidatesByType={}, editableCandidates=[])
        if task["state"] == REVIEW and not any(f["path"].startswith("Output/") for f in task["files"]):
            task["working_files"] = {"Output": _task_files(p / "Tasks" / task["id"], "Output"), "Evidence": []}
        return
    directory = p / "Tasks" / task["id"]
    try:
        task.update(candidates(p, task, node, types))
    except (ValueError, OSError) as exc:
        task["candidateError"] = str(exc)
    task.update(editable_data(p, spec, task, node, types, task.get("candidatesByType", {}), source_files))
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
    validation = None if editable(t) else t.get("validation")
    t["checkpoints"] = projected(node, validation)
    t["checkpointGuidance"] = {} if validation else node.get("checkpointGuidance", {})
    if validation:
        t["viewValidationId"] = validation["id"]
    t["availableActions"] = available_actions(t, node)
    if validation:
        stale = stale_checks(
            invalidations, t, validation["capturedAt"]
        )
        t["staleCheckIds"] = [
            c["id"] for c in validation["criteria"] if c["id"] in stale
        ]
        t["planChangedSinceValidation"] = (validation["criteria"] != node["checks"] or
                                            validation["exports"] != node["exports"])
        if t["staleCheckIds"] or t["planChangedSinceValidation"]:
            for action in t["availableActions"]:
                if action["id"] in ("approve", "publish"):
                    action["disabled"] = True
    t["published"] = t["state"] == PUBLISHED
    t.setdefault("record_updated_utc", None)
    t["published_utc"] = _published_utc(t)


def view(project):
    p = root(project)
    with project_lock(p):
        info = manifest(p)
        spec, nodes = definition(p, info)
        name = spec["pipelineId"]
        rows = tasks(p, spec, nodes, info)
        # Historical published exports remain visible without reintroducing
        # retired deliveries into the executable Plan target list.
        registry = type_registry([*nodes, *(task_target(spec, nodes, t) for t in rows
                                            if t["state"] in (PUBLISHED, COMPLETED) or t.get("planOrphaned") or bound_review(t))])
        sources = adopted(p, info)
        deliverable_ids = {node["deliverableId"] for node in nodes}
        result = {
            "existingSourcePaths": _existing_sources(p, info.get("sourceFiles", [])),
            "project": project,
            "name": info["name"],
            "description": info.get("description", ""),
            "services": info.get("services", {}),
            "pipeline": name,
            "pipelineVersion": spec["version"],
            "planRevision": info.get("planRevision", 1),
            "targets": nodes,
            "sourceFiles": info.get("sourceFiles", []),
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
            if node.get("archivedTarget") or bound_review(t):
                t["taskTarget"] = node
            _add_task_files(p, spec, t, node, registry["editableTypes"], info.get("sourceFiles", []))
            _add_task_status(t, node, rows, info["invalidations"])
        result["assetTypes"] = [{**item, "title": item["contract"]["title"]} for item in spec["assetTypes"]]
        result["progress"] = progress(spec["assetTypes"], rows, result["invalidations"], result["sourceFiles"])
        return result
