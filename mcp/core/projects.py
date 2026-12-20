"""Project commands and query projections. No MCP or HTML dependencies."""

from collections import Counter
from datetime import datetime, timezone

from legacy_assets import adopted

from core import references
from core.editors.members import members
from core.contracts import type_registry
from core.files import safe
from core.project import ROOTS, create_folder, projects, root
from core.review import policy
from core.tasks.store import LOCK, tasks
from core.tasks.transitions import PUBLISHED, SUBMITTED, available_actions
from core.workflow import definition as workflow
from core.workflow.definition import definition, graph, manifest, options, specification
from core.workflow.dependencies import (
    inputs,
    latest,
    require_fresh_history,
    scoped_inputs,
)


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
            valid_nodes.extend(spec["checkpoints"])
        except (ValueError, KeyError, TypeError, OSError):
            errors[f.name] = "流程定义无效"
    discovered = list(projects())
    counts = Counter(key.casefold() for key, _, _ in discovered)
    for key, p, _ in discovered:
        if counts[key.casefold()] > 1:
            errors[key] = "两个根目录下有同名项目，请改名"
            continue
        try:
            data = manifest(p)
            definition(p)
            entries[key] = {k: data.get(k, "") for k in ("name", "description", "pipeline")}
        except (ValueError, KeyError, TypeError, OSError):
            errors[key] = "请检查 project.json 和对应的流程定义"
    return dict(
        projects=entries,
        errors=errors,
        pipelines=list(templates),
        options=templates,
        types=type_registry(valid_nodes),
        roots={key: dict(path=path.as_posix(), default=d) for key, (path, d) in ROOTS.items()},
    )


def create(name, template, root_key, enabled=(), description=""):
    with LOCK:
        graph(specification(template), enabled)
        return create_folder(
            name,
            root_key,
            dict(name=name, description=description, pipeline=template, enabled=list(enabled), services={}),
        )


def _record_mtime_utc(path):
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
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
            return time.astimezone(timezone.utc).isoformat(timespec="seconds") if time.tzinfo else None
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
    return None


def view(project):
    p = root(project)
    with LOCK:
        spec, nodes, deps = definition(p)
        registry = type_registry(nodes)
        name = spec["id"]
        rows = tasks(p, spec, nodes)
        info = manifest(p)
        sources = adopted(p, info)
        result = {
            "project": project,
            "name": info["name"],
            "description": info.get("description", ""),
            "services": info.get("services", {}),
            "pipeline": name,
            "checkpoints": nodes,
            "types": registry,
            "directory": p.as_posix(),
            "tasks": rows,
            "inputs": [
                inputs(rows, i + 1, deps) if not node.get("scope") else {str(n): None for n in deps[i]}
                for i, node in enumerate(nodes)
            ],
            "adoptedSources": sources,
            "references": [],
            "shotChoices": [
                {"id": t["id"], "scope": t["scope"], "version": t["version"]}
                for t in rows
                if nodes[t["step"] - 1].get("scope") == "shot"
                and t.get("scope")
                and t["state"] == PUBLISHED
                and latest(rows, t["step"], t["scope"]) == t["id"]
            ],
        }
        try:
            result["references"] = references.catalog(p)
            for reference in result["references"]:
                path = references.contained_file(p, reference["path"], "References", require=False)
                reference["file_modified_utc"] = _record_mtime_utc(path) if reference["available"] else None
        except (ValueError, OSError, TypeError) as exc:
            result["reference_error"] = str(exc)
        for t in rows:
            d = p / "Pipeline" / t["id"]
            t["source"] = [
                str(safe(f).relative_to(d)) for f in safe(d / "Source").rglob("*") if f.is_file()
            ]
            try:
                t["source"].extend(r["path"] for r, _ in members(p, t))
            except (ValueError, OSError) as exc:
                t["source_error"] = str(exc)
            if t["state"] != PUBLISHED:
                t["working_files"] = {
                    folder: [
                        safe(f).relative_to(d).as_posix() for f in sorted(safe(d / folder).rglob("*"))
                        if f.is_file()
                    ]
                    for folder in ("Output", "Evidence")
                }
            try:
                t["current_inputs"] = scoped_inputs(rows, t["step"], deps, nodes, t, sources)
                require_fresh_history(rows, t["current_inputs"], deps, nodes, sources)
            except ValueError as e:
                t["input_blocker"] = str(e)
                t["current_inputs"] = {}
            node = nodes[t["step"] - 1]
            t["availableActions"] = available_actions(t, node)
            if t["state"] == SUBMITTED:
                t["candidateValidation"] = policy.candidate(t, node)
            t["published"] = t["state"] == PUBLISHED
            t["record_updated_utc"] = _record_mtime_utc(safe(d / "task.json"))
            t["published_utc"] = _published_utc(t)
        if spec.get("library") or any(n.get("assets") for n in nodes):
            result["library"] = {}
            for directory in sorted(
                {n["assets"] for n in nodes if n.get("assets")} | set(spec.get("library", []))
            ):
                folder = safe(p / directory)
                if not folder.is_relative_to(p) or ".." in folder.parts:
                    raise ValueError("资源目录越界")
                if folder.is_dir():
                    from itertools import islice

                    result["library"][directory] = list(
                        islice(
                            (
                                f.relative_to(p).as_posix()
                                for f in folder.rglob("*")
                                if f.is_file() and f.resolve() == f.absolute()
                            ),
                            31,
                        )
                    )
        return result
