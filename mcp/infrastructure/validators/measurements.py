"""Dispatch only known measurement implementations with contract-checked input paths."""
import subprocess
from pathlib import Path

from PIL import Image

from Schema.validators import VALIDATORS
from infrastructure.storage.files import safe
from infrastructure.validators import blender_mesh, media

MEASUREMENTS = {
    "video_spec": media.video,
    "image_spec": media.image,
    "mesh_transform": blender_mesh.measure,
    "mesh_uv": blender_mesh.measure,
    "projection_coverage": blender_mesh.measure,
}

MEASUREMENT_ERRORS = (ValueError, OSError, KeyError, SyntaxError, subprocess.SubprocessError, Image.DecompressionBombError)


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
    spec = VALIDATORS[key]
    args = {k: inputs[k] for k in spec.inputs}
    path = task_file(directory, args[spec.file_input], spec.folders)
    return MEASUREMENTS[key](path, key, args)
