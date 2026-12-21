"""Fixed measurements only. Project definitions cannot supply executable code."""
import math
import operator
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from core.files import BASE, jread, jwrite, safe

METRICS = {
    "image_spec": {"width", "height", "channels", "rgb"},
    "mesh_transform": {"matrix_delta"},
    "mesh_uv": {"uv_delta", "topology_match"},
    "projection_coverage": {"coverage_ratio", "missed_samples", "samples"},
}
INPUTS = {
    "image_spec": ("image",),
    "mesh_transform": ("scene", "source", "target"),
    "mesh_uv": ("scene", "reference", "target"),
    "projection_coverage": ("scene", "source", "target"),
}
OPS = {"eq": operator.eq, "gte": operator.ge, "lte": operator.le}


def task_file(directory, name, folders):
    path = Path(name)
    if (path.drive or path.root or path.as_posix() != name or len(path.parts) < 2 or path.parts[0] not in folders
            or ".." in path.parts or ":" in name or "\\" in name):
        raise ValueError(f"须指定任务内的相对路径 {folders}")
    file = safe(directory / path)
    if not file.is_file():
        raise ValueError(f"未找到任务文件 {name}")
    return file


def measure(directory, key, inputs):
    args = {k: inputs[k] for k in INPUTS[key]}
    if key == "image_spec":
        path = task_file(directory, args["image"], ("Source", "Evidence", "Output"))
        with Image.open(path) as im:
            im.load()
            return dict(width=im.width, height=im.height, channels=len(im.getbands()),
                        rgb=int(im.mode in ("RGB", "RGBA"))), []

    from core.service_client import config_file

    scene = task_file(directory, args["scene"], ("Work", "Source", "Evidence"))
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


def inspect_check(directory, check, inputs):
    rule = check["validator"]
    key = rule["validatorId"]
    result = dict(criterion=check, inputs={k: inputs.get(k) for k in INPUTS[key]})
    try:
        metrics, findings = measure(directory, key, inputs)
        if set(metrics) != METRICS[key] or not all(math.isfinite(v) for v in metrics.values()):
            raise ValueError("检查器没有返回完整有效的测量值")
        failures = []
        for assertion in rule["assertions"]:
            name, op, expected = (assertion[k] for k in ("metric", "operator", "expected"))
            if not OPS[op](metrics[name], expected):
                failures.append(f"{name} 实测 {metrics[name]}，要求 {op} {expected}")
        return dict(result, metrics=metrics, findings=findings,
                    status="failed" if failures else "passed",
                    reason="；".join(failures)[:1000] if failures else "测量值符合标准")
    except (ValueError, OSError, KeyError, SyntaxError, subprocess.SubprocessError, Image.DecompressionBombError) as exc:
        reason = f"缺少检查输入 {exc}" if isinstance(exc, KeyError) else str(exc)
        return dict(result, status="error", reason=reason[:1000] or "检查器运行失败",
                    metrics={}, findings=[])
