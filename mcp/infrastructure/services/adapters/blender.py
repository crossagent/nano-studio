"""Local Blender MCP service with exclusive access to the editor."""
from importlib.util import module_from_spec, spec_from_file_location
from threading import Lock
import uuid

from infrastructure.storage.config import config_file
from infrastructure.storage.files import BASE, safe

from infrastructure.services.store import BLENDER_KEY
BLENDER_LOCK = Lock()


def attach(key, unit, ep, credentials):
    if (key == BLENDER_KEY and ep["adapter"] == "blender" and unit["operation"] == "execute_blender_code"
            and unit["capability"] == "blender" and config_file().get("blenderMcp")):
        return {}


def invoke(key, unit, ep, args, probe, project_path):
    settings = config_file().get("blenderMcp")
    if not settings:
        raise ValueError("未配置 Blender MCP 执行器")
    if not BLENDER_LOCK.acquire(blocking=False):
        raise ValueError("Blender 正在执行任务，请稍后重试")
    try:
        spec = spec_from_file_location("community", BASE / "platform/blender/community.py")
        adapter = module_from_spec(spec)
        spec.loader.exec_module(adapter)
        if probe:
            return {"connected": True, "version": adapter.run(settings, "import bpy; print(bpy.app.version_string)")}
        if (set(args) != {"task_id", "code"} or not isinstance(args["code"], str)
                or not 1 <= len(args["code"].strip()) <= 200000):
            raise ValueError("需要 task_id 和 code（1–200000 字符的 Blender Python）")
        work = safe(project_path / "Tasks" / args["task_id"] / "Work" / uuid.uuid4().hex)
        work.mkdir(parents=True)
        code = f"STUDIO_WORK = {work.as_posix()!r}\n" + args["code"]
        (work / "script.py").write_text(code, encoding="utf8")
        output = adapter.run(settings, code, work)
        (work / "result.txt").write_text(output, encoding="utf8")
        return {"work": work.as_posix(), "output": output[:16000],
                "files": [safe(f).as_posix() for f in work.iterdir()
                          if f.is_file() and f.name not in ("script.py", "result.txt")]}
    finally:
        BLENDER_LOCK.release()
