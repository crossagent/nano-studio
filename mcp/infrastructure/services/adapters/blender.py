"""Each synchronous call runs in a separate background process and task directory."""
from contextlib import ExitStack
from importlib.util import module_from_spec, spec_from_file_location

from jsonschema import Draft202012Validator

from infrastructure.storage import source_versions, worktrees
from infrastructure.storage.config import config_file
from infrastructure.storage.files import BASE, safe

from infrastructure.services.store import BLENDER_KEY, BLENDER_SCHEMA


def attach(key, unit, ep, credentials):
    if (key == BLENDER_KEY and ep["adapter"] == "blender" and unit["operation"] == "execute_blender_code"
            and unit["capability"] == "blender" and config_file().get("blenderMcp")):
        return dict(schema=BLENDER_SCHEMA, taskInput="editable", requiresTaskWorkspace=True, maxConcurrent=2)


def invoke(key, unit, ep, args, probe, project_path):
    settings = config_file().get("blenderMcp")
    if not settings:
        raise ValueError("未配置 Blender MCP 执行器")
    spec = spec_from_file_location("community", BASE / "platform/blender/community.py")
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    if probe:
        return {"connected": True, "version": adapter.run(settings, "import bpy; print(bpy.app.version_string)")}
    args, source = args
    if not Draft202012Validator(BLENDER_SCHEMA).is_valid(args) or not args["code"].strip():
        raise ValueError("需要 task_id、code 和可选的任务源引用 source")
    revision = source if isinstance(source, source_versions.Revision) else None
    if revision:
        source = revision.original
    if source is not None and source.suffix.lower() != ".blend":
        raise ValueError("继续编辑需要当前任务的 .blend 原生工程文件")
    files = {"working.blend": revision.blob if revision else source} if source else {}
    tree = worktrees.create(project_path, args["task_id"], "blender", files, locked=True)
    work = tree.path
    try:
        code = f"STUDIO_WORK = {work.as_posix()!r}\n" + args["code"]
        (work / "script.py").write_text(code, encoding="utf8")
        with ExitStack() as stack:
            if revision and not revision.matches(source):
                # Blender resolves // links against the directory where it opened the file.
                source = stack.enter_context(revision.materialize(directory=source.parent))
            output = adapter.run(settings, code, work, source=source)
        (work / "result.txt").write_text(output, encoding="utf8")
    finally:
        tree.unlock()
    return {"work": work.as_posix(), "worktree": tree.describe(), "output": output[:16000],
            "files": [safe(f).as_posix() for f in work.iterdir()
                      if f.is_file() and f.name not in (".git", "script.py", "result.txt")]}
