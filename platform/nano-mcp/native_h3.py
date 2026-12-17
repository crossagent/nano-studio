"""Adapter for the official loopback ComfyUI API. No standalone site or legacy gateway."""
from __future__ import annotations
from runtime_config import binding, relative, slug
import ctypes,hashlib,json,re,shutil,subprocess,uuid
from pathlib import Path
from typing import Literal
from urllib.request import build_opener,HTTPRedirectHandler,ProxyHandler,Request
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode
from runtime_config import PROJECT_ROOT as ROOT, PROFILE, pin

COMFY=PROFILE.get('comfyui_loopback',['http://127.0.0.1:8188'])[0]
if not re.fullmatch(r'http://127\.0\.0\.1:8\d{3}',COMFY):raise ValueError('ComfyUI must be explicitly loopback')
TASKROOT=ROOT/relative('project_tasks_dir','local/unconfigured/tasks')
BTASK=ROOT/relative('blender_task_root','local/unconfigured/blender')
GRAPH=ROOT/'platform/comfyui/workflows/minimax-h3-previs-firstframe.api.json'
DEFINITION=ROOT/'platform/comfyui/workflows/minimax-h3-previs-firstframe.definition.json'
BATCH=None
LIMIT=8*1024**2
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):return None
opener=build_opener(ProxyHandler({}),NoRedirect())

def call(base,path,payload=None):
    if base!=COMFY or not path.startswith('/') or path.startswith('//'):raise ValueError('Out-of-scope local ComfyUI request')
    headers={'Accept':'application/json'}
    data=json.dumps(payload,ensure_ascii=False).encode('utf8') if payload is not None else None
    if data is not None:headers['Content-Type']='application/json'
    try:
        with opener.open(Request(base+path,data=data,headers=headers),timeout=10) as response:
            body=response.read(LIMIT+1)
            if len(body)>LIMIT:raise ValueError('ComfyUI response too large')
            return json.loads(body)
    except (HTTPError,URLError,TimeoutError,ValueError) as exc:
        if isinstance(exc,HTTPError):raise ValueError('ComfyUI HTTP '+str(exc.code)) from None
        raise ValueError('ComfyUI API unavailable or invalid response') from None

def safe_dir(path,root):
    path=Path(path)
    if not path.resolve().is_relative_to(root.resolve()):raise ValueError('Task path outside workspace')
    for parent in [path,*path.parents]:
        if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(),'st_file_attributes',0)&1024):
            raise ValueError('Task paths do not traverse a link/reparse point')
    return path

def atomic_exclusive_json(path,data):
    with path.open('x',encoding='utf8') as f:json.dump(data,f,ensure_ascii=False,indent=2)

def run(domain,task,tool,args,dry,inputs=None,outputs=None):
    from exterior_h3 import PROFILE as EXT_PROFILE,tasks as exterior_tasks
    ext=task in exterior_tasks()
    if domain!='clip' or tool!='comfyui' or task not in set(FINAL_TASKS.values())|set(REVISED_TASKS.values())|exterior_tasks()|{slug("cockpit_sync_task","unconfigured-cockpit-sync"),slug("film_pilot_task","unconfigured-film-three-picture"),slug("film_cab4_task","unconfigured-film-cab4")} or task.startswith('unconfigured-'):
        raise ValueError('Only the exact approved pilot H3 tasks are permitted')
    dest=safe_dir(TASKROOT/'comfyui'/task,TASKROOT/'comfyui')
    manifest=dest/'work/batch.json'
    if args==['submit',manifest.relative_to(ROOT).as_posix()]:action='submit'
    elif args==['collect',task]:action='collect'
    else:raise ValueError('Unknown action or outside scoped manifest')
    if dry:return {'task':task,'action':action,'status':'plan-only','submitted':False}
    if action=='submit':
        if ext:raise ValueError('Exterior reshoot must use its exact graph compiler')
        if task in (slug('film_pilot_task','unconfigured-film-three-picture'),slug('film_cab4_task','unconfigured-film-cab4')):raise ValueError('Three-picture pilot must use its exact graph compiler')
        # Both public adapters have already verified fixed inputs, content approval, and live resource gates.
        batch=read_json(manifest,dest)
        if len(batch['jobs'])!=1 or batch['jobs'][0]['task']!=task:raise ValueError('Wrong pinned task')
        graph=read_json(GRAPH,ROOT/'platform/comfyui/workflows')
        definition=read_json(DEFINITION,ROOT/'platform/comfyui/workflows')
        if any(hashlib.file_digest(q.open('rb'),'sha256').hexdigest()!=sha for q,sha in (
            (GRAPH,'fdd832b2899b01eea1a6d143f81e3f113d0c9e7ba6541eef5fe5c5f63946f631'),
            (DEFINITION,'eeccc9aa957793c80a3043080c0155e233dc4c569e20325e0ecb16ec7a29ab39'))):
            raise ValueError('Checked-in H3 graph definition changed')
        job=batch['jobs'][0]
        for name,binding in definition['bindings'].items():
            if name in job['parameters']:
                for item in binding:graph[str(item['node'])]['inputs'][item['input']]=job['parameters'][name]
        if any((dest/name).exists() for name in ('execution.json','submission.json','workflow.json','inputs.json')):
            raise ValueError('Task already staged/submitted; no duplicate request')
        a=nano_h3_status()
        if not a['h3_execute_ready']:return {'task':task,'submitted':False,'status':'blocked','live':a}
        # Do not remove reservation on network uncertainty: an operator must inspect queue/history.
        atomic_exclusive_json(dest/'execution.json',{'endpoint':COMFY,'stage':'reserved-before-submit','source':'first-party Nano MCP'})
        atomic_exclusive_json(dest/'workflow.json',graph)
        atomic_exclusive_json(dest/'inputs.json',job)
        actual=call(COMFY,'/prompt',{'prompt':graph})
        prompt=str(uuid.UUID(actual['prompt_id']))
        atomic_exclusive_json(dest/'submission.json',actual)
        return {'task':task,'status':'submitted','prompt_id':prompt,'submitted':True}
    orig=read_json(dest/'submission.json',dest)
    pid=str(uuid.UUID(orig['prompt_id']))
    prior=read_json(dest/'execution.json',dest)
    if prior.get('endpoint')!=COMFY:raise ValueError('Wrong ComfyUI endpoint for receipt')
    item=call(COMFY,'/history/'+pid).get(pid,{})
    state=item.get('status',{})
    if state.get('status_str')!='success' or state.get('completed') is not True:
        return {'task':task,'status':'not-completed-successfully','collected':False}
    collect_nodes=item.get('outputs',{})
    if ext or task in (slug('film_pilot_task','unconfigured-film-three-picture'),slug('film_cab4_task','unconfigured-film-cab4')):
        from three_picture_h3 import PROFILE,CAB4,output_receipt
        selected=EXT_PROFILE if ext else PROFILE if task==slug('film_pilot_task','unconfigured-film-three-picture') else CAB4
        graph=read_json(dest/'workflow.json',dest)
        prompt=item.get('prompt')
        if prior.get('profile')!=selected or not isinstance(prompt,list) or len(prompt)<3 or prompt[2]!=graph:
            raise ValueError('Pilot collection must use its recorded reviewed graph')
        approved=output_receipt(collect_nodes,graph)
        collect_nodes={'14':{'images':[approved]}}
    out=safe_dir(dest/'output',dest)
    if (dest/'outputs.json').exists() or (dest/'history.json').exists() or (out.exists() and any(out.iterdir())):
        raise ValueError('Existing or partial collection; no overwrite')
    out.mkdir(exist_ok=True)
    atomic_exclusive_json(dest/'history.json',item)
    outputs=[]
    for node,val in collect_nodes.items():
        for files in val.values():
            if not isinstance(files,list):continue
            for remote in files:
                if not isinstance(remote,dict) or remote.get('type')!='output':continue
                name=remote.get('filename','');sub=remote.get('subfolder','')
                if not re.fullmatch(r'[A-Za-z0-9_.-]+\.mp4',name):continue
                if not re.fullmatch(r'[A-Za-z0-9_/-]*',sub):raise ValueError('Unapproved ComfyUI output locator')
                target=out/f'{len(outputs)}-{name}'
                q=urlencode({'filename':name,'subfolder':sub,'type':'output'})
                with opener.open(COMFY+'/view?'+q,timeout=12) as source,target.open('xb') as f:
                    count=0
                    for chunk in iter(lambda:source.read(1024*1024),b''):
                        count+=len(chunk)
                        if count>40*1024*1024:raise ValueError('Film exceeds bounded intake')
                        f.write(chunk)
                outputs.append({'node':node,'remote':remote,'local':'output/'+target.name})
    if not outputs:raise ValueError('Completed prompt did not contain a playable MP4 output')
    atomic_exclusive_json(dest/'outputs.json',outputs)
    return {'task':task,'status':'collected','prompt_id':pid,'collected':True,'outputs':len(outputs)}


def local_file(path, under):
    path=safe_dir(path,under)
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(under.resolve()) or not resolved.is_file():
        raise ValueError("Input leaves the pilot scope.")
    return resolved


def read_json(path, under):
    p=local_file(path,under)
    if p.stat().st_size>2*1024**2:raise ValueError("Configuration too large.")
    return json.loads(p.read_text(encoding="utf-8-sig"))


def usage():
    class Memory(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)] + [(n,ctypes.c_ulonglong) for n in ("total_phys","avail_phys","total_commit","avail_commit","total_virtual","avail_virtual","ext")]
    m=Memory()
    m.length=ctypes.sizeof(m)
    if not hasattr(ctypes,"windll"):return {"commit_free_mib":None,"ram_free_mib":None,"gpu_free_mib":None}
    known=ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    result={"commit_free_mib":int(m.avail_commit/1024**2) if known else None,"ram_free_mib":int(m.avail_phys/1024**2) if known else None,"gpu_free_mib":None}
    smi=shutil.which("nvidia-smi.exe")
    if smi:
        try:
            raw=subprocess.run([smi,"--query-gpu=memory.free","--format=csv,noheader,nounits"],check=True,capture_output=True,text=True,timeout=4,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            cards=[int(x) for x in raw.stdout.splitlines() if x.strip().isdigit()]
            if cards:result["gpu_free_mib"]=min(cards)
        except (OSError,subprocess.SubprocessError,ValueError):pass
    return result


def nano_h3_status() -> dict:
    """Check local MiniMax H3 nodes, configured model options, free resources and queue counts; never generate."""
    try:
        stats=call(COMFY,"/system_stats")
        graph=read_json(GRAPH,ROOT/"platform/comfyui/workflows")
        definition=read_json(DEFINITION,ROOT/"platform/comfyui/workflows")
        object_info=call(COMFY,"/object_info")
        classes={v["class_type"] for v in graph.values()}
        missing_nodes=sorted(classes - object_info.keys())
        option_values=set()
        def collect(obj):
            if isinstance(obj,str) and obj.endswith(".safetensors"):option_values.add(obj.replace("\\","/").split("/")[-1])
            elif isinstance(obj,list):
                for v in obj:collect(v)
            elif isinstance(obj,dict):
                for v in obj.values():collect(v)
        for node in classes:collect(object_info.get(node))
        expected=set(definition["requirements"]["models"])
        missing_models=sorted(expected-option_values)
        queue=call(COMFY,"/queue")
        running=len(queue.get("queue_running",[]))
        pending=len(queue.get("queue_pending",[]))
        gpu=usage()
        gates=[]
        if running or pending:gates.append("ComfyUI queue is already active.")
        if gpu["commit_free_mib"] is None or gpu["commit_free_mib"]<16384:gates.append("Windows free commit below 16 GiB or not measurable.")
        if gpu["gpu_free_mib"] is None or gpu["gpu_free_mib"]<10240:gates.append("GPU free VRAM below 10 GiB or not measurable.")
        if gpu["ram_free_mib"] is None or gpu["ram_free_mib"]<16384:gates.append("Physical memory below 16 GiB or not measurable.")
        return {"connected":True,"h3_graph_ready":not(missing_nodes or missing_models),
                "h3_execute_ready":not(missing_nodes or missing_models or gates),"missing_nodes":missing_nodes,
                "missing_models":missing_models,"queue_running":running,"queue_pending":pending,
                "resources":gpu,"execution_gates":gates,"comfy_version":stats.get("system",{}).get("comfyui_version"),
                "native_workflow":GRAPH.relative_to(ROOT).as_posix(),
                "submitted":False}
    except ValueError as e:
        return {"connected":False,"h3_execute_ready":False,"error":str(e),"submitted":False}

SLOTS={"S01-010":(144,158,binding("seed_r6_010",101)),"S01-020":(84,90,binding("seed_r6_020",102)),"S01-030":(72,73,binding("seed_r6_030",103)),"S01-040":(132,141,binding("seed_r6_040",104))}
Shot=Literal["S01-010","S01-020","S01-030","S01-040"]
FINAL_TASKS={shot:slug("r6_task_"+shot[-3:],"unconfigured-r6-"+shot[-3:]) for shot in SLOTS}
REVISED_TASKS={shot:slug("director_task_"+shot[-3:],"unconfigured-director-"+shot[-3:]) for shot in ("S01-030","S01-040")}


def relative_hash(path, under):
    q=local_file(path,under)
    if q.stat().st_size>150*1024**2:raise ValueError("Pilot input exceeds 150 MiB.")
    with q.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def final_frame_record(shot, *, verify_upload=True):
    task=FINAL_TASKS[shot]
    base=TASKROOT/"comfyui"/task
    native,frames,seed=SLOTS[shot]
    mark=shot.lower()
    approval=read_json(base/"work/first-frame-approval.json",base/"work")
    receipt=read_json(base/"work/input-receipt.json",base/"work")
    batch=read_json(base/"work/batch.json",base/"work")
    approval_shape={"schema":1,"shot":shot,"revision":"R6","verdict":"approved","source":"local-reviewed-first-frame",
                    "approved_first_frame":f"inputs/{mark}-first-frame-approved.png"}
    if any(approval.get(k)!=v for k,v in approval_shape.items()):
        raise ValueError("Independent R6 first-frame approval is missing or does not match this shot.")
    if any(receipt.get(k)!=v for k,v in {"schema":1,"task":task,"shot":shot,"revision":"R6","mode":"production"}.items()):
        raise ValueError("Missing immutable R6 production input receipt.")
    if "source_sha256" in receipt:
        from written_storyboard import SOURCE as BOARD_SOURCE, SOURCE_SHA as BOARD_SOURCE_SHA
        formal=ROOT/BOARD_SOURCE
        if not BOARD_SOURCE_SHA or receipt["source_sha256"]!=BOARD_SOURCE_SHA or relative_hash(formal,formal.parent)!=BOARD_SOURCE_SHA:
            raise ValueError("The prepared input receipt no longer matches the exact official storyboard source.")

    canonical={"workflow":(GRAPH,"fdd832b2899b01eea1a6d143f81e3f113d0c9e7ba6541eef5fe5c5f63946f631"),
               "definition":(DEFINITION,"eeccc9aa957793c80a3043080c0155e233dc4c569e20325e0ecb16ec7a29ab39")}
    if not isinstance(batch,dict) or set(batch)!={"workflow","definition","jobs"} or not isinstance(batch.get("jobs"),list) or len(batch["jobs"])!=1:
        raise ValueError("Final manifest must contain a single closed-schema job.")
    for k,(expected,sha) in canonical.items():
        if not isinstance(batch[k],str) or (base/"work"/batch[k]).resolve()!=expected.resolve() or relative_hash(expected,ROOT/"platform/comfyui/workflows")!=sha:
            raise ValueError("Canonical workflow checksum or path changed.")
    job=batch["jobs"][0]
    if not isinstance(job,dict) or set(job)-{"task","parameters","requirements"} or job.get("task")!=task:
        raise ValueError("Refuse any external job or graph overrides.")
    p=job.get("parameters",{})
    fixed={"ref_image_size":"match","start_frame":0,"frame_idx":0,"steps":20,"width":608,"height":256,
           "length":frames,"frames":frames,"seed":seed,"prefix":"studio/"+task}
    if not isinstance(p,dict) or set(p)!=set(fixed)|{"first_frame","video","prompt"} or any(p.get(k)!=v for k,v in fixed.items()):
        raise ValueError("Final H3 parameters changed. Restore this exact shot's approved plan.")
    file_names={"first_frame":f"inputs/{mark}-first-frame-approved.png","video":f"inputs/{mark}-clay-{frames:03d}f.mp4",
                "clay_f0":f"inputs/{mark}-clay-f0.png","prompt":f"inputs/{mark}-prompt.txt"}
    hashes={key:relative_hash(base/path,base/"inputs") for key,path in file_names.items()}
    if not isinstance(receipt.get("sha256"),dict) or any(receipt["sha256"].get(path)!=hashes[key] for key,path in file_names.items()):
        raise ValueError("Task input bytes do not match the recorded immutable bundle.")
    source=BTASK/"output/r6"
    for key,src in (("clay_f0",f"{mark}-h3-clay-f0.png"),("video",f"{mark}-h3-clay-{frames:03d}f.mp4")):
        if hashes[key]!=relative_hash(source/src,source):raise ValueError("White-model inputs differ from QA-signed R6 files.")
    if approval.get("sha256")!=hashes["first_frame"] or approval.get("clay_f0_sha256")!=hashes["clay_f0"] or receipt.get("approved_first_frame_sha256")!=hashes["first_frame"]:
        raise ValueError("First-frame approval hash does not match actual input or source.")
    prompt=local_file(base/file_names["prompt"],base/"inputs").read_text(encoding="utf-8-sig").strip()
    if not isinstance(p["prompt"],str) or p["prompt"].strip()!=prompt or not prompt or len(prompt)>12000:
        raise ValueError("Prompt differs from scoped receipt.")
    for key,ext in (("video","mp4"),("first_frame","png")):
        expected=f"nano-{mark}-{hashes[key][:24]}.{ext}"
        if p[key]!=expected or receipt.get(key)!=expected:raise ValueError("Uploaded ComfyUI input binding does not match SHA.")
        if verify_upload:
            from urllib.parse import urlencode
            url=COMFY+"/view?"+urlencode({"filename":expected,"type":"input"})
            with opener.open(url,timeout=8) as inp:
                h=hashlib.sha256()
                remaining=150*1024**2
                for block in iter(lambda:inp.read(1024*1024),b""):
                    remaining-=len(block)
                    if remaining<0:raise ValueError("Uploaded input exceeds pilot limit.")
                    h.update(block)
            if h.hexdigest()!=hashes[key]:raise ValueError("ComfyUI input bytes differ from recorded SHA.")
    return base


def nano_h3_final_plan(shot_id:Shot) -> dict:
    """Read the closed four-shot production plan; never queue, convert or generate media."""
    task=FINAL_TASKS[shot_id]
    base=TASKROOT/"comfyui"/task
    native,frames,seed=SLOTS[shot_id]
    cam=shot_id.lower()
    points={
        "shot":shot_id,"task":task,"source":"R6 / official v001","native_frames":native,
        "h3_frames":frames,"h3_resolution":[608,256],"seed":seed,"steps":20,
        "trim_tail_frames":frames-native,"trim_policy":"After output verification, keep leading native_frames at 24fps; never overwrite raw candidate.",
        "staged_manifest":(base/"work/batch.json").is_file(),"staged_scene_plan":(base/"work/scene-plan.json").is_file(),
        "submitted":(base/"submission.json").is_file(),"generated":(base/"outputs.json").is_file() and (base/"output").is_dir() and any((base/"output").glob("*.mp4")),
    }
    required=[base/"work/first-frame-approval.json",base/"work/input-receipt.json",base/"work/batch.json",
              base/f"inputs/{cam}-first-frame-approved.png"]
    points["missing"]=[x.relative_to(base).as_posix() for x in required if not x.is_file()]
    if points["missing"]:return {**points,"state":"prepared" if points["staged_scene_plan"] else "pending-stage",
                                "execution_gate":"Blocked: independently approved realistic F0 and matching immutable inputs not fully recorded."}
    try:
        final_frame_record(shot_id,verify_upload=False)
        return {**points,"state":"manifest-verified","execution_gate":"Live resource/queue/input-bytes checks still required; not submitted."}
    except (OSError,ValueError,HTTPError,URLError) as e:
        return {**points,"state":"blocked","execution_gate":str(e)}


def nano_h3_final_submit(shot_id:Shot,dry_run:bool=True) -> dict:
    """Check or submit one exact production shot; requires independently approved R6 F0, verified bytes and an idle/resource-safe H3 instance."""
    p=nano_h3_final_plan(shot_id)
    if p["state"]!="manifest-verified":
        return {**p,"status":"blocked","dry_run":dry_run}
    try:
        base=final_frame_record(shot_id,verify_upload=not dry_run)
    except (OSError,ValueError,HTTPError,URLError):
        return {**p,"status":"blocked","dry_run":dry_run,"error":"Approved input receipt or uploaded ComfyUI bytes could not be re-verified."}
    if not dry_run:
        if any((base/f).exists() for f in ("execution.json","submission.json")):
            return {**p,"status":"blocked","error":"Existing or unresolved prior submission. Do not resubmit; inspect/collect receipt."}
        preflight=nano_h3_status()
        if not preflight.get("h3_execute_ready"):
            return {**p,"status":"blocked","preflight":preflight}
    return run("clip",p["task"],"comfyui",["submit",(base/"work/batch.json").relative_to(ROOT).as_posix()],dry_run,["work/batch.json"])


def nano_h3_final_collect(shot_id:Shot,dry_run:bool=True) -> dict:
    """Check or collect an already submitted exact production shot. Never resubmits."""
    task=FINAL_TASKS[shot_id]
    base=TASKROOT/"comfyui"/task
    try:
        r=read_json(base/"submission.json",base)
        pid=str(uuid.UUID(r["prompt_id"]))
    except (ValueError,OSError,KeyError,TypeError):
        return {"task":task,"status":"not-submitted","collected":False}
    if not dry_run and pid not in call(COMFY,"/history/"+pid):
        return {"task":task,"status":"not-ready","collected":False}
    return run("clip",task,"comfyui",["collect",task],dry_run)
