"""Explicit project references; selecting a reference pins its bytes for one task."""
import base64
import re
from pathlib import PurePosixPath

from core.files import jread, safe
from core.resources import copy_atomic, freeze, verify

ID = re.compile(r"R-[a-zA-Z0-9_-]{1,64}\Z")


def contained_file(project, relative, folder, *, require=True):
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative:
        raise ValueError("需要项目相对路径")
    path = PurePosixPath(relative)
    if path.as_posix() != relative or len(path.parts)<2 or path.parts[:1] != (folder,) or ".." in path.parts:
        raise ValueError("文件不在规定目录内")
    result = safe(project / path)
    if require and not result.is_file():
        raise ValueError(f"找不到已登记的文件: {relative}")
    return result


def catalog(project):
    index = safe(project / "References" / "index.json")
    if not index.exists():
        return []
    data = jread(index)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("items"), list):
        raise ValueError("参考目录格式错误")
    rows, ids = [], set()
    for r in data["items"]:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not ID.fullmatch(r["id"]) or r["id"].lower() in ids:
            raise ValueError("参考资料标识无效或重复")
        if not isinstance(r.get("title"), str) or not r["title"].strip():
            raise ValueError("参考资料缺少标题")
        for key in ("description", "origin", "category"):
            if not isinstance(r.get(key, ""), str):
                raise ValueError("参考说明必须是文本")
        path = contained_file(project, r.get("path"), "References", require=False)
        if path == index:
            raise ValueError("参考目录不能引用自身")
        ids.add(r["id"].lower())
        rows.append({k:r.get(k,"") for k in ("id","title","path","origin","description","category")} |
                    {"available":path.is_file(), "size":path.stat().st_size if path.is_file() else None, "extension":path.suffix.lower()})
    return rows


def selected(project, ids):
    if not isinstance(ids, list) or not all(isinstance(s,str) for s in ids) or len(set(ids)) != len(ids):
        raise ValueError("参考选择无效或重复")
    if not ids:
        return []
    by_id = {r["id"]:r for r in catalog(project)}
    if any(i not in by_id for i in ids):
        raise ValueError("未登记的参考资料")
    if any(not by_id[i]["available"] for i in ids):
        raise ValueError("所选参考资料文件不可用")
    return [by_id[i] for i in ids]


def pin(project, records):
    return [{**r, "key":freeze(project, contained_file(project, r["path"], "References")),
             "input_path":"Inputs/References/"+r["id"]+"/"+PurePosixPath(r["path"]).name}
            for r in records]


def extract(project, taskdir, records, create=False):
    from core.tasks.inputs import verify_extracted
    for r in records:
        if not ID.fullmatch(r["id"]):
            raise ValueError("参考标识无效")
        filename = PurePosixPath(r["path"]).name
        expected = f"Inputs/References/{r['id']}/{filename}"
        if r["input_path"] != expected or not filename or ":" in filename or "\\" in filename:
            raise ValueError("参考输入路径无效")
        src = verify(project, r["key"])
        dest = safe(taskdir / expected)
        if create and not dest.exists():
            copy_atomic(src, dest)
        verify_extracted(dest, r["key"])


def preview(project, ref_id):
    r, = selected(project, [ref_id])
    f = contained_file(project,r["path"],"References")
    if f.stat().st_size > 5*1024*1024:
        return {"info":"此文件过大，工作台不内嵌预览","size":f.stat().st_size}
    raw=f.read_bytes()
    mime = ("image/png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else
            "image/jpeg" if raw.startswith(b"\xff\xd8") else
            "image/webp" if raw.startswith(b"RIFF") and raw[8:12]==b"WEBP" else None)
    if mime:
        return {"image":"data:"+mime+";base64,"+base64.b64encode(raw).decode("ascii")}
    if f.suffix.lower() in {".txt",".md"} and len(raw)<=1024*1024:
        return {"text":raw.decode("utf8",errors="replace")}
    return {"info":"此格式未提供内嵌预览","size":len(raw)}
