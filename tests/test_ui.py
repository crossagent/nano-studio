"""Run directly with Python, Node.js + Playwright and the MCP Apps Host fixture.

STUDIO_HOST_DIST points to the built official Host (index.html, sandbox.html).
PLAYWRIGHT_MODULE and CHROME_PATH optionally point to local installations.
Run python tests/test_ui.py from the project virtual environment.
Tested with Node.js 24, Playwright 1.57 and Chrome 159. The browser uses
a dedicated MCP subprocess and only temporary project roots.
"""
from pathlib import Path
import json
import multiprocessing
import os
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import time


def start_server(server, config, port, host_port, catalog_root=None):
    os.environ.update(STUDIO_CONFIG=str(config), STUDIO_MCP_PORT=str(port), MH_HOST_PORT=str(host_port))
    sys.path.insert(0, str(server.parent))
    if catalog_root is not None:
        from infrastructure.storage import catalog
        catalog.ROOT = catalog_root
    server = Path(__file__).with_name("v8_fixture.py")
    sys.argv = [str(server), "--http"]
    runpy.run_path(str(server), run_name="__main__")


def main():
    tests = Path(__file__).resolve().parent
    server = tests.parent / "mcp" / "server.py"
    host = Path(os.environ["STUDIO_HOST_DIST"]).resolve()
    with tempfile.TemporaryDirectory(prefix="studio-ui-") as td:
        root = Path(td).resolve()
        roots = []
        for folder, template in [("people", "metahuman"), ("films", "video")]:
            path = root / folder
            path.mkdir()
            roots.append(dict(path=str(path), default=template))
        fixture = root / "people" / "ui-fixture"
        fixture.mkdir()
        manifest = dict(name=fixture.name, description="Existing", pipeline="metahuman", enabled=[],
                        services={"preview_image_source": "local-image"})
        source = Path(__file__).resolve().parents[1] / "pipelines/metahuman/pipeline.json"
        manifest.update(pipeline=json.loads(source.read_text(encoding="utf8")), tasks=[], references=[], invalidations=[])
        (fixture / "project.json").write_text(json.dumps(manifest), encoding="utf8")
        (root / "people" / "no-manifest").mkdir()
        config = root / "config.json"
        config.write_text(json.dumps(dict(roots=roots, previewProviders={
            "local-text": {"renderer": "text", "slots": ["preview_markdown_source"]},
            "local-image": {"renderer": "image", "slots": ["preview_image_source"]},
        })), encoding="utf8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            with socket.socket() as host_socket:
                host_socket.bind(("127.0.0.1", 0))
                host_port = host_socket.getsockname()[1]
        catalog_root = None
        if os.getenv("STUDIO_REVIEW_ONLY"):
            catalog_root = root / "isolated-pipelines"
            shutil.copytree(server.parent.parent / "pipelines", catalog_root)
        process = multiprocessing.Process(target=start_server, args=(server, config, port, host_port, catalog_root))
        process.start()
        try:
            for _ in range(180):
                if not process.is_alive():
                    raise RuntimeError("Test MCP failed to start")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("Test MCP did not listen")
            # Keep Playwright's ephemeral profile and temp dir. Synthetic user homes
            # in the QA harness can make Chrome misidentify the default profile.
            browser_env = os.environ.copy()
            if os.name == "nt":
                for key in ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA"):
                    browser_env.pop(key, None)
            subprocess.run(["node", tests / "test_ui.mjs", str(port), root, host, str(host_port), sys.executable, server.parent],
                           check=True, timeout=240, env=browser_env)
        finally:
            process.terminate()
            process.join(10)


if __name__ == "__main__":
    main()
