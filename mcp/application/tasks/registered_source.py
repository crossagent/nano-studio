"""Read and revise the single registered source of an editable task."""

import base64
import os
from functools import lru_cache

from Schema.transfer import READ_BYTES
from application.assets import require_registered
from infrastructure.validators.ingress import validate_content, validate_name
from application.pipelines import type_registry
from domain.assets.sources import validate_source
from infrastructure.storage.files import safe
from infrastructure.storage.roots import root
from infrastructure.storage.files import contained_file
from infrastructure.storage.resources import copy_atomic
from infrastructure.storage import versions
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
        raise ValueError("file_id 必须与任务绑定的注册源文件一致")
    if not editable(task):
        raise ValueError("仅制作中或已退回的任务可以操作当前注册源")
    node = nodes[task["step"] - 1]
    relative = task["source_members"][0]["path"]
    source = contained_file(p, relative, "Source")
    if source.stat().st_nlink != 1:
        raise ValueError("注册源文件不支持硬链接")
    validate_source(node, type_registry([node]), relative)
    require_registered(p, node, [relative])
    return source


def read_source(project, task_id, file_id, offset=None, expected_sha256=None):
    p = root(project)
    with project_lock(p):
        source = _bound(p, manifest(p), task_id, file_id)
        before = source.stat()
        digest = _read_digest(source, _version(before))
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError("源文件已变化，请重新读取")
        result = dict(project=project, task_id=task_id, file_id=file_id,
                      path=source.relative_to(p).as_posix(), sha256=digest, size=before.st_size)
        if offset is not None:
            if not 0 <= offset <= before.st_size or (offset and not expected_sha256):
                raise ValueError("读取偏移越界或续读缺少 expected_sha256")
            with source.open("rb") as stream:
                stream.seek(offset)
                block = stream.read(READ_BYTES)
            end = offset + len(block)
            result.update(content_base64=base64.b64encode(block).decode("ascii"),
                          next_offset=end if end < before.st_size else None)
        after = source.stat()
        if _version(before) != _version(after):
            raise ValueError("读取期间源文件已变化，请重试")
        return result


def update_source(project, task_id, file_id, expected_sha256, *, content=None,
                  content_base64=None, upload_chunk=None):
    if not expected_sha256:
        raise ValueError("先用 studio_task_read_source 获取 expected_sha256")
    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        source = _bound(p, data, task_id, file_id)
        validate_name(source.name, text=content is not None)

        def commit(part, previous, digest):
            now = utc_now()
            before = source.stat()
            old = dict(path=source.relative_to(p).as_posix(), project_member=True)
            old["gitCommit"] = versions.store(p,{old["path"]:source},task_id+" before source edit")
            for record in data["tasks"]:
                if record.get("fileId") == file_id and editable(record):
                    record["checkResults"] = {}
                    record["record_updated_utc"] = record["updated_at"] = now
                    if record["id"] == task_id:
                        record.setdefault("sourceRevisions", []).append(
                            dict(fileId=file_id, gitCommit=old["gitCommit"], previous=previous, sha256=digest, utc=now)
                        )
            if sha256(source) != previous:
                raise ValueError("保存旧版期间源文件已变化，请重新读取")
            if _version(before) != _version(safe(source).stat()):
                raise ValueError("源文件已变化，请重新读取")
            os.replace(part, source)
            try:
                save_manifest(p, data)
            except Exception:
                if sha256(source) == digest:
                    with versions.materialize(p,task_id,old) as saved:
                        copy_atomic(saved, source)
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
                    path=source.relative_to(p).as_posix(), sha256=digest, size=size, changed=changed)
