"""Explicit V7 -> V8 current Plan migration. Historical Task/Validation records are unchanged."""
import argparse
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path

from application.project_manifest import definition, pin_plan, read_plan, save_manifest
from application.task_store import tasks
from compat.checkpoint_upgrade import legacy_catalog, upgrade_pipeline
from domain.projects.manifest import validate_manifest
from infrastructure.storage import versions, catalog as type_catalog
from infrastructure.storage.files import safe
from infrastructure.storage.locks import mutation_lock, project_lock


def upgrade_definition(data, catalog=None):
    if catalog is None:
        name = data["pipeline"]["pipelineId"]
        catalog = {name: {asset["assetTypeId"]: [
            item.adapterId for item in type_catalog.load(name, "asset-types", asset["assetTypeId"]).nativeResources
        ] for asset in data["pipeline"]["assetTypes"]}}
    data["pipeline"] = upgrade_pipeline(data["pipeline"], catalog)
    data["planRevision"] = data.get("planRevision", 1) + 1
    # This is intentionally not a usable new commit before the explicit apply.
    data.pop("planCommit", None)


def plan(project, original, catalog=None):
    data = deepcopy(original)
    version = data["pipeline"]["version"]
    if version == 8:
        validate_manifest(project.name, data)
        definition(project, data)
        return data
    upgrade_definition(data, catalog)
    validate_manifest(project.name, data)
    spec, nodes = definition(project, data)
    tasks(project, spec, nodes, data)
    return data


def apply(project, original, converted):
    """Caller has mutation lock and exact backup; only extend Git Plan history."""
    if original == converted:
        return original
    prior = versions.git(project, "for-each-ref", "--format=%(objectname)", versions.REF).decode().strip()
    old_plan = dict(revision=original.get("planRevision", 1), definition=original["pipeline"],
                    enabled=original.get("enabled", []))
    previous = original.get("planCommit")
    try:
        # If the V7 manifest was manually edited or never pinned, archive
        # its actual old definition without changing any historical Task link.
        if not previous or read_plan(project, previous) != old_plan:
            payload = json.dumps(old_plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf8")
            oid = versions.git(project, "hash-object", "-w", "--no-filters", "--stdin", data=payload).decode().strip()
            versions.store(project, {"Plan.json": versions.Blob(oid)}, "Archive pre-migration V7 Plan")
        pin_plan(project, converted)
        save_manifest(project, converted)
    except Exception:
        now = versions.git(project, "for-each-ref", "--format=%(objectname)", versions.REF).decode().strip()
        if now != prior:
            if prior:
                versions.git(project, "update-ref", versions.REF, prior, now)
            else:
                versions.git(project, "update-ref", "-d", versions.REF, now)
        raise
    return converted


def main():
    parser = argparse.ArgumentParser(description="Checkpoint V7 -> V8; default dry run, --backup enables migration")
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--catalog", type=Path, help="Explicit old capability declarations (for customized catalogs)")
    args = parser.parse_args()
    catalog = legacy_catalog(args.catalog) if args.catalog else None
    pending = []
    for project in args.projects:
        project = safe(project.resolve(strict=True))
        raw = (project / "project.json").read_bytes()
        original = json.loads(raw.decode("utf-8-sig"))
        converted = plan(project, original, catalog)
        print(project.name, original["pipeline"]["version"], "->", converted["pipeline"]["version"],
              "tasks preserved:", len(original["tasks"]), "changed:", original != converted)
        if original != converted:
            pending.append((project, raw, original, converted))
    if not args.backup or not pending:
        return
    backup = args.backup.resolve()
    if any(backup.is_relative_to(p) for p, *_ in pending):
        raise ValueError("Backup must be outside all migrated projects")
    names = [p.name.casefold() for p, *_ in pending]
    if len(set(names)) != len(names):
        raise ValueError("Backup project names must be distinct")
    # Back up ALL preflighted source manifests before the first per-project Git transaction.
    with ExitStack() as locks:
        for project, *_ in sorted(pending, key=lambda row: str(row[0]).casefold()):
            locks.enter_context(project_lock(project))
            locks.enter_context(mutation_lock(project))
        for project, raw, *_ in pending:
            if (project / "project.json").read_bytes() != raw:
                raise ValueError("Project changed since dry run")
        backup.mkdir(parents=True, exist_ok=False)
        for project, raw, *_ in pending:
            with (backup / (project.name + ".json")).open("xb") as dst:
                dst.write(raw)
        for project, _, original, converted in pending:
            apply(project, original, converted)


if __name__ == "__main__":
    main()
