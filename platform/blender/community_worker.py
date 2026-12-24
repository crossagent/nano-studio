"""Run the community add-on's command queue on the background Blender main thread."""
import filecmp
import importlib.util
from pathlib import Path
import socket
import sys
import threading
import time


def open_copy(source, working):
    import bpy
    # Open from the original location so Blender can resolve relative links. Redirect
    # ordinary saves to a private file before exposing the worker to any commands.
    if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=source, load_ui=False, use_scripts=False):
        raise RuntimeError("Blender could not open the selected file")
    if not filecmp.cmp(source, working, shallow=False):
        raise RuntimeError("Blender source changed after checkout")
    # The untouched file is already recoverable via Git.
    prefs = bpy.context.preferences.filepaths
    backups = prefs.save_version
    try:
        prefs.save_version = 0
        if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=working, relative_remap=True):
            raise RuntimeError("Blender could not create a task copy")
    finally:
        prefs.save_version = backups


def main():
    addon_path, ready, *document = sys.argv[sys.argv.index("--") + 1:]
    resident = document == ["--resident"]
    if document and not resident:
        open_copy(*document)
    spec = importlib.util.spec_from_file_location("studio_blender_addon", addon_path)
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
    # The add-on's GUI timer does not run in --background. Poll its same queue here.
    server = addon.BlenderMCPServer(host="127.0.0.1", port=0)
    if resident:
        import runpy

        module = runpy.run_path(str(Path(__file__).with_name("scene_session.py")))
        module["install"](server, Path(ready).parent, open_copy)
    with socket.socket() as listener:
        listener.bind((server.host, 0))
        listener.listen(1)
        server.socket = listener
        server.running = True
        threading.Thread(target=server._server_loop, args=(listener,), daemon=True).start()
        port_file = Path(ready)
        tmp = port_file.with_suffix(".tmp")
        tmp.write_text(str(listener.getsockname()[1]), encoding="ascii")
        tmp.replace(port_file)
        deadline = time.monotonic() + 225
        while True:
            try:
                heartbeat = port_file.stat().st_mtime
            except FileNotFoundError:
                break
            if (resident and time.time() - heartbeat > 225) or (not resident and time.monotonic() >= deadline):
                break  # Studio stopped heartbeating or the single-call deadline expired.
            server._drain_command_queue()
            time.sleep(0.01)
        server.stop()


main()
