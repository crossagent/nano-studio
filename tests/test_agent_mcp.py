"""Real MCP + independent local fixture Harness; no live service or paid models."""
from contextlib import AsyncExitStack
import asyncio
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_split_mcp import Remote, ROOT, accept_task, assert_threads, b64, git, sync
sys.path.insert(0, str(ROOT/"mcp"))
from exchange import AgentAttestation, WorkRequest
from work_evidence import keep
from pg_fixture import isolated_dsn


class AgentMCP(unittest.IsolatedAsyncioTestCase):
    async def test_independent_handoff(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        peer = root/"harness"
        peer.mkdir()
        api = peer/"repo"
        review_peer = root/"review-harness"
        review_peer.mkdir()
        read = review_peer/"repo"
        for repo in (api,read):
            repo.mkdir()
            git(repo,"init","-q")
        discussion = dict(harness="fixture-im",scope="conversation",session="original-requirements")
        scheduler = dict(harness="fixture-dot",scope="workspace",session="scheduler-session")
        codex_thread = dict(harness="fixture-codex",scope="workspace",session="mixed-scheduler")
        # The source conversations are private and absent from both receivers.
        library = [dict(context=discussion,content="PRIVATE_SOURCE_CHAT_CANARY"),
                   dict(context=scheduler,content="PRIVATE_SCHEDULER_CHAT_CANARY"),
                   dict(context=codex_thread,content="PRIVATE_CODEX_CHAT_CANARY")]
        work_context="Keep it short. Write one field note for the survey; do not copy these instructions."
        review_context="Inspect the frozen note. Confirm the exported text satisfies each stated criterion."
        sha=lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
        keys = {n:Ed25519PrivateKey.generate() for n in ("fixture-worker","validator","work-agent","review-agent","local-maker")}
        public = {n:b64(k.public_key().public_bytes_raw()) for n,k in keys.items()}
        (peer/"worker.key").write_bytes(keys["fixture-worker"].private_bytes_raw())
        (peer/"actor.key").write_bytes(keys["work-agent"].private_bytes_raw())
        (review_peer/"worker.key").write_bytes(keys["validator"].private_bytes_raw())
        (review_peer/"actor.key").write_bytes(keys["review-agent"].private_bytes_raw())
        bridge_token = secrets.token_hex(32)
        env = {k:v for k,v in os.environ.items() if k.upper() in (
            "PATH","PATHEXT","WINDIR","SYSTEMROOT","TEMP","TMP","SYSTEMDRIVE","COMSPEC","LANG")}
        env["FIXTURE_BRIDGE_TOKEN"] = bridge_token
        executable = sys.executable
        if os.name == "nt":
            env["__PYVENV_LAUNCHER__"] = executable
            executable = sys._base_executable
        def launch(port, folder=peer, mode="work"):
            proc = subprocess.Popen([executable,"-B",str(ROOT/"tests/local_text_harness.py"),str(folder),str(port),mode],
                                    cwd=folder, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW",0))
            def stop():
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(10)
            self.addCleanup(stop)
            return proc, stop
        proc, stop_worker = launch(0)
        review_proc, _ = launch(0, review_peer, "validation")
        for _ in range(300):
            if all((p/"port").is_file() and (p/"port").stat().st_size for p in (peer,review_peer)):
                break
            self.assertIsNone(proc.poll())
            self.assertIsNone(review_proc.poll())
            await asyncio.sleep(.05)
        port = int((peer/"port").read_text())
        planner = Remote(root/"plan", dict(role="planning",databaseBackend="postgres",repositories=["assets"],
            providers={n:dict(publicKey=public[n],modes=[m]) for n,m in
                       (("fixture-worker","work"),("validator","validation"),("local-maker","work"))},
            attestors={n:dict(publicKey=public[n],modes=[m],harness="fixture-codex",scope=n) for n,m in
                       (("work-agent","work"),("review-agent","validation"))}))
        planner.dsn = self.enterContext(isolated_dsn())
        # The bridge does not own the worker's Git replica, workspace, private key or model.
        relay = root/"relay-repo"
        relay.mkdir()
        git(relay,"init","-q")
        service = Remote(root/"service",dict(role="working_agent",agent="work-agent",repositories={"assets":str(relay)},
            harness=dict(port=port,
                publicKey=public["work-agent"],abilities={"writing":2},
                evidencePublicKeys={"fixture-worker":public["fixture-worker"]})))
        service.harness_token = bridge_token
        validator = Remote(root/"validation",dict(role="working_agent",agent="review-agent",
            repositories={"assets":str(relay)}, harness=dict(port=int((review_peer/"port").read_text()),
                publicKey=public["review-agent"], abilities={"writing":2}, modes=["validation"],
                evidencePublicKeys={"validator":public["validator"]})))
        validator.harness_token = bridge_token
        maker_repo = root/"maker-repo"
        maker_repo.mkdir()
        git(maker_repo,"init","-q")
        maker = Remote(root/"maker",dict(role="working_agent",agent="local-maker",readOnly=False,
            root=str(root/"maker-editor"),abilities={"writing":2},repositories={"assets":str(maker_repo)}),
            keys["local-maker"])
        for r in (planner,service,validator,maker):
            self.addCleanup(r.stop)
        await asyncio.gather(*(r.start() for r in (planner,service,validator,maker)))
        async with AsyncExitStack() as stack:
            for r in (planner,service,validator,maker):
                await r.connect(stack)
            self.assertEqual({t.name for t in (await service.client.list_tools()).tools},
                {"agent_"+n for n in ("describe","accept","status","cancel","deliver")})
            board = await service.call("agent_describe",ability="writing")
            self.assertNotIn("workModes",board)
            self.assertIsNone(board["available"])
            self.assertNotIn("workModes",await validator.call("agent_describe"))
            src,out = [dict(repository="assets",file=f) for f in ("Source/note.txt","Exports/note.txt")]
            need = dict(ability="writing",abilityLevel=2)
            cp = dict(id="write",goal="Write a field note",
                      executionRequirement=dict(need,criteria=["Draft in chronological order"]),
                      validationRequirement=dict(need,criteria=["Readable text"]),outputs=[dict(slot="text",purpose="Note")],human=False)
            await planner.call("project_start",project="run",goal="test",repositories=["assets"])
            assert_threads(self, await planner.call("project_get",project="run"), [], activity=None)
            for activity in ("production","research"):
                await planner.call("activity_create",project="run",activity=activity,purpose=activity+" purpose")
                await planner.call("activity_add_thread",project="run",activity=activity,thread=discussion)
            await planner.call("activity_add_thread",project="run",activity="research",thread=codex_thread)
            parallel = {"research": [(discussion,["discussion"]), (codex_thread,["discussion"])]}
            assert_threads(self, await planner.call("project_get",project="run"),
                           [(discussion, ["discussion"])],other=parallel)
            await planner.call("plan_start",project="run",activity="production",planId="notes",plan=dict(checkpoints=[cp]))
            auth = dict(work="work-agent",validation="review-agent")
            args = dict(project="run",planId="notes",checkpoint="write",version=1,
                        files=dict(source=src,outputs={"text":out}),prerequisites={})
            await planner.call("task_create",**args,external=dict(auth,work="review-agent"),deny=True)
            initial = [(discussion, ["discussion"])]
            task = await planner.call("task_create",**args,external=auth)
            assert_threads(self, await planner.call("project_get",project="run"), initial,other=parallel)
            target = dict(project="run",task=task["id"])
            req = await planner.call("task_request",**target,mode="work",caller=scheduler)
            selected = [discussion]
            # Threads are selected within the task's explicit Activity; a valid
            # reference from another Activity cannot substitute for membership.
            await planner.call("task_prepare_handoff",**target,mode="work",contextDigest=sha(work_context),activity="research",
                               threads=[discussion],deny=True)
            await planner.call("task_prepare_handoff",**target,mode="work",contextDigest=sha(work_context),activity="production",
                               threads=[codex_thread],deny=True)
            await planner.call("task_prepare_handoff",**target,mode="work",contextDigest=sha(work_context),threads=selected,deny=True)
            prepared = await planner.call("task_prepare_handoff",**target,mode="work",contextDigest=sha(work_context),activity="production",threads=selected)
            self.assertEqual(req["criteria"],["Draft in chronological order"])
            self.assertNotIn("Readable text",json.dumps(prepared))
            self.assertEqual(prepared, dict(request=req,handoff=dict(requestDigest=WorkRequest.model_validate(req).digest(),contextDigest=sha(work_context),threads=selected)))
            self.assertEqual(await planner.call("task_prepare_handoff",**target,mode="work",contextDigest=sha(work_context),activity="production",threads=selected),prepared)
            await planner.call("task_prepare_handoff",**target,mode="work",contextDigest=sha(work_context),activity="production",threads=[],deny=True)
            handoff = prepared["handoff"]
            await planner.call("task_prepare_handoff",**target,mode="work",activity="production",context=work_context,deny=True)
            await planner.call("task_prepare_handoff",**target,mode="work",activity="production",contextDigest="f"*64,threads=selected,deny=True)
            async def start(request, deny=False):
                # Extra transport-only attempts below have their own, synthetic binding.
                binding=dict(handoff,requestDigest=WorkRequest.model_validate(request).digest())
                return await service.call("agent_accept",request=request,handoff=binding,context=work_context,deny=deny)
            async def wait(request, endpoint=service):
                for _ in range(50):
                    res = await endpoint.call("agent_status",request=request)
                    if res["status"] not in ("queued","running"):
                        return res
                    await asyncio.sleep(.1)
                self.fail("Harness did not finish")
            await start(dict(req,outputs=[src,dict(out,repository="unbound")]),True)
            await start(dict(req,outputs=[src,dict(out,file="credentials.json")]),True)
            await start(dict(req,file=[dict(src,version="latest")],outputs=[out]),True)
            await service.call("agent_accept",request=req,deny=True)
            await service.call("agent_accept",request=req,summary="not a substitute",deny=True)
            await service.call("agent_accept",request=req,handoff=handoff,deny=True)
            await service.call("agent_accept",request=req,handoff=handoff,context="changed",deny=True)
            await service.call("agent_accept",request=dict(req,criteria=["Changed"]),handoff=handoff,context=work_context,deny=True)
            await service.call("agent_status",request=req,deny=True)
            for folder in (peer,review_peer):
                self.assertFalse((folder/"threads.json").exists())
            self.assertFalse((peer/"test-start-count").exists())
            holding = dict(req,attempt="hold",goal="fixture:hold")
            first = await start(holding)
            self.assertEqual(first["job"],(await start(holding))["job"])
            await service.call("agent_accept",request=holding,handoff=dict(handoff,requestDigest=WorkRequest.model_validate(holding).digest(),threads=[]),context=work_context,deny=True)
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
            self.assertEqual(done["agent"],"work-agent")
            self.assertNotIn("workMode",done)
            self.assertEqual(done["proofs"],(await start(req))["proofs"])
            delivery = await service.call("agent_deliver",request=req)
            self.assertEqual(delivery["proofs"],done["proofs"])
            self.assertNotIn("instance",started)
            self.assertEqual(done["proofs"][0]["provider"],"fixture-worker")
            proof, = done["proofs"]
            version = proof["output"]["ref"]["version"]
            data = subprocess.check_output(["git","-C",str(api),"show",version+":"+out["file"]])
            self.assertEqual(data,b"Field note.\n")
            for entry in library:
                self.assertNotIn(entry["content"].encode(),data)
            self.assertEqual(subprocess.run(["git","-C",str(relay),"show-ref","--verify","--quiet",
                                             "refs/heads/studio-deliveries"]).returncode, 1)
            work_att = delivery["attestation"]
            self.assertEqual(work_att["request"]["criteria"],["Draft in chronological order"])
            self.assertNotIn("Readable text",json.dumps(work_att))
            await accept_task(planner,target,req,delivery,work_att["actor"])
            self.assertEqual(work_att["handoff"],handoff)
            await planner.call("task_submit",**target,proofs=delivery["proofs"],actor=work_att["actor"],deny=True)
            # Even a correctly signed attestation cannot claim an unauthorized scope or
            # Harness; a different signer's signature cannot speak for the selected actor.
            def resign(att, key):
                parsed = AgentAttestation.model_validate(att)
                return dict(att, signature=b64(key.sign(parsed.message())))

            for field, value in (("scope","untrusted-scope"), ("harness","foreign-harness")):
                bad_att = deepcopy(work_att)
                bad_att["actor"]["context"][field] = value
                bad_att = resign(bad_att, keys["work-agent"])
                await planner.call("task_submit",**target,proofs=delivery["proofs"],
                    actor=bad_att["actor"],attestation=bad_att,deny=True)
            await planner.call("task_submit",**target,proofs=delivery["proofs"],actor=work_att["actor"],
                               attestation=resign(work_att, keys["review-agent"]),deny=True)
            changed_att = resign(dict(work_att,handoff=dict(handoff,contextDigest=sha("substituted"))),keys["work-agent"])
            await planner.call("task_submit",**target,proofs=delivery["proofs"],actor=work_att["actor"],
                               attestation=changed_att,deny=True)
            assert_threads(self, await planner.call("project_get",project="run"), initial,other=parallel)
            submitted = await planner.call("task_submit",**target,proofs=delivery["proofs"],
                                           actor=work_att["actor"],attestation=work_att)
            self.assertEqual(await planner.call("task_submit",**target,proofs=delivery["proofs"],
                               actor=work_att["actor"],attestation=work_att), submitted)
            work_threads = initial
            assert_threads(self, await planner.call("project_get",project="run"), work_threads,other=parallel)
            sync(api,read)
            review_before = subprocess.check_output(["git","-C",str(read),"rev-parse","refs/heads/studio-deliveries"])
            req_v = await planner.call("task_request",**target,mode="validation",caller=scheduler)
            prepared_v = await planner.call("task_prepare_handoff",**target,mode="validation",contextDigest=sha(review_context),activity="production")
            self.assertEqual(req_v["criteria"],["Readable text"])
            self.assertNotIn("Draft in chronological order",json.dumps(prepared_v))
            self.assertEqual(prepared_v["request"],req_v)
            self.assertEqual(prepared_v["handoff"]["threads"],[])
            self.assertTrue((await validator.call("agent_describe"))["readOnly"])
            self.assertEqual({t.name for t in (await validator.client.list_tools()).tools},
                {"agent_"+n for n in ("describe","accept","status","cancel","deliver")})
            await validator.call("agent_accept",request=req,handoff=handoff,context=work_context,deny=True)
            await validator.call("agent_accept",**prepared_v,context=review_context)
            checked = await wait(req_v, validator)
            verified = await validator.call("agent_deliver",request=req_v)
            self.assertEqual(verified["receipt"],checked["receipt"])
            self.assertEqual(subprocess.check_output(["git","-C",str(read),"rev-parse","refs/heads/studio-deliveries"]),review_before)
            review_att = verified["attestation"]
            self.assertEqual(review_att["request"]["criteria"],["Readable text"])
            self.assertNotIn("Draft in chronological order",json.dumps(review_att))
            await accept_task(planner,target,req_v,verified,review_att["actor"])
            self.assertEqual(review_att["handoff"],prepared_v["handoff"])
            self.assertNotEqual(review_att["actor"],work_att["actor"])
            self.assertNotEqual(review_att["provider"],verified["receipt"]["provider"])
            await planner.call("task_review",**target,receipt=verified["receipt"],decisions=review_att["decisions"],
                actor=work_att["actor"],attestation=review_att,deny=True)
            await planner.call("task_review",**target,receipt=verified["receipt"],decisions=review_att["decisions"],
                actor=review_att["actor"],attestation=resign(review_att,keys["work-agent"]),deny=True)
            assert_threads(self, await planner.call("project_get",project="run"), work_threads,other=parallel)
            reviewed = await planner.call("task_review",**target,receipt=verified["receipt"],
                decisions=review_att["decisions"],actor=review_att["actor"],attestation=review_att)
            self.assertEqual(reviewed["history"][-1]["workAttestation"]["actor"],work_att["actor"])
            self.assertEqual(reviewed["history"][-1]["validationAttestation"]["actor"],review_att["actor"])
            self.assertEqual(reviewed["history"][-1]["evidenceProvider"],"validator")
            self.assertEqual(await planner.call("task_review",**target,receipt=verified["receipt"],
                decisions=review_att["decisions"],actor=review_att["actor"],attestation=review_att), reviewed)
            assert_threads(self, await planner.call("project_get",project="run"),
                           work_threads,other=parallel)
            self.assertEqual(reviewed["state"],"approved")
            run_snapshot = json.dumps(await planner.call("project_get",project="run"))
            for entry in library:
                self.assertNotIn(entry["content"],run_snapshot)
            # A second project models the two-thread case: scheduler is also the
            # discussion and Self Working Agent; a distinct external validator joins
            # only when the signed review is committed. Evidence provider is NOT a thread.
            mixed_src,mixed_out = [dict(repository="assets",file=f) for f in
                                   ("Source/mixed.txt","Exports/mixed.txt")]
            mixed_cp = dict(cp,goal="Write a mixed-role note")
            await planner.call("project_start",project="mixed",goal="test",repositories=["assets"])
            await planner.call("activity_create",project="mixed",activity="production",purpose="production purpose")
            await planner.call("activity_add_thread",project="mixed",activity="production",thread=codex_thread)
            await planner.call("plan_start",project="mixed",planId="notes",activity="production",plan=dict(checkpoints=[mixed_cp]))
            mixed_task = await planner.call("task_create",project="mixed",planId="notes",checkpoint="write",version=1,
                        files=dict(source=mixed_src,outputs={"text":mixed_out}),prerequisites={},external={"validation":"review-agent"})
            mixed_target = dict(project="mixed",task=mixed_task["id"])
            mixed_req = await planner.call("task_request",**mixed_target,mode="work",caller=codex_thread)
            sync(api,maker_repo)
            # Synthetic Codex driver acts directly via a tool-type maker, not an
            # external autonomous worker. The maker's key proves Save/Export only.
            await maker.call("agent_accept",request=mixed_req,handoff=dict(threads=[codex_thread]),deny=True)
            mixed_lease = await maker.call("agent_accept",request=mixed_req,caller=dict(
                agent=codex_thread["harness"],scope=codex_thread["scope"],session=codex_thread["session"]))
            instance = mixed_lease["instance"]
            await maker.call("agent_call",instance=instance,revision=0,
                             action=dict(kind="write_text",text="Mixed-role note."))
            await maker.call("agent_save",instance=instance,revision=1)
            await maker.call("agent_export",instance=instance,revision=2,output=mixed_out)
            mixed_done = await maker.call("agent_deliver",instance=instance,revision=3,request=mixed_req)
            self.assertEqual(mixed_done["status"], "succeeded")
            self_actor = dict(selection="self",context=codex_thread)
            await accept_task(planner,mixed_target,mixed_req,mixed_lease,self_actor)
            await planner.call("task_submit",**mixed_target,proofs=mixed_done["proofs"],actor=self_actor)
            mixed_threads = [(codex_thread, ["discussion"])]
            mixed_proof = mixed_done["proofs"][0]
            mixed_data = subprocess.check_output(["git","-C",str(maker_repo),"show",
                mixed_proof["output"]["ref"]["version"]+":"+mixed_out["file"]])
            for entry in library:
                self.assertNotIn(entry["content"].encode(),mixed_data)
            assert_threads(self, await planner.call("project_get",project="mixed"), mixed_threads)
            sync(maker_repo,read)
            mixed_req_v = await planner.call("task_request",**mixed_target,mode="validation",caller=codex_thread)
            prepared_mixed = await planner.call("task_prepare_handoff",**mixed_target,mode="validation",contextDigest=sha(review_context),activity="production",
                                                threads=[codex_thread])
            self.assertEqual(prepared_mixed["request"],mixed_req_v)
            await validator.call("agent_accept",**prepared_mixed,context=review_context)
            mixed_checked = await wait(mixed_req_v, validator)
            mixed_review = await validator.call("agent_deliver",request=mixed_req_v)
            mixed_att = mixed_review["attestation"]
            self.assertEqual(mixed_checked["status"],"succeeded")
            self.assertEqual(mixed_att["handoff"],prepared_mixed["handoff"])
            assert_threads(self, await planner.call("project_get",project="mixed"), mixed_threads)
            await accept_task(planner,mixed_target,mixed_req_v,mixed_review,mixed_att["actor"])
            mixed_reviewed = await planner.call("task_review",**mixed_target,receipt=mixed_review["receipt"],
                decisions=mixed_att["decisions"],actor=mixed_att["actor"],attestation=mixed_att)
            self.assertEqual(mixed_reviewed["state"],"approved")
            self.assertIsNone(mixed_reviewed["history"][-1]["workAttestation"])
            self.assertEqual(mixed_reviewed["history"][-1]["validationAttestation"]["actor"],mixed_att["actor"])
            assert_threads(self, await planner.call("project_get",project="mixed"),
                           mixed_threads)
            completed_threads = mixed_threads
            # Reuse a standard without making the receiving native sessions discussion members.
            unbound_src,unbound_out = [dict(repository="assets",file=f) for f in
                                       ("Source/unbound.txt","Exports/unbound.txt")]
            unbound_task = await planner.call("task_create",project="mixed",planId="notes",checkpoint="write",version=1,
                        files=dict(source=unbound_src,outputs={"text":unbound_out}),prerequisites={},external={"validation":"review-agent"})
            unbound_target = dict(project="mixed",task=unbound_task["id"])
            unbound_req = await planner.call("task_request",**unbound_target,mode="work",caller=codex_thread)
            unbound_lease = await maker.call("agent_accept",request=unbound_req,caller=dict(
                agent=codex_thread["harness"],scope=codex_thread["scope"],session=codex_thread["session"]))
            instance = unbound_lease["instance"]
            await maker.call("agent_call",instance=instance,revision=0,
                             action=dict(kind="write_text",text="Unbound note."))
            await maker.call("agent_save",instance=instance,revision=1)
            await maker.call("agent_export",instance=instance,revision=2,output=unbound_out)
            unbound_done = await maker.call("agent_deliver",instance=instance,revision=3,request=unbound_req)
            await accept_task(planner,unbound_target,unbound_req,unbound_lease,self_actor)
            await planner.call("task_submit",**unbound_target,proofs=unbound_done["proofs"],actor=self_actor)
            sync(maker_repo,read)
            unbound_review_req = await planner.call("task_request",**unbound_target,mode="validation",caller=codex_thread)
            await planner.call("task_prepare_handoff",**unbound_target,mode="validation",contextDigest=sha(review_context),
                               threads=[codex_thread],deny=True)
            unbound_prepared = await planner.call("task_prepare_handoff",**unbound_target,mode="validation",contextDigest=sha(review_context),
                                                 activity="production",threads=[codex_thread])
            self.assertEqual(unbound_prepared["request"],unbound_review_req)
            await validator.call("agent_accept",**unbound_prepared,context=review_context)
            unbound_review = await wait(unbound_review_req, validator)
            unbound_att = unbound_review["attestation"]
            self.assertNotEqual(unbound_att["actor"]["context"],mixed_att["actor"]["context"])
            await accept_task(planner,unbound_target,unbound_review_req,unbound_review,unbound_att["actor"])
            unbound_approved = await planner.call("task_review",**unbound_target,receipt=unbound_review["receipt"],
                decisions=unbound_att["decisions"],actor=unbound_att["actor"],attestation=unbound_att)
            self.assertEqual(unbound_approved["state"],"approved")
            self.assertEqual(unbound_approved["activity"],"production")
            assert_threads(self, await planner.call("project_get",project="mixed"),completed_threads)
            mixed_snapshot = json.dumps(await planner.call("project_get",project="mixed"))
            for entry in library:
                self.assertNotIn(entry["content"],mixed_snapshot)
            run_snapshot = json.dumps(await planner.call("project_get", project="run"))
            for entry in library:
                self.assertNotIn(entry["content"], run_snapshot)
            for raw in (work_context,review_context):
                for snapshot in (run_snapshot,mixed_snapshot,json.dumps(work_att),json.dumps(review_att)):
                    self.assertNotIn(raw,snapshot)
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
