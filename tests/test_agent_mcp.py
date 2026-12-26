"""Real MCP + independent local fixture Harness; no live service or paid models."""
from contextlib import AsyncExitStack
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_split_mcp import Remote, ROOT, b64, git, sync
from work_evidence import keep


class AgentMCP(unittest.IsolatedAsyncioTestCase):
    async def test_independent_handoff(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        peer = root/"harness"
        peer.mkdir()
        api = peer/"repo"
        read = root/"review-repo"
        for repo in (api,read):
            repo.mkdir()
            git(repo,"init","-q")
        keys = {n:Ed25519PrivateKey.generate() for n in ("fixture-worker","validator")}
        public = {n:b64(k.public_key().public_bytes_raw()) for n,k in keys.items()}
        (peer/"worker.key").write_bytes(keys["fixture-worker"].private_bytes_raw())
        bridge_token = secrets.token_hex(32)
        env = {k:v for k,v in os.environ.items() if k.upper() in (
            "PATH","PATHEXT","WINDIR","SYSTEMROOT","TEMP","TMP","SYSTEMDRIVE","COMSPEC","LANG")}
        env["FIXTURE_BRIDGE_TOKEN"] = bridge_token
        executable = sys.executable
        if os.name == "nt":
            env["__PYVENV_LAUNCHER__"] = executable
            executable = sys._base_executable
        def launch(port):
            proc = subprocess.Popen([executable,"-B",str(ROOT/"tests/local_text_harness.py"),str(peer),str(port)],
                                    cwd=peer, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW",0))
            def stop():
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(10)
            self.addCleanup(stop)
            return proc, stop
        proc, stop_worker = launch(0)
        for _ in range(300):
            if (peer/"port").is_file() and (peer/"port").stat().st_size:
                break
            self.assertIsNone(proc.poll())
            await asyncio.sleep(.05)
        port = int((peer/"port").read_text())
        planner = Remote(root/"plan", dict(role="planning",database=str(root/"plan.db"),repositories=["assets"],
            providers={n:dict(publicKey=public[n],modes=[m]) for n,m in
                       (("fixture-worker","work"),("validator","validation"))}))
        # The bridge does not own the worker's Git replica, workspace, private key or model.
        relay = root/"relay-repo"
        relay.mkdir()
        git(relay,"init","-q")
        service = Remote(root/"service",dict(role="working_agent",agent="fixture-worker",repositories={"assets":str(relay)},
            harness=dict(port=port,
                publicKey=public["fixture-worker"],abilities={"writing":2})))
        service.harness_token = bridge_token
        validator = Remote(root/"validation",dict(role="working_agent",agent="validator",root=str(root/"reader"),
            repositories={"assets":str(read)},abilities={"writing":2},readOnly=True),keys["validator"])
        for r in (planner,service,validator):
            self.addCleanup(r.stop)
        await asyncio.gather(*(r.start() for r in (planner,service,validator)))
        async with AsyncExitStack() as stack:
            for r in (planner,service,validator):
                await r.connect(stack)
            self.assertEqual({t.name for t in (await service.client.list_tools()).tools},
                {"agent_"+n for n in ("describe","accept","status","cancel","deliver")})
            board = await service.call("agent_describe",ability="writing")
            self.assertNotIn("workModes",board)
            self.assertIsNone(board["available"])
            self.assertNotIn("workModes",await validator.call("agent_describe"))
            src,out = [dict(repository="assets",file=f) for f in ("Source/note.txt","Exports/note.txt")]
            need = dict(file=[],ability="writing",abilityLevel=2)
            cp = dict(id="write",goal="Write a field note",criteria=["Readable text"],
                      executionRequirement=need,validationRequirement=dict(need,file=[out]),outputs=[src,out],human=False)
            await planner.call("pipeline_create",pipeline="demo",plan=dict(checkpoints=[cp]))
            await planner.call("project_start",project="run",pipeline="demo",goal="test",repositories=["assets"])
            task = await planner.call("task_create",project="run",checkpoint="write",version=1,inputs=[],prerequisites={})
            target = dict(project="run",task=task["id"])
            req = await planner.call("task_request",**target,mode="work")
            summary = "Keep it short."
            async def start(request, deny=False):
                return await service.call("agent_accept",request=request,summary=summary,deny=deny)
            async def wait(request):
                for _ in range(50):
                    res = await service.call("agent_status",request=request)
                    if res["status"] not in ("queued","running"):
                        return res
                    await asyncio.sleep(.1)
                self.fail("Harness did not finish")
            await start(dict(req,outputs=[src,dict(out,repository="unbound")]),True)
            await start(dict(req,outputs=[src,dict(out,file="credentials.json")]),True)
            await start(dict(req,file=[dict(src,version="latest")],outputs=[out]),True)
            holding = dict(req,attempt="hold",goal="fixture:hold")
            first = await start(holding)
            self.assertEqual(first["job"],(await service.call("agent_accept",request=holding,
                caller=dict(agent="sdk-test-driver",session="not-forwarded"),summary=summary))["job"])
            await service.call("agent_accept",request=holding,summary="different",deny=True)
            await start(dict(holding,goal="changed"),True)
            await start(req,True)
            for _ in range(30):
                if (await service.call("agent_status",request=holding))["status"] == "running":
                    break
                await asyncio.sleep(.05)
            else:
                self.fail("Harness never acquired its own workspace")
            self.assertIn((await service.call("agent_cancel",request=holding))["status"],("running","cancelled"))
            self.assertEqual((await wait(holding))["status"],"cancelled")
            self.assertEqual((await start(holding))["status"],"cancelled")
            bad = dict(req,attempt="fail",goal="fixture:fail")
            await start(bad)
            self.assertEqual((await wait(bad))["status"],"failed")
            empty = dict(req, attempt="exit-zero", goal="fixture:exit-zero")
            await start(empty)
            for _ in range(50):
                raw = await service.client.call_tool("agent_status", {"request":empty})
                if raw.isError:
                    self.assertIn("exactly the declared exports",raw.content[0].text)
                    break
                await asyncio.sleep(.05)
            else:
                self.fail("CLI exit zero without a frozen delivery was accepted")
            await planner.call("task_submit",**target,proofs=[],deny=True)
            started = await start(req)
            self.assertEqual(started["status"],"acceptance_unknown")
            done = await wait(req)
            self.assertEqual(started["job"],done["job"])
            self.assertEqual((peer/"test-start-count").read_text(),"1")

            self.assertEqual(done["status"],"succeeded")
            self.assertEqual(done["agent"],"fixture-worker")
            self.assertNotIn("workMode",done)
            self.assertEqual(done["proofs"],(await start(req))["proofs"])
            delivery = await service.call("agent_deliver",request=req)
            self.assertEqual(delivery["proofs"],done["proofs"])
            self.assertNotIn("instance",started)
            self.assertEqual(done["proofs"][0]["provider"],"fixture-worker")
            proof, = done["proofs"]
            version = proof["output"]["ref"]["version"]
            data = subprocess.check_output(["git","-C",str(api),"show",version+":"+out["file"]])
            self.assertEqual(data,b"Write a field note\nKeep it short.\n")
            self.assertEqual(subprocess.run(["git","-C",str(relay),"show-ref","--verify","--quiet",
                                             "refs/heads/studio-deliveries"]).returncode, 1)
            await planner.call("task_submit",**target,proofs=delivery["proofs"])
            sync(api,read)
            req_v = await planner.call("task_request",**target,mode="validation")
            lease = await validator.call("agent_accept",request=req_v)
            checked = await validator.call("agent_call",instance=lease["instance"],revision=0,action=dict(kind="inspect"))
            verified = await validator.call("agent_deliver",request=req_v,instance=lease["instance"],revision=0)
            self.assertEqual(verified["receipt"],checked["receipt"])
            reviewed = await planner.call("task_review",**target,receipt=verified["receipt"],
                decisions=[dict(criterion="Readable text",passed=True,reason="read frozen export in independent replica")])
            self.assertEqual(reviewed["state"],"approved")
            stop_worker()
            await service.call("agent_status",request=req,deny=True)
            (peer/"port").unlink()
            launch(port)
            for _ in range(300):
                if (peer/"port").exists():
                    break
                await asyncio.sleep(.05)
            self.assertEqual((await wait(req))["proofs"],done["proofs"])
            keep("harness",api,data,req,proof,checked["receipt"],dict(task=reviewed,publicKeys=public,job=done["job"]))
            print(json.dumps(dict(testHarness="local deterministic text; not Muse",job=done["job"],
                source=proof["source"],exported=proof["output"],state=reviewed["state"],pid=proc.pid)),flush=True)


if __name__ == "__main__":
    unittest.main()
