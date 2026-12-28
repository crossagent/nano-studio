"""Read-only format checks for the built-in editor formats."""
import math

from working.cutlass_bundle import measure_mp4
from working.cutlass_fcpxml import measure as measure_fcpxml


def measure(ability, data, file=None):
    if ability == "video_editing":
        if file and file.lower().endswith(".fcpxml"):
            return measure_fcpxml(data)
        if file and not file.lower().endswith(".mp4"):
            raise ValueError("Unsupported video validation format")
        return measure_mp4(data)
    try:
        text = data.decode("utf8")
    except UnicodeError:
        raise ValueError("Expected UTF-8 input") from None
    if ability == "writing":
        return {"characters": len(text), "lines": len(text.splitlines())}
    # Count the geometry actually present. Never resolve mtllib or load external files.
    lines = text.splitlines()
    vertices = 0
    for line in lines:
        if line.startswith("v "):
            try:
                xyz = line.split()[1:4]
                if len(xyz) != 3 or not all(math.isfinite(float(x)) for x in xyz):
                    raise ValueError
            except ValueError:
                raise ValueError("Invalid OBJ vertex record") from None
            vertices += 1
    if not vertices:
        raise ValueError("No OBJ vertex records")
    return {"vertices": vertices, "objects": sum(line.startswith("o ") for line in lines)}
