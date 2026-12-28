"""Optional editing operations on the current sparse checkout."""
from pathlib import Path

from working.actions import (Action, AddCube, Inspect, WriteText, CutlassInspect,
                             CutlassLook, CutlassEdit, CutlassImport, CutlassHistory)
from working.cutlass_editor import Cutlass, MEDIA_EXT, verify
from working.cutlass_fcpxml import convert
from working.editor import Blender


def editor_for(config, req, root: Path):
    if req.ability == "modeling" and config.blender:
        if not req.source.file.lower().endswith(".blend") or any(
                o.key() != req.source.key() and not o.file.lower().endswith(".obj") for o in req.outputs):
            raise ValueError("Blender requires .blend source and .obj exports")
        return Blender(Path(config.blender), root)
    if req.ability == "video_editing":
        if any(x.file.lower().endswith(".draft") for x in [req.source, *req.inputs, *req.outputs]):
            raise ValueError("Legacy .draft is not executable")
        if config.cutlass:
            if (not req.source.file.lower().endswith(".cutlass")
                    or any(o.key() != req.source.key() and not o.file.lower().endswith((".mp4", ".fcpxml"))
                           for o in req.outputs)
                    or any(x.key() != req.source.key() and Path(x.file).suffix.lower() not in MEDIA_EXT
                           for x in req.inputs)):
                raise ValueError("Invalid Cutlass source, pinned media or export format")
            verify(Path(config.cutlass))
            return Cutlass(Path(config.cutlass), root)
    return None


def export(editor, source: bytes, name: str):
    if isinstance(editor, Cutlass) and name.lower().endswith(".fcpxml"):
        editor.assert_saved()
        return convert(source)
    return editor.serialize("export")


def edit(draft, action: Action):
    editor = draft.editor
    if isinstance(action, Inspect):
        if isinstance(editor, Cutlass):
            return dict(files=[editor.inspect()])
        if editor:
            return dict(files=[editor.request("inspect")])
        return dict(files=[draft.inspect_source()])
    if draft.proofs:
        raise ValueError("Exported attempt is frozen")
    if isinstance(action, WriteText) and draft.request.ability == "writing":
        if any(not x.file.lower().endswith((".txt", ".md", ".json", ".py"))
               for x in [draft.request.source, *draft.request.outputs]):
            raise ValueError("write_text requires text source and text exports")
        data = action.text.encode("utf8")
        draft.replace(draft.source_path, data)
        for path in draft.outputs.values():
            draft.replace(path, data)
        draft.revision += 1
        draft.dirty = True
        return {}
    if isinstance(action, AddCube) and isinstance(editor, Blender):
        draft.revision += 1
        draft.dirty = True
        editor.request(**action.model_dump())
        return {}
    if not isinstance(editor, Cutlass) or isinstance(action, (WriteText, AddCube)):
        raise ValueError("Action incompatible with this ability or editor")
    if isinstance(action, CutlassInspect):
        return editor.inspect(action.query)
    if isinstance(action, CutlassLook):
        return dict(timeUs=action.time_us, image=editor.look(action.time_us))
    if isinstance(action, CutlassEdit) and action.dry_run:
        return dict(result=editor.edit(action.requests, dry=True))
    if isinstance(action, CutlassImport):
        source = action.source
        if source not in draft.request.inputs or source.key() == draft.request.source.key():
            raise ValueError("Import requires an independently pinned media input")
        data = draft.read(source)
    # Even a lost response can follow a native mutation.
    draft.revision += 1
    draft.dirty = True
    if isinstance(action, CutlassEdit):
        editor.edit(action.requests)
    elif isinstance(action, CutlassImport):
        editor.import_media(action.material_id, Path(source.file).suffix.lower(), data, action.media_type)
    elif isinstance(action, CutlassHistory):
        editor.history(action.direction)
    else:
        raise ValueError("Action incompatible with Cutlass")
    return {}
