"""Run a registered mesh check in an isolated native Blender process."""
import subprocess
import tempfile
from pathlib import Path

from infrastructure.storage.config import config_file
from infrastructure.storage.files import BASE, jread, jwrite


def measure(scene, key, args):
    if scene.suffix.lower() != ".blend":
        raise ValueError("请指定烘焙工作场景 .blend")
    exe = config_file().get("blenderMcp", {}).get("executable")
    if not exe or not Path(exe).is_file():
        raise ValueError("未配置可用的 blenderMcp.executable")
    script = BASE / "platform" / "blender" / "validate_mesh.py"
    with tempfile.TemporaryDirectory() as td:
        request, report = Path(td) / "in.json", Path(td) / "out.json"
        jwrite(request, dict(operation=key, **args))
        run = subprocess.run(
            [exe, "--background", "--factory-startup", "--disable-autoexec", str(scene),
             "--python-exit-code", "1", "--python", str(script), "--", str(request), str(report)],
            cwd=td, capture_output=True, timeout=180,
        )
        if run.returncode or not report.is_file():
            detail = (run.stdout + run.stderr).decode("utf8", "replace")
            raise ValueError("Blender 检查失败 " + detail[-550:])
        data = jread(report)
        return data["metrics"], data["findings"]
