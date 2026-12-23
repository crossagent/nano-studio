"""Remote text lifecycle exercised through a real local Streamable HTTP server."""
import asyncio
import base64
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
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
            env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
            subprocess.run(["git","init","-q"],cwd=project,env=env,check=True)
            manifest = dict(name="smoke", enabled=[])
            source = Path(__file__).resolve().parents[1] / "pipelines/video/pipeline.json"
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
                        self.assertIn("upload_chunk", spec["properties"])
                        self.assertNotIn("audio_chunk", spec["properties"])
                        self.assertFalse(spec["$defs"]["UploadChunk"]["additionalProperties"])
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
                    await rpc("validate", fail=True, decision="pass", note="missing checks", results={}, **ident)
                    ev = {**ident, "target_name":"review.md", "content":"Compared candidate and source bytes."}
                    await rpc("attach_evidence", **ev)
                    criteria = (await rpc("get", **ident))["criteria"]
                    validated = await rpc("validate",
                              decision="pass", note="checked", results={
                                  c["id"]: dict(outcome="pass", reason="fixture " + c["text"], evidence=["Evidence/review.md"])
                                  for c in criteria
                              }, **ident)
                    for fn, fields in [("register_source",src), ("stage_output",out), ("attach_evidence",ev)]:
                        await rpc(fn, fail=True, **fields)
                    await rpc("review", validation_id=validated["validation"]["id"], decision="approve", note="isolated fixture", **ident)
                    await rpc("publish", validation_id=validated["validation"]["id"], **ident)
                    self.assertEqual(subprocess.check_output(["git","show",f"studio-versions:Tasks/{ident['task_id']}/{a2['path']}"],cwd=project,env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}),revised.encode())

                    async def chunks(tool, payload, fields, dest, old=None):
                        digest = hashlib.sha256(payload).hexdigest()
                        def args(start, block):
                            return dict(**fields, content_base64=base64.b64encode(block).decode(),
                                        upload_chunk=dict(offset=start, total=len(payload), sha256=digest))
                        first = args(0, payload[:4])
                        end = args(4, payload[4:])
                        await rpc(tool, fail=True, **end)
                        part = await rpc(tool, **first)
                        self.assertEqual(part, dict(status="uploading", next_offset=4, total=len(payload)))
                        self.assertEqual(part, await rpc(tool, **first))
                        await rpc(tool, fail=True, **args(0, b"oops"))
                        self.assertEqual(dest.read_bytes() if dest.exists() else None, old)
                        done = await rpc(tool, **end)
                        self.assertEqual(done["sha256"], digest)
                        self.assertEqual(dest.read_bytes(), payload)
                        self.assertEqual((await rpc(tool, **end))["sha256"], digest)
                        return done

                    other = await rpc("create", target_id="outline", issue="chunked source test")
                    tid = other["id"]
                    folder = project / "Tasks" / tid
                    for tool, subdir in [("register_source", "Source"), ("attach_evidence", "Evidence"),
                                         ("stage_output", "Output/markdown_doc")]:
                        fields = dict(task_id=tid, target_name=name)
                        if tool == "stage_output":
                            fields["asset_kind"] = "markdown_doc"
                        await chunks(tool, text.encode(), fields, folder / subdir / name)
                    await rpc("register_source", fail=True, task_id=tid, target_name=name,
                              content_base64="YWJj", audio_chunk={})

                    # Larger than a single 4 MiB HTTP request after Base64.
                    report = b"review\n" * 500_000
                    expected = hashlib.sha256(report).hexdigest()
                    offset = 0
                    while offset < len(report):
                        block = report[offset:offset + 2 * 1024 * 1024]
                        receipt = await rpc("attach_evidence", task_id=tid, target_name="report.txt",
                                            content_base64=base64.b64encode(block).decode(),
                                            upload_chunk=dict(offset=offset, total=len(report), sha256=expected))
                        offset += len(block)
                        if offset < len(report):
                            self.assertEqual(receipt["next_offset"], offset)
                    self.assertEqual(receipt["sha256"], expected)
                    self.assertEqual((folder / receipt["path"]).read_bytes(), report)

                    git_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
                    subprocess.run(["git", "init", "-q"], cwd=project, env=git_env, check=True)
                    native = project / "Source" / name
                    native.parent.mkdir(exist_ok=True)
                    native.write_bytes(text.encode())
                    entry = await session.call_tool("studio_asset_register", dict(
                        project="smoke", asset_type_id="outline", file_id="demo", path="Source/" + name))
                    self.assertFalse(entry.isError, entry.content)
                    bound = await rpc("create", target_id="outline", issue="revise existing", asset_id="demo")
                    ref = dict(task_id=bound["id"], file_id="demo")
                    hint = (await rpc("get", task_id=bound["id"]))["readSource"]
                    self.assertEqual(hint, dict(tool="studio_task_read_source", arguments=dict(project="smoke", **ref)))
                    await rpc("read_source", fail=True, task_id=tid, file_id="demo")
                    await rpc("read_source", fail=True, task_id=bound["id"], file_id="different")
                    await rpc("register_source", fail=True, task_id=bound["id"], target_name=name, content=text)
                    meta = await rpc("read_source", **ref)
                    self.assertNotIn("content_base64", meta)
                    self.assertEqual(meta["sha256"], hashlib.sha256(text.encode()).hexdigest())
                    first = await rpc("read_source", **ref, offset=0)
                    self.assertEqual(base64.b64decode(first["content_base64"]), text.encode())
                    await rpc("read_source", fail=True, **ref, offset=1)
                    await rpc("update_source", fail=True, **ref, content=revised)
                    pin = dict(**ref, expected_sha256=meta["sha256"])
                    await rpc("update_source", fail=True, **pin, content=revised, target_name="other.md")
                    revised_source = ("# remote revision\n" + "a" * 270000).encode()
                    done = await chunks("update_source", revised_source, pin, native, text.encode())
                    self.assertTrue(done["changed"])
                    self.assertEqual(subprocess.check_output(["git","show",bound["gitCommit"]+":Source/"+name],cwd=project,env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}), text.encode())
                    self.assertFalse(list((project / "Tasks" / bound["id"] / "Source").iterdir()))
                    await rpc("update_source", fail=True, **pin, content="stale edit")
                    await rpc("read_source", fail=True, **pin, offset=4)
                    first = await rpc("read_source", **ref, offset=0)
                    last = await rpc("read_source", **ref, offset=first["next_offset"], expected_sha256=done["sha256"])
                    self.assertIsNone(last["next_offset"])
                    self.assertEqual(b"".join(base64.b64decode(x["content_base64"]) for x in (first, last)), revised_source)
                    record = next(t for t in json.loads((project / "project.json").read_text(encoding="utf8"))["tasks"]
                                  if t["id"] == bound["id"])
                    self.assertEqual(record["gitCommit"], bound["gitCommit"])
                    self.assertNotEqual(done["gitCommit"], bound["gitCommit"])
                    self.assertEqual(first["gitCommit"], done["gitCommit"])
                    final = await rpc("update_source", **ref, expected_sha256=done["sha256"], content=revised)
                    self.assertTrue(final["changed"])
                    self.assertEqual(native.read_bytes(), revised.encode())
                    await rpc("stage_output", **{**out, "task_id": bound["id"]})
                    await rpc("attach_evidence", **{**ev, "task_id": bound["id"]})
                    await rpc("validate", task_id=bound["id"], decision="pass", note="checked", results={
                        c["id"]: dict(outcome="pass", reason="fixture " + c["text"], evidence=["Evidence/review.md"])
                        for c in (await rpc("get", task_id=bound["id"]))["criteria"]
                    })
                    await rpc("update_source", fail=True, **ref, expected_sha256=final["sha256"], content="locked")
                    self.assertEqual(native.read_bytes(), revised.encode())
            finally:
                proc.terminate()
                proc.join(10)


if __name__ == "__main__":
    unittest.main()
