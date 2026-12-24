"""Blender main-thread operations. No client-supplied paths for Studio operations."""
import ast
import gc
import hashlib
import json
import os
from pathlib import Path
import runpy

import bpy

viewport = runpy.run_path(str(Path(__file__).parents[1] / "preview/blender_viewport.py"))["viewport"]


def inspect_scene(mesh=None, offset=0, limit=256):
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    if mesh is not None:
        obj = scene.objects.get(mesh)
        if not obj or obj.type != "MESH":
            raise ValueError("当前场景中没有该网格对象")
        vertices = obj.data.vertices
        end = min(offset + limit, len(vertices))
        return dict(mesh=mesh, offset=offset, total=len(vertices),
                    vertices=[list(vertices[i].co) for i in range(offset, end)],
                    nextOffset=end if end < len(vertices) else None)
    objects = []
    for obj in list(scene.objects)[:256]:
        item = dict(name=obj.name, type=obj.type, location=list(obj.location),
                    rotation=list(obj.rotation_euler), scale=list(obj.scale))
        if obj.type == "MESH":
            item.update(vertices=len(obj.data.vertices), materials=[m.name for m in obj.data.materials if m])
        if obj.type == "CAMERA":
            item.update(lens=obj.data.lens, projection=obj.data.type)
        objects.append(item)
    return dict(scene=scene.name, frame=scene.frame_current, objects=objects, objectCount=len(scene.objects),
                camera=scene.camera.name if scene.camera else None,
                materials=[dict(name=m.name, color=list(m.diffuse_color)) for m in list(bpy.data.materials)[:256]],
                render=dict(engine=scene.render.engine, width=scene.render.resolution_x, height=scene.render.resolution_y))


def capture(path, yaw):
    bpy.context.view_layer.update()
    original = bpy.context.scene
    scene = original.copy()
    camera = None
    try:
        camera = viewport(scene, yaw)
        render = scene.render
        render.use_compositing = render.use_sequencer = render.use_border = render.use_multiview = False
        render.resolution_percentage = 100
        if hasattr(render.image_settings, "media_type"):
            render.image_settings.media_type = "IMAGE"
        render.image_settings.file_format = "PNG"
        render.filepath = path
        if "FINISHED" not in bpy.ops.render.render(scene=scene.name, write_still=True):
            raise RuntimeError("Blender 原生渲染失败")
        return dict(scene=original.name, viewport=[768, 768], yaw=yaw)
    finally:
        bpy.data.scenes.remove(scene)
        if camera:
            data = camera.data
            bpy.data.objects.remove(camera, do_unlink=True)
            bpy.data.cameras.remove(data)


def reset():
    # The add-on is loaded directly by Studio, not registered in user preferences.
    if "FINISHED" not in bpy.ops.wm.read_factory_settings(use_empty=True):
        raise RuntimeError("无法恢复 Blender 出厂状态")
    bpy.app.driver_namespace.clear()
    gc.collect()
    if (bpy.data.filepath or bpy.data.objects or bpy.data.meshes or bpy.data.materials
            or bpy.data.libraries or bpy.data.texts or bpy.data.cache_files or bpy.data.images
            or bpy.data.worlds or bpy.data.cameras or bpy.data.actions or bpy.data.sounds
            or bpy.data.node_groups or bpy.context.window_manager.operators or len(bpy.data.scenes) != 1):
        raise RuntimeError("Blender 重置后仍有场景数据")
    bpy.context.preferences.edit.use_global_undo = False
    bpy.context.preferences.filepaths.use_auto_save_temporary_files = False


def check_script(code):
    # Keep file lifecycle and persistent state out of the editing API. The
    # community MCP has already applied its full safe-mode validator.
    tree = ast.parse(code)
    reusable = True
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("bpy.ops"):
            raise ValueError("常驻编辑请使用完整 bpy.ops 路径")
        if isinstance(node, ast.Attribute):
            if node.attr in {"open_mainfile", "save_mainfile", "save_as_mainfile", "read_homefile",
                             "read_factory_settings", "recover_last_session", "recover_auto_save",
                             "save_userpref", "preferences", "read_factory_userpref"}:
                raise ValueError("常驻编辑请用 begin/save 管理文件。其他文件操作请使用单次派发")
            if node.attr in {"app", "types", "utils", "window_manager", "msgbus", "path", "props"}:
                reusable = False
            if not isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and node.value.id == "bpy":
                raise ValueError("禁止修改 bpy 模块")
        if isinstance(node, ast.ImportFrom) or isinstance(node, ast.Import) and any(
                alias.name != "bpy" for alias in node.names):
            reusable = False
    return reusable


def install(server, directory, open_copy):
    original = server.execute_command
    execute = server.execute_code
    pending = directory / "request.json"
    reusable = True
    reset()
    baseline = dict(vars(bpy))
    operators = dict(vars(bpy.ops))

    def apply(action, code, **args):
        nonlocal reusable
        if action == "begin":
            os.chdir(args["work"])
            if args["source"]:
                open_copy(args["source"], str(Path(args["work"]) / "working.blend"))
            return dict(version=bpy.app.version_string, scene=bpy.context.scene.name)
        if action == "reset":
            os.chdir(directory)
            if not reusable or baseline != vars(bpy) or operators != vars(bpy.ops):
                raise RuntimeError("脚本涉及进程级状态，无法保证清理完整")
            reset()
            return {}
        if action == "status":
            return dict(scene=bpy.context.scene.name)
        if action == "execute":
            try:
                reusable &= check_script(code)
            except (ValueError, SyntaxError) as exc:
                return dict(error=str(exc), rejected=True)
            declaration, _, body = code.partition("\n")
            if declaration != "STUDIO_INPUT = None":
                raise ValueError("缺少结构化输入声明")
            # The packet was decoded by json.loads. Only a literal built from
            # those plain values is substituted, never caller-supplied code.
            output = execute(f"STUDIO_INPUT = {args['data']!r}\n" + body)["result"]
            if len(output) > 16000:
                Path(args["result"]).write_text(output, encoding="utf8")
            return dict(output=output[:16000], characters=len(output))
        if action == "inspect":
            return inspect_scene(**args)
        if action == "save":
            result = bpy.ops.wm.save_as_mainfile(filepath=args["path"], copy=True, relative_remap=True)
            if "FINISHED" not in result:
                raise RuntimeError("无法另存 Blender 候选")
            return {}
        if action == "capture":
            return capture(**args)
        raise ValueError("未知操作")

    def dispatch(command):
        if command.get("type") in ("get_addon_info", "ping"):
            return original(command)
        code = command.get("params", {}).get("code", "")
        if command.get("type") != "execute_code" or not pending.exists():
            raise PermissionError("No pending Studio command")
        packet = json.loads(pending.read_text(encoding="utf8"))
        if packet.pop("digest") != hashlib.sha256(code.encode()).hexdigest():
            raise PermissionError("Invalid Studio command")
        pending.unlink()
        header, _, script = code.partition("\n")
        nonce = header.removeprefix("# studio ")
        try:
            result = apply(code=script, **packet)
            text = json.dumps(dict(result, nonce=nonce), allow_nan=False)
        except Exception as exc:
            text = json.dumps(dict(error=str(exc)[:1600], nonce=nonce))
        return {"status": "success", "result": {"result": text}}

    server.execute_command = dispatch
