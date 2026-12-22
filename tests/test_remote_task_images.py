"""Remote text lifecycle exercised through a real local Streamable HTTP server."""
import asyncio
import base64
from io import BytesIO
from PIL import Image
import hashlib
import subprocess
import sys
import os
import json
import multiprocessing
from pathlib import Path
import socket
import tempfile
import unittest

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_ui import start_server


class RemoteImageTest(unittest.IsolatedAsyncioTestCase):
    async def test_character_remote_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "films" / "smoke"
            project.mkdir(parents=True)
            env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
            subprocess.run(["git","init","-q"],cwd=project,env=env,check=True)
            manifest = dict(name="smoke", enabled=[], services={"preview_image_source":"local-image"})
            source = Path(__file__).resolve().parents[1] / "pipelines/metahuman/pipeline.json"
            manifest.update(pipeline=json.loads(source.read_text(encoding="utf8")), tasks=[], references=[], invalidations=[])
            (project / "project.json").write_text(json.dumps(manifest), encoding="utf8")
            cfg = root / "config.json"
            cfg.write_text(json.dumps(dict(roots=[dict(path=str(project.parent), default="metahuman")],
                                           previewProviders={"local-image":dict(renderer="image", slots=["preview_image_source"])},
                                           review_policy={"default": "auto"})), encoding="utf8")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            server = Path(__file__).resolve().parents[1] / "mcp" / "server.py"
            proc = multiprocessing.get_context("spawn").Process(target=start_server, args=(server, cfg, port, 0))
            proc.start()
            try:
                for _ in range(300):
                    self.assertTrue(proc.is_alive())
                    try:
                        _, writer = await asyncio.open_connection("127.0.0.1", port)
                    except OSError:
                        await asyncio.sleep(.05)
                        continue
                    writer.close()
                    await writer.wait_closed()
                    break
                else:
                    self.fail("HTTP server did not start")
                url = f"http://127.0.0.1:{port}/mcp"
                async with streamable_http_client(url) as (rd, wr, _), ClientSession(rd, wr) as session:
                    await session.initialize()

                    async def rpc(tool, *, fail=False, **args):
                        result = await session.call_tool("studio_task_" + tool, {"project": "smoke", **args})
                        self.assertEqual(bool(result.isError), fail, (tool,str(result.content)[:500]))
                        return None if fail else json.loads(result.content[0].text)

                    def make(format, color):
                        f = BytesIO()
                        Image.new("RGB",(12,4),color).save(f,format=format)
                        return f.getvalue()

                    a = make("PNG","red")
                    b = make("JPEG","blue")
                    c = make("WEBP","green")
                    enc = lambda v: base64.b64encode(v).decode("ascii")
                    task = await rpc("create",target_id="views",issue="isolated reference drawing")
                    ident = {"task_id":task["id"]}
                    wd = project / "Tasks" / task["id"]
                    args = {**ident,"target_name":"Turnaround.png","content_base64":enc(a)}
                    for change in ({"target_name":"../front.png"}, {"target_name":"front.mp4"},
                                   {"content":"text"}, {"content_base64":"data:image/png;base64,"+enc(a)},
                                   {"content_base64":enc(b)}, {"content_base64":enc(a[:25])},
                                   {"content_base64":"A"*3_900_000}):
                        await rpc("register_source",fail=True,**{**args,**change})
                    self.assertFalse(list((wd/"Source").iterdir()))
                    first = await rpc("register_source",**args)
                    self.assertEqual(first["sha256"],hashlib.sha256(a).hexdigest())
                    self.assertEqual((wd/first["path"]).read_bytes(),a)
                    self.assertEqual(await rpc("register_source",**args),first)
                    await rpc("register_source",fail=True,**{**args,"content_base64":enc(make("PNG","black"))})
                    await rpc("stage_output",fail=True,asset_kind="markdown_doc",**args)
                    sheet = await rpc("stage_output", asset_kind="turnaround_sheet", **args)
                    self.assertEqual((wd/sheet["path"]).read_bytes(), a)
                    await rpc("stage_output", fail=True, asset_kind="turnaround_sheet",
                              **{**args,"target_name":"extra.png","content_base64":enc(make("PNG","blue"))})
                    await rpc("attach_evidence",**{**args,"target_name":"checks.webp","content_base64":enc(c)})
                    frame = await session.call_tool("studio_editable_preview",{
                        "project":"smoke", **ident, "checkpoint_id":"likeness", "view_id":"turnaround_overlay"})
                    self.assertFalse(frame.isError, frame.content)
                    await rpc("register_source",**{**args,"target_name":"Bald.png"})
                    for name in ("Turnaround.png","Bald.png"):
                        await rpc("attach_evidence",**{**args,"target_name":name})
                    bald = await session.call_tool("studio_editable_preview",{
                        "project":"smoke", **ident, "checkpoint_id":"likeness", "view_id":"bald_sheet"})
                    self.assertFalse(bald.isError, bald.content)
                    subprocess.run([sys.executable, Path(__file__).with_name("review_fixture.py"), "smoke", ident["task_id"]],
                                   env={**os.environ,"STUDIO_CONFIG":str(cfg)},check=True)
                    await rpc("validate", **ident, decision="pass", note="checked", results={
                        c["id"]: dict(outcome="pass", reason="fixture " + c["text"], evidence=["Evidence/checks.webp"])
                        for c in (await rpc("get", **ident))["criteria"] if c.get("reviewer") != "human"
                    })
                    await rpc("stage_output",fail=True,asset_kind="turnaround_sheet",**args)
                    preview = await session.call_tool("studio_artifact_preview",{"project":"smoke",**ident,"path":sheet["path"]})
                    self.assertFalse(preview.isError,preview.content)
                    self.assertIn(enc(a),preview.content[0].text)
            finally:
                proc.terminate()
                proc.join(10)


if __name__ == "__main__":
    unittest.main()
