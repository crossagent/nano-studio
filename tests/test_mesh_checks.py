"""Optional integration test with an isolated Blender scene, never a production mesh."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.validators.measurements import measure


@unittest.skipUnless(os.getenv("STUDIO_TEST_BLENDER"), "Set STUDIO_TEST_BLENDER to a Blender executable")
class NativeMeshChecks(unittest.TestCase):
    def test_geometry_and_misses(self):
        exe = os.environ["STUDIO_TEST_BLENDER"]
        with tempfile.TemporaryDirectory() as td, patch("infrastructure.validators.blender_mesh.config_file",
                return_value={"blenderMcp": {"executable": exe}}):
            scene = Path(td) / "Work" / "scene.blend"
            scene.parent.mkdir()
            code = """
import bpy, sys
for name in ['source', 'target', 'reference', 'away', 'edited']:
    bpy.ops.mesh.primitive_plane_add(size=2)
    obj = bpy.context.object
    obj.name = name
    if name == 'away':
        obj.location.x = 5
    if name == 'edited':
        obj.data.uv_layers.active.data[0].uv.x += 0.25
bpy.context.scene.render.bake.cage_extrusion = 0.2
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
"""
            subprocess.run([exe, "--background", "--factory-startup", "--disable-autoexec",
                            "--python-exit-code", "1", "--python-expr", code, "--", str(scene)],
                           check=True, capture_output=True, timeout=90)
            def inspect(key, **objects):
                args = dict(scene="Work/scene.blend", source="source", target="target", reference="reference")
                args.update(objects)
                return measure(Path(td), key, args)
            self.assertEqual(inspect("mesh_transform")[0]["matrix_delta"], 0)
            self.assertEqual(inspect("mesh_transform", source="away")[0]["matrix_delta"], 5)
            self.assertEqual(inspect("mesh_uv")[0]["uv_delta"], 0)
            self.assertAlmostEqual(inspect("mesh_uv", target="edited")[0]["uv_delta"], 0.25)
            self.assertEqual(inspect("projection_coverage")[0]["coverage_ratio"], 1)
            metrics, findings = inspect("projection_coverage", source="away")
            self.assertEqual(metrics["coverage_ratio"], 0)
            self.assertEqual(findings[0]["face"], 0)
            self.assertEqual(len(findings[0]["world"]), 3)
