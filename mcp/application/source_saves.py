"""Persist native Save bytes independently of editor workspace lifetime."""
from copy import deepcopy
import json
import re
from pathlib import Path
from uuid import uuid4

from application.pipelines import type_registry
from application.project_manifest import definition, manifest, save_manifest
from application.task_store import candidate_index, find_task, put_task, utc_now
from domain.editable_sources.bindings import records as source_records
from domain.pipelines.targets import task_target
from domain.tasks.operations import slot_types
from domain.tasks.transitions import editable
from infrastructure.storage import source_versions, versions
from infrastructure.storage.files import contained_file, jwrite, safe
from infrastructure.storage.locks import project_lock, mutation_lock
from infrastructure.storage.resources import copy_atomic


def save_candidate(p, tid, identity, binding, key, contract, name, source, expected_source_version):
    """Freeze candidate bytes and, for registered sources, a selectable version."""
    source = safe(Path(source))
    if (not source.is_file() or source.suffix.lower() not in contract["candidateIndex"]["extensions"]
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)):
        raise ValueError("Invalid native Save file or candidate name")
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        spec, nodes = definition(p, data)
        target = find_task(p, spec, nodes, tid, data)
        if (not target or not editable(target) or data["services"].get(key) != binding or
                (target["assetTypeId"], target.get("fileId"), target.get("gitCommit")) != identity[:3]):
            raise ValueError("Task or service changed before Save")
        node = task_target(spec, nodes, target)
        types = type_registry([node])["editableTypes"]
        if [types[r] for r in slot_types(node, types, key)] != [contract]:
            raise ValueError("Editable source contract changed before Save")
        folder = p / "Tasks" / tid
        records = candidate_index(p, target, contract)
        if name.casefold() in {k.casefold() for k in records}:
            raise ValueError("Candidate name already exists")
        path = "Work/Saved/" + uuid4().hex + source.suffix.lower()
        dest = contained_file(folder, path, "Work", require=False)
        index = contained_file(folder, contract["candidateIndex"]["path"], "Work", require=False)
        updated = dict(records, **{name: path})
        if len(json.dumps(updated, ensure_ascii=False, indent=2).encode()) > 65536:
            raise ValueError("Candidate index is full")
        # Resolve and check the version loaded by the lease under the mutation
        # lock, BEFORE writing any candidate data, Git ref or manifest.
        revision = None
        if target.get("fileId"):
            member, = source_records(target, data["sourceFiles"])
            revision = source_versions.resolve(p, target, member["path"])
            if expected_source_version != {"fileId": target["fileId"], "gitCommit": revision.commit}:
                raise ValueError("Source version conflict; reopen the explicitly saved registered Source before Save")
        source_commit = candidate_commit = None
        index_written = manifest_written = False
        index_existed = index.is_file()
        original_data = deepcopy(data)
        before_ref = versions.git(p, "for-each-ref", "--format=%(objectname)", versions.REF).decode().strip()
        try:
            copy_atomic(source, dest)
            item = {"path": path, "kind": "Source"}
            candidate_commit = versions.store(p, {versions.task_path(tid, item): dest},
                                              tid + " native candidate " + name)
            if revision:
                source_commit = revision.advance(dest, tid + " native Save " + name)
            jwrite(index, updated)
            index_written = True
            if revision:
                target["checkResults"] = {}
                target["updated_at"] = utc_now()
                put_task(data, target)
                save_manifest(p, data)
                manifest_written = True
                # Last fallible write: only a fully persisted Save can publish a
                # selectable ref. If registration fails, revert every write made
                # by the transaction under the same project mutation lock.
                revision.register(source_commit)
        except Exception:
            if revision and source_commit:
                revision.rollback(source_commit)
            if manifest_written:
                save_manifest(p, original_data)
            if index_written:
                if index_existed:
                    jwrite(index, records)
                else:
                    index.unlink(missing_ok=True)
            if candidate_commit:
                if before_ref:
                    versions.git(p, "update-ref", versions.REF, before_ref, candidate_commit)
                else:
                    versions.git(p, "update-ref", "-d", versions.REF, candidate_commit)
            dest.unlink(missing_ok=True)
            raise
        result = {"path": path, "gitCommit": source_commit or candidate_commit}
        if revision:
            result["sourceVersion"] = {"fileId": target["fileId"], "gitCommit": source_commit}
        return result
