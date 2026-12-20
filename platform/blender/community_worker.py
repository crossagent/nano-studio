"""Run the community add-on's command queue on the background Blender main thread."""
import importlib.util
from pathlib import Path
import socket
import sys
import threading
import time


def main():
    addon_path, ready = sys.argv[sys.argv.index("--") + 1:]
    spec = importlib.util.spec_from_file_location("studio_blender_addon", addon_path)
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
    # The add-on's GUI timer does not run in --background. Poll its same queue here.
    server = addon.BlenderMCPServer(host="127.0.0.1", port=0)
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
        while port_file.exists() and time.monotonic() < deadline:
            server._drain_command_queue()
            time.sleep(0.01)
        server.stop()


main()
