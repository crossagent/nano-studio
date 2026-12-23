"""Import a project reference without replacing files or revising any task snapshots."""

import os
import tempfile
from pathlib import Path, PurePosixPath

from application import references
from application.project_manifest import manifest, save_manifest
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.locks import mutation_lock, project_lock
from infrastructure.storage.resources import copy_atomic
from infrastructure.storage.roots import root
from infrastructure.storage.transfer import receive, sha256
from infrastructure.validators.ingress import validate_content, validate_name


def _validate(path, filename):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("参考资料必须是非空文件")
    validate_content(path, filename)


def _import_file(source, dest):
    source = safe(source)
    if not source.is_absolute() or not source.is_file():
        raise ValueError("source_path 必须是服务器本机文件的绝对路径")
    if dest.exists():
        if not dest.is_file() or sha256(source) != sha256(dest):
            raise ValueError("参考文件已存在，不能覆盖")
        _validate(dest, dest.name)
        return dest, sha256(dest), dest.stat().st_size, False
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".import-") as tmp:
        staged = Path(tmp) / dest.name
        digest, size = copy_atomic(source, staged)
        _validate(staged, dest.name)
        os.link(staged, dest)  # Fail if another writer created the target during the copy.
    return dest, digest, size, True


def register(project, reference_id, title, *, path=None, source_path=None, target_name="",
             content=None, content_base64=None, upload_chunk=None,
             origin="", category="", description=""):
    if not references.ID.fullmatch(reference_id) or not title.strip():
        raise ValueError("需要有效的参考资料标识 R-… 和非空标题")
    if sum(x is not None for x in (path, source_path, content, content_base64)) != 1:
        raise ValueError("请只提供 path、source_path、content 或 content_base64 之一")
    if upload_chunk is not None and content_base64 is None:
        raise ValueError("upload_chunk 需要 content_base64")

    p = root(project)
    existing = path is not None
    if existing:
        if target_name:
            raise ValueError("登记已有 path 时不能重命名")
        for part in PurePosixPath(path).parts[1:]:
            validate_name(part, text=False)
    else:
        if source_path is not None and not target_name:
            target_name = Path(source_path).name
        validate_name(target_name, text=content is not None)
        path = "References/" + target_name

    record = dict(id=reference_id, title=title.strip(), path=path, origin=origin,
                  category=category, description=description)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        dest = contained_file(p, path, "References", require=existing)
        if dest.exists() and dest.resolve().relative_to(p.resolve()).as_posix() != path:
            raise ValueError("请使用参考资料的实际路径及大小写")
        registered = False
        for row in references.catalog(p, data):
            if (row["id"].casefold() == reference_id.casefold()
                    or row["path"].casefold() == path.casefold()):
                if any(row[key] != value for key, value in record.items()):
                    raise ValueError("参考资料 ID 或路径已登记，不能覆盖")
                if not row["available"]:
                    raise ValueError("已登记参考文件缺失，请先恢复原文件")
                registered = True

        if existing:
            _validate(dest, dest.name)
            digest, size, created = sha256(dest), dest.stat().st_size, False
        elif source_path is not None:
            _, digest, size, created = _import_file(Path(source_path), dest)
        else:
            result = receive(
                p, dest, content=content, content_base64=content_base64,
                expected_sha256=None, upload_chunk=upload_chunk,
                validate=lambda part: _validate(part, dest.name),
                spool=p / "References" / ".uploads", scope=record,
            )
            if isinstance(result, dict):
                return result
            _, digest, size, created = result

        if not registered:
            try:
                save_manifest(p, {**data, "references": [*data["references"], record]})
            except Exception:
                if created and dest.is_file() and sha256(dest) == digest:
                    dest.unlink()
                raise
        return dict(**record, size=size, sha256=digest, available=True,
                    extension=dest.suffix.lower(), registered=True)
