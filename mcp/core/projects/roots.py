"""Project directories are configured by the operator, never supplied by the client."""

import os
import re
import subprocess
import tempfile
from pathlib import Path

from core.storage.files import BASE, TOOL_DIR_NAMES, jread, safe
from core.pipelines.definition import compile_definition, graph, template_path, template_source
from core.projects.manifest import save_manifest


def configuration():
    file = Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).absolute()
    roots = {}
    tool_dirs = tuple(BASE / name for name in TOOL_DIR_NAMES)
    for item in jread(file)["roots"]:
        if not isinstance(item, dict) or set(item) != {"path", "default"}:
            raise ValueError("项目根目录配置只接受 path 和 default")
        path = safe(Path(item["path"]))
        if not path.is_absolute():
            raise ValueError("根目录必须是绝对路径")
        if (
            path.as_posix().casefold() in {key.casefold() for key in roots}
            or path == BASE
            or BASE.is_relative_to(path)
            or any(
                path.is_relative_to(other) or other.is_relative_to(path) for other, _ in roots.values()
            )
            or any(path.is_relative_to(d) or d.is_relative_to(path) for d in tool_dirs)
        ):
            raise ValueError("项目根目录不得重复、嵌套或与工具目录重叠")
        template_path(item["default"])
        roots[path.as_posix()] = path, item["default"]
    if not roots:
        raise ValueError("请配置项目根目录")
    return roots


ROOTS = configuration()


def projects(*, matching=None):
    """Filter directory names before filesystem checks, retaining case conflicts."""
    folded = matching.casefold() if matching is not None else None
    for base, default in ROOTS.values():
        if not safe(base).is_dir():
            continue
        paths = base.iterdir()
        if folded is None:
            paths = sorted(paths, key=lambda p: p.name.casefold())
        for p in paths:
            if p.name.startswith(".") or (folded is not None and p.name.casefold() != folded):
                continue
            if p.is_dir() and not p.is_symlink() and p.resolve() == p.absolute():
                yield p.name, p, default


def root(name):
    matches = list(projects(matching=name))
    if len(matches) > 1:
        raise ValueError("多个根目录下有同名项目，请先改名")
    if matches and matches[0][0] == name:
        return safe(matches[0][1])
    raise ValueError("项目目录不存在，请刷新列表")


def create_folder(name, root_key, config):
    if not re.fullmatch(r"[\w-]{1,48}", name) or Path(name).is_reserved():
        raise ValueError("名称限 1–48 个文字、数字、下划线或短横线")
    if root_key not in ROOTS:
        raise ValueError("请选择项目列表提供的根目录")
    if any(projects(matching=name)):
        raise ValueError("已有同名项目")
    path = safe(ROOTS[root_key][0] / name)
    template = config["pipeline"]
    source = template_source(template)
    graph(compile_definition(template, source), config.get("enabled", []))
    # Publish the directory only after the instance and its private repository exist.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".studio-init-") as tmp:
        folder = Path(tmp) / name
        folder.mkdir()
        document = dict(config, pipeline=source, tasks=[], invalidations=[], references=[])
        save_manifest(folder, document)
        # Do not inherit another repository's work tree, index or per-command configuration.
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        subprocess.run(["git", "init", "--quiet", "--initial-branch=main", str(folder)],
                       check=True, env=env)
        folder.rename(path)
    return {"project": name}
