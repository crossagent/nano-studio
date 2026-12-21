"""Read-only measurements in Blender. No baking, rendering or scene writes."""
import json
import sys
from pathlib import Path

import bpy
from mathutils.bvhtree import BVHTree


def mesh(name):
    obj = bpy.context.scene.objects.get(name)
    if not obj or obj.type != "MESH" or not obj.data.polygons:
        raise ValueError(f"需要非空网格 {name}")
    return obj


def uv_comparison(target, reference):
    a, b = target.data, reference.data
    if not a.uv_layers.active or not b.uv_layers.active:
        raise ValueError("目标或基准缺少活动 UV")
    same = (len(a.vertices) == len(b.vertices) and len(a.polygons) == len(b.polygons)
            and all(tuple(x.vertices) == tuple(y.vertices) for x, y in zip(a.polygons, b.polygons)))
    if not same:
        return dict(topology_match=0, uv_delta=0), [{"issue": "面或顶点顺序不一致，无法逐角比较"}]
    delta = max((x.uv - y.uv).length for x, y in zip(
        a.uv_layers.active.data, b.uv_layers.active.data, strict=True))
    return dict(topology_match=1, uv_delta=delta), []


def coverage(target, source):
    # Diagnostic sample per triangle. This is not the renderer's texel hit mask.
    bake = bpy.context.scene.render.bake
    if bake.use_cage:
        raise ValueError("暂不支持自定义投射笼")
    data = source.data
    tree = BVHTree.FromPolygons(
        [source.matrix_world @ v.co for v in data.vertices],
        [tuple(p.vertices) for p in data.polygons])
    data = target.data
    data.calc_loop_triangles()
    normal_matrix = target.matrix_world.to_3x3().inverted().transposed()
    misses = 0
    examples = []
    for tri in data.loop_triangles:
        normal = (normal_matrix @ tri.normal).normalized()
        point = target.matrix_world @ tri.center
        origin = point + normal * bake.cage_extrusion
        hit = tree.ray_cast(origin, -normal, bake.max_ray_distance or 1e15)
        if hit[0] is None:
            misses += 1
            if len(examples) < 20:
                examples.append(dict(issue="射线未命中", face=tri.polygon_index, world=list(point)))
    count = len(data.loop_triangles)
    if not count:
        raise ValueError("目标无有效三角面")
    return dict(samples=count, missed_samples=misses, coverage_ratio=1 - misses / count), examples


def inspect(args):
    target = mesh(args["target"])
    op = args["operation"]
    other = mesh(args["reference" if op == "mesh_uv" else "source"])
    if other == target or other.data == target.data:
        raise ValueError("请使用独立的比较网格")
    if op == "mesh_uv":
        return uv_comparison(target, other)
    if op == "mesh_transform":
        delta = max(abs(a - b) for x, y in zip(target.matrix_world, other.matrix_world)
                    for a, b in zip(x, y))
        return dict(matrix_delta=delta), []
    if op == "projection_coverage":
        return coverage(target, other)
    raise ValueError("未知检查器")


if __name__ == "__main__":
    request, report = sys.argv[sys.argv.index("--") + 1:]
    metrics, findings = inspect(json.loads(Path(request).read_text(encoding="utf8")))
    Path(report).write_text(json.dumps(dict(metrics=metrics, findings=findings), allow_nan=False),
                            encoding="utf8")
