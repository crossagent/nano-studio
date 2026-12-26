"""Read and revise the single registered source of an editable task."""

import base64
import os
from functools import lru_cache
from contextlib import nullcontext

from Schema.transfer import READ_BYTES
from application.editable_sources import require_registered
from infrastructure.validators.ingress import validate_content, validate_name
from application.pipelines import type_registry
from domain.editable_sources.sources import validate_source
from infrastructure.storage.files import safe
from infrastructure.storage.roots import root
from infrastructure.storage.files import contained_file
from infrastructure.storage.resources import copy_atomic
from infrastructure.storage import source_versions
from domain.editable_sources.bindings import records
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import find_task, utc_now
from infrastructure.storage.transfer import receive, sha256
from domain.tasks.transitions import editable
from application.project_manifest import definition, manifest, save_manifest


def _version(stat):
    return stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=32)
def _read_digest(source, version):
    # Avoid hashing a multi-GB source once per read block. Writes always rehash.
    return sha256(source)


def _bound(p, data, task_id, file_id):
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task or not file_id or task.get("fileId") != file_id:
        raise ValueError("file_id 必须与任务绑定的登记源文件一致")
    if not editable(task):
        raise ValueError("仅制作中或已退回的任务可以操作当前注册源")
    node = nodes[task["step"] - 1]
    relative = records(task, data["sourceFiles"])[0]["path"]
    source = contained_file(p, relative, "Source", require=False)
    if source.is_file() and source.stat().st_nlink != 1:
        raise ValueError("注册源文件不支持硬链接")
    validate_source(node, type_registry([node]), relative)
    require_registered(p, node, [relative])
    return source_versions.resolve(p, task, relative)


@lru_cache(maxsize=32)
def _matches(revision, version):
    return revision.matches(revision.original)


def read_source(project, task_id, file_id, offset=None, expected_sha256=None):
    p = root(project)
    with project_lock(p):
        revision = _bound(p, manifest(p), task_id, file_id)
        original = revision.original
        before = _version(original.stat()) if original.is_file() else None
        same = before and _matches(revision, before)
        with nullcontext(original) if same else revision.materialize() as source:
            size = source.stat().st_size
            digest = _read_digest(source, before) if same else sha256(source)
            if expected_sha256 is not None and digest != expected_sha256:
                raise ValueError("源文件已变化，请重新读取")
            result = dict(project=project, task_id=task_id, file_id=file_id,
                          path=revision.path, sha256=digest, size=size, gitCommit=revision.commit)
            if offset is not None:
                if not 0 <= offset <= size or (offset and not expected_sha256):
                    raise ValueError("读取偏移越界或续读缺少 expected_sha256")
                with source.open("rb") as stream:
                    stream.seek(offset)
                    block = stream.read(READ_BYTES)
                end = offset + len(block)
                result.update(content_base64=base64.b64encode(block).decode("ascii"),
                              next_offset=end if end < size else None)
            if same and _version(safe(original).stat()) != before:
                raise ValueError("读取期间源文件已变化，请重试")
            return result


def update_source(project, task_id, file_id, expected_sha256, *, content=None,
                  content_base64=None, upload_chunk=None):
    if not expected_sha256:
        raise ValueError("先用 studio_task_read_source 获取 expected_sha256")
    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        revision = _bound(p, data, task_id, file_id)
        source = revision.original
        if not revision.matches(source):
            raise ValueError("版本冲突，共享源已偏离任务固定版本，请新建任务或另存候选")
        current = revision.commit
        validate_name(source.name, text=content is not None)

        def commit(part, previous, digest):
            nonlocal current
            before = source.stat()
            if not revision.matches(source):
                raise ValueError("版本冲突，当前源已偏离任务固定版本")
            record = next(t for t in data["tasks"] if t["id"] == task_id)
            record["checkResults"] = {}
            record["record_updated_utc"] = record["updated_at"] = utc_now()
            current = revision.advance(part, f"{task_id} update {file_id}\n\n{previous} -> {digest}")
            try:
                if sha256(source) != previous or _version(before) != _version(safe(source).stat()):
                    raise ValueError("保存期间源文件已变化，请重新读取")
                os.replace(part, source)
                try:
                    save_manifest(p, data)
                    revision.register(current)
                except Exception:
                    if sha256(source) == digest:
                        with revision.materialize() as saved:
                            copy_atomic(saved, source)
                    raise
            except Exception:
                revision.rollback(current)
                raise

        result = receive(
            safe(p / "Tasks" / task_id), source, content=content, content_base64=content_base64,
            expected_sha256=expected_sha256, upload_chunk=upload_chunk,
            validate=lambda part: validate_content(part, source.name), commit=commit,
        )
        if isinstance(result, dict):
            return result
        _, digest, size, changed = result
        return dict(project=project, task_id=task_id, file_id=file_id,
                    path=revision.path, gitCommit=current, sha256=digest, size=size, changed=changed)
