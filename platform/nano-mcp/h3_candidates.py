"""Scoped adapter for the existing audited Windows H3 workflow; no standalone server."""
import hashlib,json,re,subprocess,uuid
import revised_h3
import cockpit_h3
import native_h3 as native
from urllib.parse import urlencode
from pathlib import Path
from motion_candidates import FFMPEG,FFMPEG_SHA

MAX=40*1024*1024
CACHED=None

def adapter(safe,digest):
    return native


def run(operation,shot,confirmed,settings,safe,digest):
    g=adapter(safe,digest)
    if shot not in g.SLOTS:raise ValueError('Choose one of the four approved Scene 01 H3 shot plans')
    if settings['comfy']!=g.COMFY:raise ValueError('This pinned H3 adapter is only approved for the 8188 local profile')
    plan=g.nano_h3_final_plan(shot)
    if operation=='h3_status':
        live=g.nano_h3_status()
        collected_files=bool(plan.pop('generated',False))
        completed=False;prompt_id=None
        if plan.get('submitted'):
            try:
                where=g.TASKROOT/'comfyui'/g.FINAL_TASKS[shot]
                proof=read_doc(where/'submission.json',safe,where)
                prompt_id=str(uuid.UUID(proof['prompt_id']))
                job=g.call(g.COMFY,'/history/'+prompt_id).get(prompt_id,{})
                completed=job.get('status',{}).get('status_str')=='success' and job.get('status',{}).get('completed') is True
            except (ValueError,OSError,KeyError,TypeError):
                pass
        return {"plan":plan,"live":live,"comfy_prompt_id":prompt_id,"execution_completed":completed,
                "collected_files_present":collected_files,"eligible_for_intake_checks":completed and collected_files,
                "queued_by_this_call":False,"formal_candidate_written":False}
    if operation=='h3_submit':
        if not confirmed:raise ValueError('Explicit confirmation is required for local H3 GPU generation')
        return g.nano_h3_final_submit(shot,dry_run=False)
    if operation=='h3_collect':
        if not confirmed:raise ValueError('Confirm collection of the existing H3 job only; never resubmits')
        base=g.TASKROOT/'comfyui'/g.FINAL_TASKS[shot]
        receipt=base/'outputs.json'
        output=base/'output'
        if receipt.exists():
            rows=read_doc(receipt,safe,base)
            if isinstance(rows,list) and rows and all(isinstance(r,dict) and re.fullmatch(r'output/[0-9]+-[A-Za-z0-9_.-]+',r.get('local','')) for r in rows):
                for row in rows:safe(base/row['local'],output,True)
                return {"task":g.FINAL_TASKS[shot],"status":"already-collected","collected_files_present":True,
                        "note":"The next action is registration checks. Existing media and receipts were not changed."}
            raise ValueError('An existing collection receipt is empty or incomplete; do not retry or overwrite')
        if output.exists() and any(output.iterdir()):
            raise ValueError('This task output directory is not empty; collection will not overwrite any output')
        return g.nano_h3_final_collect(shot,dry_run=False)
    raise ValueError('Unknown H3 operation')

def decoded(path,expected,safe,digest,require_unique=False,require_single_tail=False,required_tail_hold=0):
    exe=safe(FFMPEG,FFMPEG.parent,True)
    if digest(exe)!=FFMPEG_SHA:raise ValueError("Trusted FFmpeg SHA changed")
    cmd=[str(exe),'-hide_banner','-nostdin','-xerror','-err_detect','explode','-protocol_whitelist','file','-threads','2',
         '-i',str(path),'-map','0:v:0','-map','0:a:0?','-vf','showinfo','-fps_mode','passthrough','-f','null','-']
    r=subprocess.run(cmd,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=65,creationflags=subprocess.CREATE_NO_WINDOW)
    rows=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)\s+.*?\bs:\s*(\d+)x(\d+)',r.stderr)
    if r.returncode or not re.search('Video: h264',r.stderr) or len(rows)!=expected or any(
        int(n)!=i or abs(float(t)-i/24)>.0001 or (w,h)!=('608','256') for i,(n,t,w,h) in enumerate(rows)):
        raise ValueError('Not a complete H264 608x256 24 Hz H3 output at the exact planned frame count')
    checksums=re.findall(r'(?<![A-Za-z_])checksum:\s*([0-9A-Fa-f]{8})\b',r.stderr)
    if require_unique and (len(checksums)!=expected or len(set(checksums))!=expected):
        raise ValueError('Decoded editorial frames are not all unique')
    hold=1 if require_single_tail else required_tail_hold
    if hold:
        native=expected-hold
        if not (0<hold<expected and len(checksums)==expected and len(set(checksums[:native]))==native and all(v==checksums[native-1] for v in checksums[native:])):
            raise ValueError('Neutral guide must contain the complete unique action and only exact tail clones')
    return {'frames':expected,'width':608,'height':256,'fps':24,'audio':bool(re.search(r'Audio: ',r.stderr)),
            'unique_frame_checksums':len(set(checksums))}

def read_doc(p,safe,root):
    p=safe(p,root,True)
    if p.stat().st_size>8*1024*1024:raise ValueError('H3 receipt exceeds bounds')
    return json.loads(p.read_text(encoding='utf-8-sig'))

import three_picture_h3 as three
import exterior_h3 as exterior

def register(db,story,settings,root,out,safe,digest,formal,now,origin,shot,source_sha,media_sha,purpose,job_id,source_profile=""):
    g=adapter(safe,digest)
    cockpit=source_profile==cockpit_h3.PROFILE
    ext=source_profile==exterior.PROFILE
    pilot=source_profile in three.PROFILES
    if pilot:_,pilot_shot,pilot_native,pilot_padded,_=three.spec(source_profile)
    if ((shot!=pilot_shot) if pilot else ((shot!=cockpit_h3.SHOT) if cockpit else (shot not in g.SLOTS))) or settings['comfy']!=g.COMFY or purpose!='production':
        raise ValueError('Only exact production H3 plans are accepted')
    if source_sha!=formal.get('sha256') or not re.fullmatch(r'[a-f0-9]{64}',media_sha):raise ValueError('Formal script SHA and exact H3 output SHA required')
    revised_plan=None;guide_cmp=None;cab=None
    if ext:
        base,pilot_pid,pilot_item,pilot_seal,pilot_slot,expected_graph=exterior.registration(g,settings,formal,shot,safe,digest,read_doc)
    elif pilot:
        base,pilot_pid,pilot_item,pilot_seal,pilot_slot,expected_graph=three.registration(g,settings,formal,shot,safe,digest,read_doc,source_profile)
    elif cockpit:
        base,cab,guide_cmp=cockpit_h3.cooked(g,settings,formal,shot,read_doc,safe,digest,decoded)
    elif source_profile==revised_h3.KEY:
        base,revised_plan,guide_cmp=revised_h3.validate(db,story,g,settings,root,out,safe,digest,formal,now,origin,shot,read_doc,decoded)
    elif not source_profile or source_profile=="r6-original":
        base=g.final_frame_record(shot,verify_upload=True)
    else:raise ValueError("Unknown H3 production source profile")
    base=safe(base,root)
    submission=read_doc(base/'submission.json',safe,base)
    pid=str(uuid.UUID(submission['prompt_id']))
    if job_id!=pid:raise ValueError('Supply actual H3 ComfyUI prompt UUID, not Nano native job ID')
    execution=read_doc(base/'execution.json',safe,base)
    if execution.get('endpoint')!=g.COMFY:raise ValueError('H3 execution was not recorded on the pinned endpoint')
    local_graph=read_doc(base/'workflow.json',safe,base)
    item=g.call(g.COMFY,'/history/'+pid).get(pid)
    if not item or item.get('status',{}).get('status_str')!='success' or item['status'].get('completed') is not True:
        raise ValueError('No completed successful local ComfyUI H3 history')
    live=item.get('prompt')
    if not isinstance(live,list) or len(live)<3 or live[2]!=local_graph:
        raise ValueError('ComfyUI history graph does not match locally recorded executed graph')
    if pilot or ext:
        if pid!=pilot_pid or item!=pilot_item or local_graph!=expected_graph:
            raise ValueError('Three-picture receipt differs from live graph')
        inputs=None
    else:
        # Every executable node must be on the previously pinned canonical H3 graph.
        canonical=read_doc(g.GRAPH,safe,g.GRAPH.parent)
        if set(local_graph)!=set(canonical) or any(local_graph[k].get('class_type')!=canonical[k].get('class_type') for k in canonical):
            raise ValueError('Executed graph does not have the approved H3 node topology')
        inputs=read_doc(base/'work/input-receipt.json',safe,base)
        args=read_doc(base/'work/batch.json',safe,base)['jobs'][0]['parameters']
        definition=read_doc(g.DEFINITION,safe,g.DEFINITION.parent)
        # Check all graph inputs and fixed link topology using scoped definition bindings.
        bindings=definition.get('bindings')
        if not isinstance(bindings,dict):raise ValueError('Unknown canonical graph parameter mapping')
        expected={k:{'class_type':v['class_type'],'inputs':dict(v['inputs'])} for k,v in canonical.items()}
        for arg, binding in bindings.items():
            if arg not in args:continue
            for link in binding if isinstance(binding,list) else [binding]:
                if not isinstance(link,dict) or not {'node','input'}.issubset(link):raise ValueError('Unknown exact H3 parameter mapping')
                expected[str(link['node'])]['inputs'][link['input']]=args[arg]
        for k,v in expected.items():
            if v['inputs']!=local_graph[k].get('inputs'):
                raise ValueError('Executed H3 graph may differ from approved job parameters')
    candidates=read_doc(base/'outputs.json',safe,base)
    chosen=None
    for outrow in candidates:
        rel=outrow.get('local','')
        if not re.fullmatch(r'output/[0-9]+-[A-Za-z0-9_.-]+\.mp4',rel):continue
        p=safe(base/rel,base/'output',True)
        if p.stat().st_size<=MAX and digest(p)==media_sha:
            if chosen:raise ValueError('Ambiguous H3 output SHA')
            chosen=(outrow,p)
    if not chosen:raise ValueError('No collected H3 MP4 with the exact provided SHA')
    row,p=chosen
    remote=row['remote'];n=remote.get('filename','');folder=remote.get('subfolder','')
    if remote.get('type')!='output' or not re.fullmatch(r'[A-Za-z0-9_.-]+\.mp4',n) or not re.fullmatch(r'[A-Za-z0-9_/-]*',folder):
        raise ValueError('Scoped ComfyUI receipt contains invalid output locator')
    node=item.get('outputs',{}).get(str(row['node']),{})
    if not any(remote in lst for lst in node.values() if isinstance(lst,list)):raise ValueError('Output is absent from this completed prompt history')
    h=hashlib.sha256()
    with g.opener.open(g.COMFY+'/view?'+urlencode({'filename':n,'subfolder':folder,'type':'output'}),timeout=10) as rr:
        nbytes=0
        for chunk in iter(lambda:rr.read(1024*1024),b''):
            nbytes+=len(chunk)
            if nbytes>MAX:raise ValueError('Output bytes exceed approved cap')
            h.update(chunk)
    if h.hexdigest()!=media_sha:raise ValueError('Collected output differs from live ComfyUI bytes')
    if ext:
        first,last,generated=exterior.SLOTS[shot];native=last-first
    elif pilot:native,generated=pilot_native,pilot_padded
    elif cab:native,generated=cockpit_h3.NATIVE,cockpit_h3.PADDED
    elif revised_plan:native,generated=revised_plan['native_frames'],revised_plan['h3_frames']
    else:native,generated,_=g.SLOTS[shot]
    f=pilot_slot if (pilot or ext) else ({'id':cockpit_h3.SHOT,'in_frame':0,'out_frame_exclusive':cockpit_h3.NATIVE,'frames':cockpit_h3.NATIVE} if cab else next(x for x in formal['shots'] if x['id']==shot))
    if f['frames']!=native:raise ValueError('H3 shot frame count not tied to formal scene')
    raw_info=decoded(p,generated,safe,digest)
    key=uuid.uuid5(uuid.NAMESPACE_URL,'nano-h3:'+shot+':'+pid+':'+media_sha).hex
    db.execute('BEGIN IMMEDIATE')
    existing=story.lookup(db,key)
    if existing:return story.get(db,existing,out,safe,origin)
    target_root=out(settings['output'])
    rel=f'nano-h3-{key}/{shot.lower()}-conformed.mp4'
    target=safe(target_root/rel,target_root if target_root.exists() else target_root.parent)
    target_root.mkdir(exist_ok=True);target.parent.mkdir(exist_ok=False)
    exe=safe(FFMPEG,FFMPEG.parent,True)
    if digest(exe)!=FFMPEG_SHA:raise ValueError('Trusted FFmpeg bytes changed')
    # Frame-accurate leading trim, no synthetic frame/audio generation. Original remains in native task.
    cmd=[str(exe),'-v','error','-xerror','-nostdin','-n','-protocol_whitelist','file','-threads','2','-i',str(p),
         '-map','0:v:0','-map','0:a:0?','-t',f'{native/24:.6f}','-c:v','libx264','-preset','veryfast','-crf','15','-threads','2','-c:a','aac',
         '-movflags','+faststart', str(target)]
    r=subprocess.run(cmd,capture_output=True,timeout=100,creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode:raise ValueError('Formal leading-frame conform failed. Original native MP4 was not changed.')
    decoded(target,native,safe,digest)
    sha=digest(target)
    proof={'engine':'local ComfyUI MiniMax H3','prompt_id':pid,'source_profile':source_profile or 'r6-original','source_revision':'Cockpit R03 / v001' if cab else (revised_plan['shot_version']+' / v001' if revised_plan else (('Four-second three-picture cockpit' if source_profile==three.CAB4 else 'Three-picture pilot') if pilot else ('Exterior independently locked reshoot' if ext else 'R6 / v001'))),'white_model_sha256':(pilot_seal['guide'] if (pilot or ext) else inputs['sha256'][f'inputs/{shot.lower()}-clay-{generated:03d}f.mp4']),
           'first_frame_sha256':(pilot_seal['f0'] if (pilot or ext) else inputs['approved_first_frame_sha256']),'workflow_sha256':digest(g.GRAPH),'executed_graph_sha256':digest(base/'workflow.json'),
           'raw_sha256':media_sha,'raw_path':p.relative_to(root).as_posix(),'raw_decoded':raw_info,'tail_trim_frames':generated-native}
    if pilot:
        proof.update(preview_only=True,eligible_for_reel=False,
                     ordered_picture_sha256=[pilot_seal[k] for k in ('f0','identity_a','identity_b')],
                     pilot_input_approval_sha256=pilot_seal['approval'],pilot_prompt_sha256=pilot_seal['prompt'])
    if ext:proof.update(reshoot_input_approval_sha256=pilot_seal['approval'],source_workpiece_sha256=pilot_seal['workpiece'],neutral_native_sha256=pilot_seal['native'],output_pending_content_review=True)
    if revised_plan:
        proof.update(motion_candidate_id=revised_h3.MOTION_ID,motion_candidate_sha256=revised_h3.MOTION_SHA,source_shot_sha256=revised_plan["source_sha256"],
                     source_blend_sha256=revised_plan["source_blend_sha256"],neutral_native_sha256=revised_plan["gray_source_pins"]["native"],guide_inspection=guide_cmp,
                     board_id=revised_h3.BOARD_ID,board_sha256=revised_h3.BOARD_SHA)
    if cab:
        proof.update(source_blend_sha256=inputs['source_animation_sha256'],source_gray_receipt_sha256=inputs['source_gray_receipt_sha256'],
                     source_speech_timing_sha256=inputs['source_timing_sha256'],guide_inspection=guide_cmp,
                     dialogue_stage='Generated audio requires independent same-SHA original-dialogue review')
    item=dict(id=key,category='shot',purpose='production',title=f'{shot} · H3 生成候选 · '+(('驾驶舱 R03' if cab else revised_plan['shot_version']) if (cab or revised_plan) else '旧 R6')+' （待审核）',scene='act01/scene02' if cab or (pilot and shot=='S02-03') else 'act01/scene01',workflow=0,revision=1,
              official_source=formal['id'],source_sha256=source_sha,shots=[{**{k:f[k] for k in ('id','in_frame','out_frame_exclusive','frames')},
              'clip_in_frame':0,'clip_out_frame_exclusive':native}],fps=formal['fps'],duration=native/24,dimensions=[608,256],
              predecessor=None,upstream={'id':revised_h3.MOTION_ID,'sha256':revised_h3.MOTION_SHA,'category':'previs','revision':3} if revised_plan else None,prompt='',h3_provenance=proof,relative_path=rel,mime='video/mp4',size=target.stat().st_size,
              sha256=sha,created_at=now(),output_config_revision=settings['revision'],formal_asset_written=False)
    if pilot:item['title']=f'{shot} · {native/24:g}s three-picture H3 review draft (not a release shot)'
    if ext:item['title']=f'{shot} · exterior H3 reshoot · pending independent review'
    (target.parent/'manifest.json').write_text(json.dumps(item,ensure_ascii=False,indent=2),encoding='utf8')
    db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(key,json.dumps(item,ensure_ascii=False),str(target_root)))
    db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(key,item['title'],'shot',rel,str(target_root),sha,item['size'],'video/mp4','Local MiniMax H3 output; pending content review; not adopted'))
    return story.get(db,story.lookup(db,key),out,safe,origin)
