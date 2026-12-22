"""One-off migration. Prepare and verify every revision before switching any project."""

import hashlib
import json
from pathlib import Path

from infrastructure.storage import versions
from infrastructure.storage.files import jread, jwrite, safe


def digest(path):
    with safe(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def prepare(p, directory):
    if not safe(p / "Objects").is_dir():
        raise ValueError("未找到待迁移的旧文件目录")
    directory.mkdir(parents=True, exist_ok=False)
    original = digest(p / "project.json")
    doc = jread(p / "project.json")
    objects = {x.name: safe(x) for x in safe(p / "Objects").iterdir()}
    for key, path in objects.items():
        if not path.is_file() or digest(path) != key:
            raise ValueError(f"旧对象校验失败 {path}")
    before = versions.store(
        p,
        {"project.json": p / "project.json"},
        "Preserve project records before Git migration",
    )
    seen = set()
    proof = []

    def migrate_files(tid, rows, label):
        if not rows:
            return
        files = {}
        for row in rows:
            key = row.pop("key")
            path = versions.task_path(tid, row)
            if path in files and files[path] != objects[key]:
                raise ValueError(f"同版本路径冲突 {path}")
            files[path] = objects[key]
            seen.add(key)
        commit = versions.store(p, files, label)
        for row in rows:
            row["gitCommit"] = commit
        for path, src in files.items():
            proof.append((commit, path, src.name))

    for t in reversed(doc["tasks"]):
        tid = t["id"]
        migrate_files(tid, t.get("reference_inputs", []), tid + " references")
        revisions = {}
        for sub in [
            *t.get("submission_history", []),
            *([t["submission"]] if "submission" in t else []),
        ]:
            migrate_files(tid, sub["files"], tid + " submission " + sub["id"])
            revisions[sub["id"]] = {f["path"]: f for f in sub["files"]}
        if t.get("files"):
            if "submission" not in t:
                migrate_files(tid, t["files"], tid + " files")
            else:
                old = t["files"]
                new = t["submission"]["files"]
                if len(old) != len(new):
                    raise ValueError(tid + " submission mismatch")
                for a, b in zip(old, new):
                    key = a.pop("key")
                    a["gitCommit"] = b["gitCommit"]
                    if (
                        a != b
                        or (b["gitCommit"], versions.task_path(tid, b), key)
                        not in proof
                    ):
                        raise ValueError(tid + " file mismatch")
        for val in [
            *t.get("validation_history", []),
            *([t["validation"]] if t.get("validation") else []),
        ]:
            for check in val["results"].values():
                for ev in check.get("evidence", []):
                    if not isinstance(ev, dict) or "key" not in ev:
                        continue
                    item = revisions[val["submissionId"]][ev["path"]]
                    if (
                        item["gitCommit"],
                        versions.task_path(tid, item),
                        ev.pop("key"),
                    ) not in proof:
                        raise ValueError(tid + " evidence mismatch")
                    ev["gitCommit"] = item["gitCommit"]
        for rec in [t, *t.get("submission_history", []), t.get("submission", {})]:
            for check in rec.get("checkResults", {}).values():
                m = check.get("measuredOutput", {})
                if "key" in m:
                    m["sha256"] = m.pop("key")
        for revision in t.get("sourceRevisions", []):
            path = t["source_members"][0]["path"]
            old = revision["previous"]
            revision["gitCommit"] = versions.store(
                p, {path: objects[old]}, tid + " before source revision"
            )
            proof.append((revision["gitCommit"], path, old))
            seen.add(old)

    unlinked = sorted(set(objects) - seen)
    if unlinked:
        files = {
            f"Migration/unlinked/file-{i:04d}": objects[k]
            for i, k in enumerate(unlinked)
        }
        commit = versions.store(p, files, "Retain unreferenced historical files")
        proof.extend((commit, path, src.name) for path, src in files.items())
    if {k for _, _, k in proof} != set(objects):
        raise ValueError("incomplete inventory")
    for commit, path, key in proof:
        with versions.materialize(
            p, "", dict(project_member=True, path=path, gitCommit=commit)
        ) as path_on_disk:
            if digest(path_on_disk) != key:
                raise ValueError(f"Git 回读失败 {path}")
    if (
        hashlib.sha256(
            versions.git(p, "cat-file", "blob", before + ":project.json")
        ).hexdigest()
        != original
    ):
        raise ValueError("manifest changed")
    jwrite(directory / "project.json", doc)
    jwrite(
        directory / "report.json",
        dict(
            project=str(p),
            prepared=digest(directory / "project.json"),
            original=original,
            before=before,
            files=proof,
            objects=len(objects),
            unlinked=len(unlinked),
        ),
    )
    print(p.name, len(objects), len(proof), len(unlinked), flush=True)


def split_views(spec):
    for v in spec["views"]:
        if "preview" not in v:
            continue
        b = v.pop("preview")
        v["editablePreview"] = b
        folder = b.pop("evidenceFolder", None)
        if folder:
            body = "bodyReview" in b
            v["artifactPreview"] = dict(
                layout="body_compare" if body else "fit_pair",
                evidenceFolder=folder,
                angles=[0, 90, 180] if body else b["angles"],
                params=b["params"],
            )


def convert_index(doc, report):
    """Migrate only tracked history, never commit a user's uncommitted manifest."""
    versions_by_path = {(path, key): c for c, path, key in report["files"]}

    def walk(x, tid):
        if isinstance(x, list):
            for a in x:
                walk(a, tid)
        if not isinstance(x, dict):
            return
        if "measuredOutput" in x and "key" in x["measuredOutput"]:
            item = x["measuredOutput"]
            item["sha256"] = item.pop("key")
        if "path" in x and "key" in x:
            x["gitCommit"] = versions_by_path[
                (versions.task_path(tid, x), x.pop("key"))
            ]
        for value in x.values():
            walk(value, tid)

    for t in doc["tasks"]:
        walk(t, t["id"])
    split_views(doc["pipeline"])
    return doc


def install(p, directory):
    """Switch only the verified project. Keep old bytes offline until the operator verifies."""
    import tempfile

    from infrastructure.storage.locks import mutation_lock
    from application.task_store import tasks
    from application.workspace import definition, save_manifest

    git = versions.git
    with mutation_lock(p, migrating=True):
        doc = jread(directory / "project.json")
        report = jread(directory / "report.json")
        if report.get("prepared") != digest(directory / "project.json"):
            raise ValueError("待安装的工程清单与准备记录不一致，请重新准备")
        if Path(report["project"]) != p:
            raise ValueError("迁移报告与工程不匹配")
        old = p / "Objects"
        hold = directory / "retired"
        if hold.exists() or digest(p / "project.json") != report["original"]:
            raise ValueError("迁移期间工程已变化，请重新核对")
        split_views(doc["pipeline"])
        tasks(p, *definition(p, doc), doc)
        if git(
            p, "diff", "--cached", "--name-only", "--", "project.json", "Objects"
        ) or git(p, "diff", "--name-only", "--", "Objects"):
            raise ValueError("保留暂存内容，先处理清单或旧快照的独立修改")
        tracked = git(p, "ls-files", "-z", "--", "Objects").split(b"\0")[:-1]
        keys = {k for _, _, k in report["files"]}
        if {f.name for f in safe(old).iterdir()} != keys or any(
            digest(old / k) != k for k in keys
        ):
            raise ValueError("旧目录有变化")
        # Check all mappings even when resuming a previous preparation.
        groups = {}
        for c, path, key in report["files"]:
            groups.setdefault(c, []).append((path, key))
        for c, rows in groups.items():
            items = [
                dict(path=path, gitCommit=c, project_member=True) for path, k in rows
            ]
            found = versions.inspect(p, "", items)
            ids = git(
                p,
                "hash-object",
                "--no-filters",
                "--stdin-paths",
                data=b"".join(b"Objects/" + k.encode() + b"\n" for _, k in rows),
            ).splitlines()
            if any(
                found[path][1] != oid for (path, _), oid in zip(rows, ids, strict=True)
            ):
                raise ValueError("Git 回读与旧对象不同")
        with tempfile.TemporaryDirectory(dir=p, prefix=".studio-migrate-") as temp:
            tmp = Path(temp)
            jwrite(tmp / "project.json", doc)
            jwrite(tmp / "report.json", report)
            tip = versions.store(
                p,
                {
                    "project.json": tmp / "project.json",
                    "Migration/report.json": tmp / "report.json",
                },
                "Record migrated project and version mapping",
            )
        index_patch = None
        if tracked:
            head = git(p, "rev-parse", "HEAD").decode().strip()
            clean = convert_index(
                json.loads(git(p, "show", "HEAD:project.json")), report
            )
            blob = git(
                p,
                "hash-object",
                "-w",
                "--stdin",
                data=json.dumps(clean, ensure_ascii=False, indent=2).encode(),
            ).strip()
            index_patch = b"".join(
                b"0 " + b"0" * len(blob) + b"\t" + name + b"\0" for name in tracked
            )
            index_patch += b"100644 " + blob + b"\tproject.json\0"
            with tempfile.TemporaryDirectory() as tmp:
                idx = Path(tmp) / "index"
                git(p, "read-tree", head, index=idx)
                git(
                    p, "update-index", "-z", "--index-info", data=index_patch, index=idx
                )
                tree = git(p, "write-tree", index=idx).decode().strip()
            new = (
                git(
                    p,
                    "commit-tree",
                    tree,
                    "-p",
                    head,
                    "-p",
                    tip,
                    "-m",
                    "Migrate tracked deliverables and evidence to Git versions",
                )
                .decode()
                .strip()
            )
        if digest(p / "project.json") != report["original"]:
            raise ValueError("清单并发修改")
        previous = (p / "project.json").read_bytes()
        updated = False
        try:
            save_manifest(p, doc)
            tasks(p, *definition(p))
            old.rename(hold)
            if index_patch:
                git(p, "update-ref", "HEAD", new, head)
                updated = True
                git(p, "update-index", "-z", "--index-info", data=index_patch)
        except Exception:
            if updated:
                git(p, "update-ref", "HEAD", head, new)
            if hold.exists():
                hold.rename(old)
            (p / "project.json").write_bytes(previous)
            raise
        print(p.name, tip, len(tracked), flush=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="仅迁移明确指定的单个工程")
    parser.add_argument("action", choices=["prepare", "install"])
    parser.add_argument("project", type=Path)
    parser.add_argument("backup", type=Path, help="同盘、工程外的专用备份目录")
    args = parser.parse_args()
    project = safe(args.project.absolute())
    backup = safe(args.backup.absolute())
    if (
        backup.is_relative_to(project)
        or project.is_relative_to(backup)
        or backup.drive != project.drive
    ):
        parser.error("请将备份目录放在同盘且与工程目录不重叠的位置")
    (prepare if args.action == "prepare" else install)(project, backup)
