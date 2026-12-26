"""Task-owned edit membership in a shared native project; never move UE packages."""
from pathlib import PurePosixPath

from infrastructure.storage.files import contained_file


def unreal_projects(paths, *packages):
    """Find declared UE roots containing all packages without scanning neighbouring folders."""
    return [path for path in paths if path.lower().endswith(".uproject")
            and all(PurePosixPath(package).is_relative_to(PurePosixPath(path).parent / "Content")
                    for package in packages)]


def native_document(path, paths):
    """A document is its own entry. An isolated UE package has no unambiguous entry."""
    if not path.lower().endswith((".uasset", ".umap")):
        return path
    projects = unreal_projects(paths, path)
    return projects[0] if len(projects) == 1 else None


def candidate_file(p, task_id, reference):
    """Resolve a file from the task's registered candidate index."""
    task = p / "Tasks" / task_id
    path = contained_file(task, reference, "Work", require=False)
    if reference.startswith("Work/Saved/"):
        # A saved candidate refers to immutable bytes, not whatever happens to
        # be in a cached copy. Restore an absent copy and reject changed bytes.
        from infrastructure.storage import versions
        commit = versions.git(p, "rev-parse", versions.REF).decode().strip()
        versions.extract(p, task_id, {"path": reference, "gitCommit": commit}, path, create=True)
    elif not path.is_file():
        from infrastructure.storage.worktrees import restore_member
        restore_member(p, task_id, path)
    return contained_file(task, reference, "Work")


def members(p, records, *, pinned=False):
    if not isinstance(records, list):
        raise ValueError("任务源文件成员格式无效")
    result, seen = [], set()
    for r in records:
        if not isinstance(r,dict) or set(r)-{"path","nativeProject"} or not isinstance(r.get("path"),str):
            raise ValueError("需要任务的可编辑文件成员")
        src = contained_file(p, r["path"], "Source", require=not pinned)
        if src in seen:
            raise ValueError("任务源文件成员重复")
        seen.add(src)
        if "nativeProject" in r:
            native_project = contained_file(p, r["nativeProject"], "Source")
            if native_project.suffix.lower() != ".uproject" or not src.is_relative_to(native_project.parent):
                raise ValueError("UE 成员必须归属同一工程")
        result.append((r,src))
    return result
