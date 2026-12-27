"""Native Cutlass tests. Query/edit/reopen suite is non-rendering.

The end-to-end native render suite is separately opt-in, because the pinned
binary owns graphics/encoder selection. No claims about it on a CPU-only run.
"""
import hashlib
import array
import math
from fractions import Fraction
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PIL import Image, ImageDraw, ImageChops, ImageStat
import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Destination, FileRef, WorkRequest, Inspection, ExportProof
from spatial.actions import CutlassEdit, CutlassImport, CutlassInspect, CutlassLook, Inspect, CutlassHistory
from spatial.cutlass_editor import Cutlass, verify, prepare_edits
from spatial.cutlass_bundle import NATIVE, pack, unpack, measure_mp4
from spatial.provider import Provider
from spatial.repository import GitRepository
from pg_fixture import isolated_dsn
from test_split_mcp import git, sync, Remote, b64, accept_task
from contextlib import AsyncExitStack
import asyncio

EXE = os.environ.get("STUDIO_TEST_CUTLASS")
RENDER = os.environ.get("STUDIO_TEST_CUTLASS_RENDER") == "1"


def synthetic(audio=None, indices=range(10)):
    out = io.BytesIO()
    with av.open(out, "w", format="mp4") as media:
        stream = media.add_stream("libx264", rate=5)
        stream.width = stream.height = 480
        stream.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 1
        if audio is not None:
            sound = media.add_stream("aac", rate=48000)
            sound.layout = "mono"
            sound.codec_context.thread_count = 1
        for i in indices:
            image = Image.new("RGB", (480,480), "navy")
            ImageDraw.Draw(image).rectangle((i*24,60,i*24+40,100), fill="yellow")
            for packet in stream.encode(av.VideoFrame.from_image(image)):
                media.mux(packet)
        for packet in stream.encode():
            media.mux(packet)
        if audio is not None:
            for offset in range(0,len(audio),1024):
                samples=array.array("f",audio[offset:offset+1024])
                frame=av.AudioFrame(format="fltp",layout="mono",samples=len(samples))
                frame.sample_rate=48000
                frame.pts=offset
                frame.time_base=Fraction(1,48000)
                frame.planes[0].update(samples.tobytes())
                for packet in sound.encode(frame):media.mux(packet)
            for packet in sound.encode():media.mux(packet)
    return out.getvalue()


RATE = 48000
RETAINED = 811
REMOVED = 1507


def calibration():
    # Non-musical, short Hann-windowed test tones. First survives the
    # selected source in-point; the second lies entirely in the omitted gap.
    signal = [0.] * (2*RATE)
    for start, hz, phase in ((.35, RETAINED, .2), (.94, REMOVED, 1.2)):
        for j in range(round(.08*RATE)):
            env=.5-.5*math.cos(2*math.pi*j/(.08*RATE))
            signal[round(start*RATE)+j]=.3*env*math.sin(2*math.pi*hz*j/RATE+phase)
    return signal


def pcm(data):
    result=[]
    with av.open(io.BytesIO(data),format="mp4",options={"enable_drefs":"0","use_absolute_path":"0"}) as c:
        a=c.streams.audio[0]
        a.codec_context.thread_count=1
        resampler=av.AudioResampler(format="fltp",layout="mono",rate=RATE)
        for raw in c.decode(a):
            for frame in resampler.resample(raw):
                if frame.pts is None or frame.time_base is None:
                    raise AssertionError("Expected actual audio timestamps")
                start=round(frame.pts*frame.time_base*RATE)
                values=array.array("f");values.frombytes(bytes(frame.planes[0])[:4*frame.samples])
                if start < 0:
                    values=values[min(len(values),-start):];start=0
                if start>len(result):result.extend([0.]*(start-len(result)))
                end=start+len(values)
                if end>len(result):result.extend([0.]*(end-len(result)))
                result[start:end]=values
    return result


def rms(samples):
    return math.sqrt(sum(x*x for x in samples)/max(len(samples),1))


def corr(a,b):
    scale=math.sqrt(sum(x*x for x in a)*sum(y*y for y in b))
    return sum(x*y for x,y in zip(a,b))/scale if scale else 0.


def tone(samples,hz):
    # Measure strongest frequency amplitude in overlapping 20ms windows.
    window=round(.02*RATE)
    weights=[complex(math.cos(2*math.pi*hz*i/RATE),-math.sin(2*math.pi*hz*i/RATE)) for i in range(window)]
    return max((2*abs(sum(x*w for x,w in zip(samples[o:o+window],weights)))/window
                for o in range(0,len(samples)-window+1,window//2)),default=0.)


def compare_calibration(original, output):
    src, result=pcm(original),pcm(output)
    a, b=round(.35*RATE),round(.43*RATE)
    expected=src[a:b]
    offset=round(.15*RATE)
    # The timestamp and shaped envelope constrain alignment, not just phase
    # modulo a tone cycle. Refine the envelope maximum at a 1ms grid.
    windows=[range(j,min(j+480,len(expected))) for j in range(0,len(expected),480)]
    expected_env=[rms([expected[i] for i in w]) for w in windows]
    def envelope(lag):
        clip=result[offset+lag:offset+lag+len(expected)]
        return corr(expected_env,[rms([clip[i] for i in w]) for w in windows]) if len(clip)==len(expected) else -1
    lag=max(range(-round(.03*RATE),round(.03*RATE)+1,48),key=envelope)
    if abs(lag)>round(.02*RATE) or envelope(lag)<.9:
        raise AssertionError("Retained calibration envelope misaligned")
    # Frequency-domain amplitude and direct phase-sensitive waveform match.
    # AAC can introduce a small sample delay; search near the measured envelope.
    best=max(corr(expected,result[offset+d:offset+d+len(expected)])
             for d in range(lag-96,lag+97) if offset+d>=0)
    if best<.75 or tone(result,RETAINED)<.10:
        raise AssertionError("Retained calibration waveform not present")
    dropped=tone(result,REMOVED)
    if tone(src,REMOVED)<.10 or dropped>.015:
        raise AssertionError("Removed calibration burst leaked")
    return {"retainedAlignmentMs":round(lag/RATE*1000,3),"waveCorrelation":round(best,4),
            "droppedFrequencyAmplitude":round(dropped,5)}


def movie_frames(data):
    with av.open(io.BytesIO(data),format="mp4") as c:
        c.streams.video[0].codec_context.thread_count=1
        return [frame.to_image() for frame in c.decode(video=0)]


def compare_reexport(original, reopened):
    frames_a,frames_b=movie_frames(original),movie_frames(reopened)
    if len(frames_a)!=len(frames_b):
        raise AssertionError("Reopened export frame count changed")
    if any(max(ImageStat.Stat(ImageChops.difference(a,b)).mean)>2. for a,b in zip(frames_a,frames_b)):
        raise AssertionError("Reopened export picture changed")
    pa,pb=pcm(original),pcm(reopened)
    if abs(len(pa)-len(pb))>1024:
        raise AssertionError("Reopened export audio length changed")
    n=min(len(pa),len(pb))
    if corr(pa[:n],pb[:n])<.98 or rms([a-b for a,b in zip(pa,pb)])>.015:
        raise AssertionError("Reopened export audio changed")


SETUP = [{"op":"set_canvas_size","width":480,"height":480,"ratio":"1:1"},
         {"op":"set_frame_rate","fps":5}]
CUTS = [{"op":"place", "track_id":"main", "segment":{
    "id": label, "material_id":"shot",
    "target_timerange":{"start": offset,"duration":600000},
    "source_timerange":{"start": start,"duration":600000}}}
    for label, offset, start in (("one",0,200000),("two",600000,1200000))]


class CutlassCPU(unittest.TestCase):
    def test_contract_fails_closed(self):
        for ops in ([{"op":"sandbox_run"}], [{"op":"place","segment":{"path":"outside"}}],
                    [{"op":"add_text","face":"../font.ttf"}], [{"op":"set_canvas_size","width":7680,"height":480}],
                    [{"op":"place","segment":{"value":float("nan")}}]):
            with self.assertRaises(ValueError):
                prepare_edits(ops)
        self.assertEqual(prepare_edits(CUTS), CUTS)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/"Media").mkdir()
            out = io.BytesIO()
            with ZipFile(out,"w") as z:
                for name in NATIVE:
                    z.writestr(name,"{}")
                z.writestr("preview.mp4",b"fixture")
                z.writestr("../escape","bad")
            with self.assertRaises(ValueError):
                unpack(out.getvalue(),p)
            self.assertFalse((p.parent/"escape").exists())
        with self.assertRaises(ValueError):
            measure_mp4(b"not MP4")

    def test_legacy_draft_cannot_enter_local_or_external_video_work(self):
        import base64
        from unittest.mock import patch
        from exchange import HandoffContext, HarnessConfig, WorkRequest
        from spatial.harness import Harness
        key = Ed25519PrivateKey.generate()
        source = FileRef(repository="assets", file="Source/old.DRAFT", version="a"*40)
        native = FileRef(repository="assets", file="Source/native.cutlass", version="b"*40)
        out = Destination(repository="assets", file="Output/video.mp4")
        draft = Destination(repository="assets", file="Output/new.draft")
        config = HarnessConfig(port=19451, publicKey=base64.b64encode(
            key.public_key().public_bytes_raw()).decode(), abilities={"video_editing":2})
        harness = Harness("external", config, ["assets"], "a"*32)
        with tempfile.TemporaryDirectory() as tmp:
            provider = Provider("maker", Path(tmp), {"assets":None}, None, key, {"video_editing":2})
            try:
                args = dict(task="task", planVersion=1, attempt="attempt", mode="work",
                            ability="video_editing", abilityLevel=2, goal="Edit", criteria=["Correct"])
                for files, outputs in [([source], [out]), ([native, source], [out]), ([native], [draft])]:
                    req = WorkRequest(**args, file=files, outputs=outputs)
                    with self.assertRaisesRegex(ValueError, "new plan revision"):
                        provider.open(req, caller=("caller", "session"))
                    with patch("spatial.harness.HTTPConnection") as connection:
                        with self.assertRaisesRegex(ValueError, "new plan revision"):
                            harness.accept(req, HandoffContext(requestDigest=req.digest(), contextDigest="a"*64, threads=[dict(
                                harness="fixture", scope="cutlass-test", session="source-discussion")]), "Edit the supplied clip.")
                        connection.assert_not_called()
                    self.assertIsNone(provider.active)
            finally:
                provider.close()

    def test_cpu_mp4_real_measure_and_independent_signature(self):
        data=synthetic()
        info=measure_mp4(data)
        self.assertEqual((info["frames"],info["width"],info["height"],info["audioSamples"]), (10,480,480,0))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            writer=root/"writer"
            reader=root/"reader"
            for folder in (writer,reader):
                folder.mkdir()
                git(folder,"init","-q")
            repo=GitRepository(writer)
            file="Exports/synthetic.mp4"
            ref=FileRef(repository="assets",file=file,version=repo.write(file,data,None))
            sync(writer,reader)
            key=Ed25519PrivateKey.generate()
            review=Provider("independent",root/"reviewSlot",{"assets":GitRepository(reader)},
                            None,key,{"video_editing":2},read_only=True)
            try:
                advertised=review.describe()["abilities"][0]
                self.assertEqual(advertised["purposes"],["validation"])
                self.assertIn(".mp4",advertised["validation"])
                req=WorkRequest(task="review",planVersion=1,attempt="one",mode="validation",
                                file=[ref], ability="video_editing",abilityLevel=2,
                                goal="Inspect synthetic CPU input, not native output",criteria=["Real bytes"],outputs=[])
                state=review.open(req)
                result=review.call(state["instance"],Inspect(kind="inspect"),0)
                self.assertEqual(result["files"][0]["frames"],10)
                receipt=Inspection.model_validate(result["receipt"])
                receipt.verify(key.public_key(),req)
                self.assertEqual(receipt.files[0].sha256,hashlib.sha256(data).hexdigest())
                review.deliver(req,state["instance"],0)
            finally: review.close()

    def test_cpu_calibration_detector_positive_and_negative_controls(self):
        signal=calibration()
        original=synthetic(signal)
        audio_measure=measure_mp4(original)
        self.assertGreater(audio_measure["audioSamples"],0)
        self.assertTrue(.2<audio_measure["audioPeak"]<.5)
        sliced=signal[9600:38400]+signal[57600:86400]
        reference=synthetic(sliced,indices=[1,2,3,6,7,8])
        answer=compare_calibration(original,reference)
        self.assertLess(abs(answer["retainedAlignmentMs"]),20)
        compare_reexport(reference,reference)
        # False positive detector: deliberately leak the removed tone in the
        # second shot, then separately shift the retained burst by 60 ms.
        leaked=sliced[:]
        leaked[40000:43840]=signal[45120:48960]
        with self.assertRaises(AssertionError):
            compare_calibration(original,synthetic(leaked,indices=[1,2,3,6,7,8]))
        shifted=[0.]*2880+sliced[:-2880]
        with self.assertRaises(AssertionError):
            compare_calibration(original,synthetic(shifted,indices=[1,2,3,6,7,8]))

    @unittest.skipUnless(EXE,"Provisioned Cutlass binary required")
    def test_real_native_query_edits_and_reopen_no_render(self):
        data=synthetic()
        with tempfile.TemporaryDirectory() as tmp:
            editor=Cutlass(Path(EXE),Path(tmp))
            try:
                editor.reset(None)
                start=editor.inspect()
                self.assertIn("committed=false",editor.edit(SETUP,dry=True))
                self.assertEqual(start,editor.inspect())
                editor.edit(SETUP);editor.import_media("shot",".mp4",data,"video");editor.edit(CUTS)
                actual=editor.inspect()["timeline"]
                self.assertIn("duration=1200000",actual)
                seg=editor.inspect("track main")["timeline"].split(" ",1)[1]
                self.assertIn("one@0+600000 two@600000+600000",seg)
                editor.history("undo");self.assertIn("duration=0",editor.inspect()["timeline"])
                editor.history("redo");self.assertIn("duration=1200000",editor.inspect()["timeline"])
                # The preview payload here is synthetic input ONLY: this test
                # exercises native JSON/media container transport, not native render.
                archive=pack(editor.root,data)
                editor.reset(archive)
                self.assertEqual(editor.inspect("track main")["timeline"].split(" ",1)[1],seg)
                self.assertIn("duration=1200000",editor.inspect()["timeline"])
            finally:editor.close()

    @unittest.skipUnless(EXE,"Provisioned Cutlass binary required")
    def test_real_native_lease_revision_and_denial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);repository=root/"repo";repository.mkdir();git(repository,"init","-q")
            provider=Provider("maker",root/"slot",{"assets":GitRepository(repository)},None,
                              Ed25519PrivateKey.generate(),{"video_editing":2},cutlass=Path(EXE))
            req=WorkRequest(task="cut",planVersion=1,attempt="one",mode="work",file=[],
                            ability="video_editing",abilityLevel=2,goal="Native edit only",criteria=["Timeline"],
                            outputs=[Destination(repository="assets",file=x) for x in ("Source/cut.cutlass","Exports/cut.mp4")])
            try:
                lease=provider.open(req,("self","dot"));token=lease["instance"]
                self.assertEqual(provider.describe()["abilities"][0]["work"],[".cutlass"])
                self.assertNotIn("service",str(provider.describe()))
                state=provider.call(token,CutlassEdit(kind="cutlass_edit",requests=SETUP,dry_run=True),0)
                self.assertEqual(state["revision"],0)
                state=provider.call(token,CutlassEdit(kind="cutlass_edit",requests=SETUP),0)
                self.assertEqual(state["revision"],1)
                with self.assertRaises(ValueError):provider.call(token,Inspect(kind="inspect"),0)
                with self.assertRaises(ValueError):provider.export(token,1,req.outputs[1])
                with self.assertRaises(ValueError):provider.release(token,1)
                provider.release(token,1,discard=True)
                with self.assertRaises(ValueError):provider.call(token,Inspect(kind="inspect"),1)
            finally:provider.close()


@unittest.skipUnless(EXE and RENDER,"Native GPU/encoder behavior not verified; operator-authorized render window required")
class NativeMCP(unittest.IsolatedAsyncioTestCase):
    async def test_full_native_render_signed_handoff(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);work=root/"workRepo";review=root/"reviewRepo"
        for repo in (work,review):
            repo.mkdir();git(repo,"init","-q")
        repo=GitRepository(work)
        raw=synthetic(calibration())
        media=FileRef(repository="assets",file="Inputs/raw.mp4",version=repo.write("Inputs/raw.mp4",raw,None))
        src=dict(repository="assets",file="Source/cut.cutlass")
        out=dict(repository="assets",file="Exports/cut.mp4")
        xml=dict(repository="assets",file="Exports/cut.fcpxml")
        keys={n:Ed25519PrivateKey.generate() for n in ("maker","reviewer")}
        planner=Remote(root/"planning",dict(role="planning",databaseBackend="postgres",
            repositories=["assets"],providers={n:dict(publicKey=b64(k.public_key().public_bytes_raw()),
                modes=["work" if n=="maker" else "validation"]) for n,k in keys.items()}))
        planner.dsn = self.enterContext(isolated_dsn())
        maker=Remote(root/"maker",dict(role="working_agent",agent="maker",root=str(root/"makerSlot"),
            readOnly=False,abilities={"video_editing":2},repositories={"assets":str(work)},cutlass=EXE),keys["maker"])
        reader=Remote(root/"reader",dict(role="working_agent",agent="reviewer",root=str(root/"reviewSlot"),
            readOnly=True,abilities={"video_editing":2},repositories={"assets":str(review)}),keys["reviewer"])
        for r in (planner,maker,reader):self.addCleanup(r.stop)
        await asyncio.gather(*(r.start() for r in (planner,maker,reader)))
        async with AsyncExitStack() as stack:
            plan_tools=await planner.connect(stack);maker_tools=await maker.connect(stack);await reader.connect(stack)
            self.assertFalse(plan_tools & maker_tools)
            self.assertFalse(any(x.startswith("service_") for x in maker_tools))
            need = dict(ability="video_editing",abilityLevel=2)
            outputs = dict(movie=out, xml=xml)
            cp = dict(id="cut",goal="Cut two true native excerpts",human=False,
                      executionRequirement=dict(need,criteria=["Preserve the source timeline"],inputs=[dict(slot="input",purpose="Editing material")]),
                      validationRequirement=dict(need,criteria=["Native movie"]),outputs=[dict(slot=k,purpose=k) for k in outputs])
            await planner.call("project_start",project="run",goal="fixture",repositories=["assets"])
            await planner.call("activity_create",project="run",activity="qa",purpose="Native delivery")
            await planner.call("plan_start",project="run",activity="qa",planId="main",plan=dict(checkpoints=[cp]))
            task=await planner.call("task_create",project="run",planId="main",checkpoint="cut",version=1,
                files=dict(source=src,inputs={"input":media.model_dump()},outputs=outputs),prerequisites={})
            target=dict(project="run",task=task["id"])
            req=await planner.call("task_request",**target,mode="work")
            lease=await maker.call("agent_accept",request=req);token=lease["instance"]
            await accept_task(planner,target,req,lease)
            rev=0
            async def call(action):
                nonlocal rev
                result=await maker.call("agent_call",instance=token,revision=rev,action=action)
                rev=result["revision"];return result
            await call(dict(kind="cutlass_edit",requests=SETUP))
            await call(dict(kind="cutlass_import",source=media.model_dump(),material_id="shot",media_type="video"))
            await call(dict(kind="cutlass_edit",requests=CUTS))
            frame=(await call(dict(kind="cutlass_look",time_us=0)))["image"]
            saved=await maker.call("agent_save",instance=token,revision=rev);rev=saved["revision"]
            export=await maker.call("agent_export",instance=token,revision=rev,output=out);rev=export["revision"]
            interchange=await maker.call("agent_export",instance=token,revision=rev,output=xml);rev=interchange["revision"]
            result=await maker.call("agent_deliver",request=req,instance=token,revision=rev)
            await planner.call("task_submit",**target,proofs=result["proofs"])
            saved_ref=FileRef.model_validate(saved["saved"])
            export_ref=FileRef.model_validate(export["exported"])
            blob=repo.read(saved_ref.file,saved_ref.version);movie=repo.read(export_ref.file,export_ref.version)
            with ZipFile(io.BytesIO(blob)) as z:self.assertEqual(z.read("preview.mp4"),movie)
            self.assertEqual(measure_mp4(movie)["frames"],6)
            calibration_result=compare_calibration(raw,movie)
            # Independently reopen exact native package and obtain same native
            # frame, then actually re-render and compare both picture and sound.
            reopened=Cutlass(Path(EXE),root)
            try:
                reopened.reset(blob)
                self.assertEqual(reopened.look(0),frame)
                movie2=reopened.serialize("export")
                compare_calibration(raw,movie2)
                compare_reexport(movie,movie2)
                print("Native audio calibration",calibration_result,flush=True)
            finally:reopened.close()
            sync(work,review)
            check=await planner.call("task_request",**target,mode="validation")
            v=await reader.call("agent_accept",request=check)
            await accept_task(planner,target,check,v)
            observed=await reader.call("agent_call",instance=v["instance"],revision=0,action=dict(kind="inspect"))
            self.assertEqual(observed["files"][0]["frames"],6)
            self.assertEqual(observed["files"][1]["cuts"],2)
            delivered=await reader.call("agent_deliver",request=check,instance=v["instance"],revision=0)
            approved=await planner.call("task_review",**target,receipt=delivered["receipt"],
                decisions=[dict(criterion="Native movie",passed=True,reason="Decoded frozen export on independent repo")])
            self.assertEqual(approved["state"],"approved")
            print("native signed source",saved_ref.model_dump(),"export",export_ref.model_dump(),flush=True)


@unittest.skipUnless(EXE, "Provisioned Cutlass binary required")
class NativeInterchangeMCP(unittest.IsolatedAsyncioTestCase):
    async def test_actual_native_xml_delivery_without_render(self):
        fixture = synthetic()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        work, review = root/"workRepo", root/"reviewRepo"
        for repo in (work, review):
            repo.mkdir()
            git(repo, "init", "-q")
        editor = Cutlass(Path(EXE), root)
        try:
            editor.reset(None)
            editor.edit(SETUP)
            editor.import_media("shot", ".mp4", fixture, "video")
            editor.edit(CUTS)
            # This is an explicitly synthetic test seed, NOT a native MP4
            # export. Only the real native project and original material
            # are used in XML conversion; the fake preview is never delivered.
            archive = pack(editor.root, fixture)
        finally:
            editor.close()
        repo = GitRepository(work)
        source_name = "Source/cut.cutlass"
        source = FileRef(repository="assets", file=source_name, version=repo.write(source_name, archive, None))
        out = dict(repository="assets", file="Exports/cut.fcpxml")
        keys = {n: Ed25519PrivateKey.generate() for n in ("maker","reviewer")}
        planner = Remote(root/"planning",dict(role="planning", databaseBackend="postgres",
            repositories=["assets"], providers={n:dict(publicKey=b64(k.public_key().public_bytes_raw()),
                modes=["work" if n=="maker" else "validation"]) for n,k in keys.items()}))
        planner.dsn = self.enterContext(isolated_dsn())
        maker = Remote(root/"maker", dict(role="working_agent", agent="maker", root=str(root/"makerSlot"),
            readOnly=False, abilities={"video_editing":2}, repositories={"assets":str(work)}, cutlass=EXE),keys["maker"])
        reader = Remote(root/"reader", dict(role="working_agent", agent="reviewer", root=str(root/"reviewSlot"),
            readOnly=True, abilities={"video_editing":2}, repositories={"assets":str(review)}),keys["reviewer"])
        for remote in (planner,maker,reader):self.addCleanup(remote.stop)
        await asyncio.gather(*(r.start() for r in (planner,maker,reader)))
        async with AsyncExitStack() as stack:
            tools=await planner.connect(stack)
            working=await maker.connect(stack)
            await reader.connect(stack)
            self.assertFalse(tools & working)
            self.assertTrue({"agent_call","agent_save","agent_export"} <= working)
            offer=(await maker.call("agent_describe",ability="video_editing"))["abilities"][0]
            self.assertEqual(offer["export"],[".mp4",".fcpxml"])
            need = dict(ability="video_editing",abilityLevel=2)
            outputs = dict(xml=out)
            cp = dict(id="cut",goal="Convert a real native neutral timeline",human=False,
                      executionRequirement=dict(need,criteria=["Preserve the source timeline"],inputs=[dict(slot="input",purpose="Editing material")]),
                      validationRequirement=dict(need,criteria=["Exact source trims"]),outputs=[dict(slot=k,purpose=k) for k in outputs])
            await planner.call("project_start",project="run",goal="fixture",repositories=["assets"])
            await planner.call("activity_create",project="run",activity="qa",purpose="Native delivery")
            await planner.call("plan_start",project="run",activity="qa",planId="main",plan=dict(checkpoints=[cp]))
            task=await planner.call("task_create",project="run",planId="main",checkpoint="cut",version=1,
                files=dict(source=source.model_dump(exclude={"version"}),inputs={"input":source.model_dump()},outputs=outputs),prerequisites={})
            target=dict(project="run",task=task["id"])
            req=await planner.call("task_request",**target,mode="work")
            lease=await maker.call("agent_accept",request=req)
            await accept_task(planner,target,req,lease)
            token=lease["instance"]
            actual=await maker.call("agent_call",instance=token,revision=0,action=dict(kind="cutlass_inspect",query="track main"))
            self.assertIn("one@0+600000 two@600000+600000",actual["timeline"])
            # FCPXML may be exported from a clean pinned source without render.
            result=await maker.call("agent_export",instance=token,revision=0,output=out)
            proof=ExportProof.model_validate(result["proof"])
            proof.verify(keys["maker"].public_key(),WorkRequest.model_validate(req))
            self.assertEqual(proof.source,source)
            await maker.call("agent_call",instance=token,revision=0,action=dict(kind="inspect"),deny=True)
            done=await maker.call("agent_deliver",request=req,instance=token,revision=1)
            await planner.call("task_submit",**target,proofs=done["proofs"])
            sync(work,review)
            validation=await planner.call("task_request",**target,mode="validation")
            checked=await reader.call("agent_accept",request=validation)
            await accept_task(planner,target,validation,checked)
            result=await reader.call("agent_call",instance=checked["instance"],revision=0,action=dict(kind="inspect"))
            self.assertEqual(result["files"][0]["cuts"],2)
            self.assertEqual(result["files"][0]["frames"],6)
            observed=Inspection.model_validate(result["receipt"])
            observed.verify(keys["reviewer"].public_key(),WorkRequest.model_validate(validation))
            self.assertEqual(observed.files[0].sha256,proof.output.sha256)
            done=await reader.call("agent_deliver",request=validation,instance=checked["instance"],revision=0)
            task=await planner.call("task_review",**target,receipt=done["receipt"],decisions=[
                dict(criterion="Exact source trims",passed=True,reason="Parsed actual signed interchange on separate replica")])
            self.assertEqual(task["state"],"approved")
            print("native FCPXML signed handoff, 6 frames/2 cuts; CPU fixture only, no render",flush=True)

            # First production-shaped work request: media only, no mystery
            # pre-existing .cutlass. The first output is the new editable
            # destination, other outputs independently signed after a Save.
            media_file = "Inputs/initial.mp4"
            media = FileRef(repository="assets",file=media_file,version=repo.write(media_file,fixture,None))
            hidden = FileRef(repository="assets",file="Inputs/ungranted.mp4",
                             version=repo.write("Inputs/ungranted.mp4",fixture,None))
            dest = [dict(repository="assets",file=f) for f in
                    ("Source/new.cutlass","Exports/new.mp4","Exports/new.fcpxml")]
            need = dict(ability="video_editing",abilityLevel=2)
            outputs = dict(movie=dest[1], xml=dest[2])
            cp = dict(id="initial",goal="Start from pinned original media",human=False,
                      executionRequirement=dict(need,criteria=["Preserve the source timeline"],inputs=[dict(slot="input",purpose="Editing material")]),
                      validationRequirement=dict(need,criteria=["One editable source"]),outputs=[dict(slot=k,purpose=k) for k in outputs])
            await planner.call("project_start",project="new",goal="fixture",repositories=["assets"])
            await planner.call("activity_create",project="new",activity="qa",purpose="Native delivery")
            await planner.call("plan_start",project="new",activity="qa",planId="main",plan=dict(checkpoints=[cp]))
            task=await planner.call("task_create",project="new",planId="main",checkpoint="initial",version=1,
                files=dict(source=dest[0],inputs={"input":media.model_dump()},outputs=outputs),prerequisites={})
            req0 = await planner.call("task_request",project="new",task=task["id"],mode="work")
            self.assertEqual(req0["file"],[media.model_dump()])
            self.assertEqual(req0["outputs"],dest)
            admitted = await maker.call("agent_accept",request=req0)
            tok=admitted["instance"]
            self.assertIsNone(admitted["source"])
            await maker.call("agent_call",instance=tok,revision=0,action=dict(kind="cutlass_import",
                             source=hidden.model_dump(),material_id="bad",media_type="video"),deny=True)
            bad=media.model_copy(update={"version":hidden.version})
            await maker.call("agent_call",instance=tok,revision=0,action=dict(kind="cutlass_import",
                             source=bad.model_dump(),material_id="bad",media_type="video"),deny=True)
            await maker.call("agent_call",instance=tok,revision=0,action=dict(kind="cutlass_edit",requests=SETUP))
            await maker.call("agent_call",instance=tok,revision=1,action=dict(kind="cutlass_import",
                             source=media.model_dump(),material_id="shot",media_type="video"))
            await maker.call("agent_call",instance=tok,revision=2,action=dict(kind="cutlass_edit",requests=CUTS))
            track = await maker.call("agent_call",instance=tok,revision=3,
                                     action=dict(kind="cutlass_inspect",query="track main"))
            self.assertIn("one@0+600000 two@600000+600000",track["timeline"])
            await maker.call("agent_export",instance=tok,revision=3,output=dest[2],deny=True)
            await maker.call("agent_deliver",request=req0,instance=tok,revision=3,deny=True)
            await maker.call("agent_cancel",request=req0,instance=tok,revision=3)
            self.assertFalse(repo.exists(dest[0]["file"],hidden.version))
            print("native new-source media-only admission/import, two cuts, ungranted versions denied; discarded without rendering",flush=True)
