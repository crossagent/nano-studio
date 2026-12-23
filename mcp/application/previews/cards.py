"""Authorize project, task and artifact files before requesting a thumbnail."""

from itertools import islice
import os
from pathlib import Path
import subprocess
from threading import BoundedSemaphore

from infrastructure.renderers import thumbnails
from application import references
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.roots import root
from infrastructure.storage import versions
from application.task_store import find_task
from domain.tasks.transitions import PUBLISHED
from application.project_manifest import definition, manifest
from compat.legacy_assets import adopted, adopted_bytes

_slots = BoundedSemaphore(2)


def _from_frozen(p, task_id, files, label):
    # An image intentionally delivered in the same typed output group is authentic preview material.
    def order(item):
        suffix = Path(item["path"]).suffix.lower()
        return (0 if suffix in thumbnails.IMAGE else 1 if suffix == ".glb" else 2, item["path"])
    examined = 0
    selected = [f for f in islice(sorted(files, key=order), 12)
                if thumbnails.eligible(Path(f["path"]).suffix.lower())]
    sizes = versions.inspect(p, task_id, selected) if selected else {}
    for f in selected:
        suffix = Path(f["path"]).suffix.lower()
        limit = thumbnails.MAX_MODEL_BYTES if suffix == ".glb" else thumbnails.MAX_MEDIA_BYTES
        if not 0 < sizes[f["path"]][0] <= limit:
            continue
        examined += 1
        with versions.materialize(p,task_id,f) as file:
            out = thumbnails.result(file, suffix, label)
        if out or examined >= 2:
            return out
    return {}


def _from_task_directory(p, task):
    task_dir = safe(p / "Tasks" / task["id"])
    attempts = 0
    for sub, label in (("Output", "候选 · "), ("Evidence", "验收证据 · "), ("Source", "任务源 · ")):
        folder = safe(task_dir / sub)
        if not folder.is_dir():
            continue
        examined = 0
        for current, dirs, names in os.walk(folder, followlinks=False):
            for name in islice(sorted(names), 64):
                candidate = Path(current) / name
                suffix = candidate.suffix.lower()
                if thumbnails.eligible(suffix):
                    examined += 1
                    try:
                        path = safe(candidate)
                        if thumbnails.path_size(path, suffix):
                            attempts += 1
                            out = thumbnails.result(path, suffix, label)
                            if out or attempts >= 2:
                                return out
                    except (ValueError,OSError,subprocess.SubprocessError):
                        continue
                    if examined >= 3:
                        break
            # Output holds one layer of typed directories; do not crawl workspaces.
            if Path(current) != folder or sub == "Source":
                dirs.clear()
            else:
                dirs[:] = sorted(dirs)[:8]
            if examined >= 3:
                break
    return {}


def preview(project, category, identifier, artifact_kind=""):
    if not _slots.acquire(blocking=False):
        return {"busy": True}
    try:
        p = root(project)
        if category == "reference":
            item, = references.selected(p, [identifier])
            f = contained_file(p, item["path"], "References")
            return thumbnails.result(f, f.suffix.lower(), "参考 · ") if thumbnails.eligible(f.suffix.lower()) else {}
        if category == "artifact" and identifier.startswith("adopted-"):
            rows = adopted(p, manifest(p))
            record = next((r for r in rows if r["id"] == identifier and r["kind"] == artifact_kind), None)
            if not record or record["kind"] not in {"image","video"}:
                return {}
            # Use the signed/registered publication and revalidate its exact bytes as elsewhere.
            f = safe(p / record["path"])
            if not thumbnails.eligible(f.suffix.lower()) or not thumbnails.path_size(f, f.suffix.lower()):
                return {}
            adopted_bytes(p, record)
            return thumbnails.result(f, f.suffix.lower(), "已采用 · ")
        record = find_task(p, *definition(p), identifier)
        if not record:
            return {}
        if category == "task" and record["state"] != PUBLISHED:
            return _from_task_directory(p, record)
        if record["state"] != PUBLISHED or category not in {"task","artifact"}:
            return {}
        return _from_frozen(p, record["id"], [
            f for f in record["files"] if f["path"].startswith("Output/") and
            (category == "task" or f["kind"] == artifact_kind)
        ], "已发布 · ")
    except (OSError, ValueError, subprocess.SubprocessError):
        # Unavailable media should never block or poison the collection.
        return {}
    finally:
        _slots.release()
