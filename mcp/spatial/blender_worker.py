"""Trusted Blender-side primitives. There is no network port or Python command input."""
import json
from pathlib import Path
import sys


def perform(bpy, command, root):
    kind = command["kind"]
    if kind == "reset":
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if (root / "input.blend").exists():
            ok = bpy.ops.wm.open_mainfile(filepath=str(root / "input.blend"), load_ui=False, use_scripts=False)
            if ok != {"FINISHED"} or bpy.data.libraries or bpy.utils.blend_paths(packed=False):
                raise ValueError("Expected a standalone source")
        bpy.context.preferences.filepaths.save_version = 0
    elif kind == "add_cube":
        if command["name"] in bpy.data.objects:
            raise ValueError("Duplicate object")
        if bpy.ops.mesh.primitive_cube_add(size=command["size"]) != {"FINISHED"}:
            raise RuntimeError("Cube creation failed")
        bpy.context.object.name = command["name"]
    elif kind == "save":
        if bpy.ops.wm.save_as_mainfile(filepath=str(root / "out.blend"), copy=True,
                                       relative_remap=False) != {"FINISHED"}:
            raise RuntimeError("Save failed")
    elif kind == "export":
        if bpy.ops.wm.obj_export(filepath=str(root / "out.obj"), export_materials=False,
                                 export_triangulated_mesh=False) != {"FINISHED"}:
            raise RuntimeError("Export failed")
    elif kind != "inspect":
        raise ValueError("Unknown command")
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    return {"objects": len(meshes), "vertices": sum(len(obj.data.vertices) for obj in meshes)}


def main():
    import bpy
    root = Path(sys.argv[-1])
    for line in sys.stdin.buffer:
        try:
            result = perform(bpy, json.loads(line), root)
        except Exception:
            result = {"error": True}
        print("\nSTUDIO_REPLY " + json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
