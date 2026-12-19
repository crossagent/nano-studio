"""Resolve published upstream versions, including ordered shots and adopted pairs."""

import re


def inputs(rows, step, deps):
    return {
        str(n): max(
            (t for t in rows if t["step"] == n and t["state"] == "已发布"),
            key=lambda t: t["version"],
            default={"id": None},
        )["id"]
        for n in deps[step - 1]
    }


SCOPE_FIELDS = ("act", "scene", "shot_table", "shot_table_version", "shot")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def scope_for(node, scope):
    mode = node.get("scope")
    if mode not in ("table", "shot"):
        if scope is not None:
            raise ValueError("此节点不使用镜头范围")
        return None
    keys = SCOPE_FIELDS if mode == "shot" else SCOPE_FIELDS[:-1]
    if (
        not isinstance(scope, dict)
        or scope.keys() != set(keys)
        or any(not isinstance(v, str) or not ID.fullmatch(v) for v in scope.values())
    ):
        raise ValueError("请明确提供范围：" + "、".join(keys))
    return scope


def dep_scope(node, target):
    if node.get("scope") == "table":
        return {k: target[k] for k in SCOPE_FIELDS[:-1]}
    return target if node.get("scope") == "shot" else None


def latest(rows, number, scope):
    return max(
        (t for t in rows if t["step"] == number and t["state"] == "已发布" and t.get("scope") == scope),
        key=lambda t: t["version"],
        default={"id": None},
    )["id"]


def scoped_inputs(rows, step, deps, nodes, task, adopted_sources=()):
    mode = nodes[step - 1].get("scope")
    target = scope_for(nodes[step - 1], task.get("scope"))
    selection = task.get("shot_inputs")
    result = {}
    used_selection = False
    for n in deps[step - 1]:
        node = nodes[n - 1]
        if mode == "assembly" and node.get("scope") == "shot":
            if (
                not isinstance(selection, list)
                or not 1 <= len(selection) <= 200
                or any(not isinstance(i, str) for i in selection)
                or len(set(selection)) != len(selection)
            ):
                raise ValueError("请按剪辑顺序显式选择 1–200 个不同的镜头发布任务")
            by_id = {t["id"]: t for t in rows if t["step"] == n and t["state"] == "已发布"}
            selected_scopes = set()
            for ix, tid in enumerate(selection, 1):
                row = by_id.get(tid)
                if not row or not row.get("scope"):
                    raise ValueError("剪辑输入不是本项目的已发布镜头")
                selected = scope_for(node, row["scope"])
                key = tuple(selected[k] for k in SCOPE_FIELDS)
                if key in selected_scopes or latest(rows, n, selected) != tid:
                    raise ValueError("剪辑包含重复镜头或已过期的镜头版本；请重新选择")
                selected_scopes.add(key)
                result[f"{n}:{ix}"] = tid
            used_selection = True
        elif node.get("scope") in ("table", "shot") and target is None:
            raise ValueError("上游是带范围的产物，不能自动选取跨镜头版本")
        else:
            result[str(n)] = latest(rows, n, dep_scope(node, target))
    if selection is not None and not used_selection:
        raise ValueError("此节点不接收镜头发布任务列表")
    # The optional historical bridge is already validated as a reciprocal,
    # operator-pinned complete pair. Never merge half a pair with a new task.
    if nodes[step - 1]["id"] == "shot" and not any(result.values()):
        by_kind = {
            a["kind"]: a for a in adopted_sources if a.get("scope") == target and a.get("paired_id")
        }
        video, photo = by_kind.get("video"), by_kind.get("image")
        if video and photo and (video["paired_id"], photo["paired_id"]) == (photo["id"], video["id"]):
            for n in deps[step - 1]:
                dep = nodes[n - 1]["id"]
                if dep in ("previs", "key"):
                    a = video if dep == "previs" else photo
                    result[str(n)] = adopted_ref(a)
    return result


def adopted_ref(row):
    return row["id"] + "@" + row["sha256"]


def require_fresh_history(rows, refs, deps, nodes, adopted_sources, visited=None):
    visited = set() if visited is None else visited
    by_id = {t["id"]: t for t in rows if t["state"] == "已发布"}
    for ref in refs.values():
        if not ref or ref in visited or ref not in by_id:
            continue
        visited.add(ref)
        task = by_id[ref]
        expected = scoped_inputs(rows, task["step"], deps, nodes, task, adopted_sources)
        if not all(expected.values()) or expected != task["inputs"]:
            raise ValueError("上游发布的输入版本已过期；请从相同镜号重新出候选")
        require_fresh_history(rows, expected, deps, nodes, adopted_sources, visited)
