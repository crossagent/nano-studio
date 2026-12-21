"""Remote text lifecycle exercised through a real local Streamable HTTP server."""
import asyncio
import hashlib
import json
import multiprocessing
from pathlib import Path
import socket
import tempfile
import unittest

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_ui import start_server


class RemoteTextTest(unittest.IsolatedAsyncioTestCase):
    async def test_outline_remote_producer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "films" / "smoke"
            project.mkdir(parents=True)
            manifest = dict(name="smoke", enabled=[])
            source = Path(__file__).resolve().parents[1] / "pipelines/video.json"
            manifest.update(pipeline=json.loads(source.read_text(encoding="utf8")), tasks=[], references=[], invalidations=[])
            (project / "project.json").write_text(json.dumps(manifest), encoding="utf8")
            cfg = root / "config.json"
            cfg.write_text(json.dumps(dict(roots=[dict(path=str(project.parent), default="video")],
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

                    tools = {t.name:t.inputSchema for t in (await session.list_tools()).tools}
                    for tool in ("register_source", "stage_output", "attach_evidence"):
                        spec = tools["studio_task_" + tool]
                        self.assertIn("content", spec["properties"])
                        self.assertNotIn("source_path", spec.get("required", []))
                    task = await rpc("create", target_id="outline", issue="remote outline test")
                    ident = {"task_id":task["id"]}
                    name = "outline.md"
                    text = "# \u7b2c\u4e00\u5e55\r\n\u98ce\u66b4\u2192\u4fe1\u6807\n"
                    src = {**ident, "target_name":name, "content":text}
                    a = await rpc("register_source", **src)
                    self.assertEqual(a["sha256"], hashlib.sha256(text.encode()).hexdigest())
                    self.assertEqual(a["size"], len(text.encode()))
                    self.assertEqual(a["path"], "Source/" + name)
                    work = project / "Tasks" / task["id"]
                    self.assertEqual((work / a["path"]).read_bytes(), text.encode())
                    before=(project/"project.json").read_bytes(),(project/"project.json").stat().st_mtime_ns
                    self.assertEqual((await rpc("register_source", **src))["sha256"], a["sha256"])
                    self.assertEqual(before,((project/"project.json").read_bytes(),(project/"project.json").stat().st_mtime_ns))
                    for change in ({"target_name":"../outside.md"}, {"target_name":"D:escape.md"},
                                   {"target_name":"outline.md:other.txt"}, {"target_name":"CON.txt"},
                                   {"target_name":".hidden.md"}, {"target_name":"fake.png"},
                                   {"target_name":""}, {"content":"\u7f16"*87382}, {"content":"bad\x00body"},
                                   {"content":"changed"}, {"content":"changed","expected_sha256":"a"*64},
                                   {"source_path":str(work / a["path"])}, {"content":None}):
                        await rpc("register_source", fail=True, **{**src, **change})
                    self.assertEqual((work / a["path"]).read_bytes(),text.encode())
                    revised = text + "\u843d\u5e55\n"
                    a2 = await rpc("register_source", **{**src,"content":revised,"expected_sha256":a["sha256"]})
                    self.assertNotEqual(a2["sha256"],a["sha256"])
                    out = {**ident, "target_name":name, "content":revised, "asset_kind":"markdown_doc"}
                    await rpc("stage_output", fail=True, **{**out,"asset_kind":"image_single"})
                    await rpc("stage_output", fail=True, **{**out,"asset_kind":"../Evidence"})
                    b = await rpc("stage_output", **out)
                    self.assertEqual(b["path"],"Output/markdown_doc/" + name)
                    self.assertEqual((work / b["path"]).read_bytes(), revised.encode())
                    await rpc("submit", fail=True,  **ident)  # Separate evidence is still mandatory.
                    ev = {**ident, "target_name":"review.md", "content":"Compared candidate and source bytes."}
                    await rpc("attach_evidence", **ev)
                    submission = (await rpc("submit",  **ident))["submission"]
                    await rpc("validate",  submission_id=submission["id"],
                              decision="pass", note="checked", results={
                                  c["id"]: dict(outcome="pass", reason="fixture " + c["text"], evidence=["Evidence/review.md"])
                                  for c in submission["criteria"]
                              }, **ident)
                    for fn, fields in [("register_source",src), ("stage_output",out), ("attach_evidence",ev)]:
                        await rpc(fn, fail=True, **fields)
                    await rpc("review",  decision="approve", note="isolated fixture", **ident)
                    await rpc("publish",  **ident)
                    self.assertEqual((project / "Objects" / a2["sha256"]).read_bytes(),revised.encode())
            finally:
                proc.terminate()
                proc.join(10)


if __name__ == "__main__":
    unittest.main()
