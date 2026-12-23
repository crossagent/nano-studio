"""Offline Task source upgrade. No writes to projects during the default preflight."""

import argparse
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path

from application.project_manifest import definition, save_manifest
from application.task_store import tasks
from domain.projects.manifest import validate_manifest
from domain.tasks.transitions import editable
from infrastructure.storage import source_versions, versions
from infrastructure.storage.files import contained_file
from infrastructure.storage.locks import mutation_lock
from infrastructure.storage.members import members
from infrastructure.storage.tracking import tracked


def plan(project, original):
    data = deepcopy(original)
    files = {f["fileId"]: f for f in data.get("assetFiles", [])}
    changes = {}
    for task in data["tasks"]:
        if not task.get("fileId") or "gitCommit" in task:
            continue
        tid = task["id"]
        entry = files.get(task["fileId"])
        records = task.pop("source_members", [])
        if (not entry or len(records) != 1 or records[0].get("path") != entry["path"]
                or entry["assetTypeId"] != task["assetTypeId"]):
            raise ValueError(f"{tid} 没有唯一匹配的登记源")
        path = entry["path"]
        members(project, records, pinned=True)
        if "workspace" in records[0]:
            native = records[0]["workspace"]
            if entry.setdefault("nativeProject", native) != native:
                raise ValueError(f"{tid} 的原生工程与同一资产的登记不一致")
        if editable(task):
            source = contained_file(project, path, "Source")
            if not tracked(project, path) or source.stat().st_nlink != 1:
                raise ValueError(f"{tid} 注册源未跟踪或存在硬链接")
            changes[tid] = (path, None)
        else:
            sources = [f for f in task["files"] if f["kind"] == "Source"]
            if len(sources) != 1 or sources[0]["path"] not in (path, "Source/" + Path(path).name):
                raise ValueError(f"{tid} 无法唯一还原已验收的原始文件")
            item, = sources
            _, oid = versions.inspect(project, tid, [item])[item["path"]]
            changes[tid] = (path, versions.Blob(oid.decode()))
    return data, changes


def prepare(project, data, changes):
    pinned = {}
    for task in data["tasks"]:
        if task["id"] not in changes:
            continue
        key = changes[task["id"]]
        path, frozen = key
        if key not in pinned:
            pinned[key] = source_versions.pin(project, path, frozen=frozen)
        task["gitCommit"] = pinned[key]
    validate_manifest(project.name, data)
    spec, nodes = definition(project, data)
    tasks(project, spec, nodes, data)
    return data


def main():
    parser = argparse.ArgumentParser(description="默认只预检。指定 --backup 后备份并升级任务的登记源。")
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    with ExitStack() as stack:
        plans = {}
        for project in args.projects:
            project = project.resolve(strict=True)
            if args.backup:
                if args.backup.resolve().is_relative_to(project):
                    raise ValueError("备份目录必须在工程之外")
                stack.enter_context(mutation_lock(project))
            original = (project / "project.json").read_bytes()
            data, changes = plan(project, json.loads(original.decode("utf-8-sig")))
            counts = Counter("current" if source is None else "validated" for _, source in changes.values())
            print(project.name, dict(counts))
            if changes:
                plans[project] = original, data, changes
        if not args.backup or not plans:
            return
        args.backup.mkdir(parents=True, exist_ok=False)
        for project, (original, data, changes) in plans.items():
            with (args.backup / (project.name + ".json")).open("xb") as backup:
                backup.write(original)
            prepare(project, data, changes)
        for project, (original, data, _) in plans.items():
            if (project / "project.json").read_bytes() != original:
                raise ValueError(f"{project.name} 清单已改变，停止写入")
            save_manifest(project, data)


if __name__ == "__main__":
    main()
