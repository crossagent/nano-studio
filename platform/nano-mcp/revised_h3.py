from runtime_config import binding, relative, slug
from runtime_config import pin, executable, RUNTIME
"""Revision-scoped H3 guidance for the two independently approved Blender shots."""
import hashlib,json,re,struct,subprocess
from pathlib import Path
from urllib.parse import urlencode
from motion_candidates import FFMPEG,FFMPEG_SHA

KEY='director-motion-v03'
MOTION_ID=pin('cockpit_profile.exterior_id')
MOTION_SHA=pin('cockpit_profile.exterior_sha')
BOARD_ID=pin('revised_h3.board_id')
BOARD_SHA=pin('revised_h3.board_sha')
FORMAL_SHA=pin('cockpit_profile.formal_sha')
PROOF_SHA=pin('motion_candidates.prov_sha')
ROOT_MOTION=relative('motion_task_root','local/unconfigured/motion')
SHA_GRAPH='fdd832b2899b01eea1a6d143f81e3f113d0c9e7ba6541eef5fe5c5f63946f631'
SHA_DEF='eeccc9aa957793c80a3043080c0155e233dc4c569e20325e0ecb16ec7a29ab39'
SLOTS={
 'S01-030':('V02',228,300,73,binding("seed_director_030",113),pin('revised_h3.bound_13')),
 'S01-040':('V03',300,432,141,binding("seed_director_040",114),pin('revised_h3.bound_14')),
}
CLAY_ROOT=relative('revised_clay_root','local/unconfigured/neutral')
# Populate these exact hashes only after the two original render receipts have been inspected.
CLAY_PINS={'S01-030': {
 'camera':pin('revised_h3.bound_15'),
 'receipt':pin('revised_h3.bound_16'),
 'native':pin('revised_h3.bound_17'),
 'video':pin('revised_h3.bound_18'),
 'clay_f0':pin('revised_h3.bound_19'),
 }, 'S01-040': {
 'camera':pin('revised_h3.bound_20'),
 'receipt':pin('revised_h3.bound_21'),
 'native':pin('revised_h3.bound_22'),
 'video':pin('revised_h3.bound_23'),
 'clay_f0':pin('revised_h3.bound_24'),
 }}
CAP=48*1024*1024
EXACT_TRANSFORM='full-frame-lanczos-resize-repeat-last'

def specification(shot,root):
    if shot not in SLOTS:raise ValueError('Revised H3 profile currently supports only S01-030 V02 / S01-040 V03')
    rev,start,stop,count,seed,sha=SLOTS[shot]
    slug=shot.lower();ver=rev.lower();task=binding('director_task_'+shot[-3:],'unconfigured-director-'+shot[-3:])
    if not re.fullmatch(r'[a-z0-9-]+',task):raise ValueError('Invalid configured revised task ID')
    src=ROOT_MOTION/'output'/ver/f'{slug}-motion-{ver}.mp4'
    files={'first_frame':f'inputs/{slug}-first-frame-approved.png','clay_f0':f'inputs/{slug}-clay-f0.png',
           'video':f'inputs/{slug}-clay-{count:03d}f.mp4','prompt':f'inputs/{slug}-prompt.txt'}
    return {'profile':KEY,'task':task,'root':root/relative('project_tasks_dir','local/unconfigured/tasks')/'comfyui'/task,'shot':shot,'shot_version':rev,
            'scene_in_frame':start,'scene_out_frame_exclusive':stop,'native_frames':stop-start,'h3_frames':count,
            'trim_tail_frames':count-(stop-start),'seed':seed,'steps':20,'source_path':src.as_posix(),'source_sha256':sha,
            'source_blend':(ROOT_MOTION/relative('source_director_blend','work/director.blend')).as_posix(),'source_blend_sha256':pin('revised_h3.bound_25'),'files':files,
            'formal_source_sha256':FORMAL_SHA,'motion_candidate_id':MOTION_ID,'motion_candidate_sha256':MOTION_SHA,
            'board_id':BOARD_ID,'board_sha256':BOARD_SHA,'transform':EXACT_TRANSFORM,'gray_source_pins':(CLAY_PINS.get(shot) if all(CLAY_PINS.get(shot,{}).values()) else None)}

def public(plan):
    return {k:v for k,v in plan.items() if k!='root'}

def required(p):
    return ['work/batch.json','work/input-receipt.json','work/first-frame-approval.json',*p['files'].values()]

def clip_mono(path,safe,digest):
    bin=safe(FFMPEG,FFMPEG.parent,True)
    if digest(bin)!=FFMPEG_SHA:raise ValueError('Trusted FFmpeg changed')
    cmd=[str(bin),'-nostdin','-v','error','-xerror','-protocol_whitelist','file','-threads','2','-i',str(path),
         '-map','0:v:0','-vf','scale=80:32:flags=area,format=gray','-fps_mode','passthrough','-f','rawvideo','-']
    r=subprocess.run(cmd,capture_output=True,timeout=38,creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode or len(r.stdout)>158*2560 or len(r.stdout)%2560:raise ValueError('Guide-to-original image inspection failed')
    return [r.stdout[i:i+2560] for i in range(0,len(r.stdout),2560)]

def visual_gate(src,guide,f0,plan,safe,digest):
    a=clip_mono(src,safe,digest);b=clip_mono(guide,safe,digest);c=clip_mono(f0,safe,digest)
    n=plan['native_frames']
    if (len(a),len(b),len(c))!=(n,plan['h3_frames'],1):raise ValueError('Guide native length, pad, or reference still does not match the slot')
    def mad(a,b):return sum(abs(x-y) for x,y in zip(a,b))/len(a)
    drift=max(mad(x,y) for x,y in zip(a,b[:n]))
    tail=max(mad(b[n-1],y) for y in b[n:])
    start=mad(b[0],c[0])
    # Ancillary normalized-luma check, not a substitute for review or full SHA pins.
    if drift>8 or tail>3 or start>6:raise ValueError('Guide does not follow the accepted shot framing/timing or repeated-tail rule')
    return {'max_source_guide_luma_mad':round(drift,3),'max_pad_mad':round(tail,3),'guide_vs_native_f0_mad':round(start,3)}

def validate(db,story,g,settings,root,out,safe,digest,formal,now,origin,shot,read_doc,decoded,verify_upload=True):
    p=specification(shot,root);base=safe(p['root'],root)
    if settings['comfy']!=g.COMFY or formal.get('sha256')!=FORMAL_SHA:raise ValueError('Formal source or ComfyUI loopback profile changed')
    row=story.lookup(db,MOTION_ID)
    if not row:raise ValueError('Approved v03 motion candidate missing from Nano')
    motion=story.get(db,row,out,safe,origin)
    if (motion['sha256'],motion['source_sha256'],motion['mime'],motion['upstream']['id'],motion['upstream']['sha256'])!=(MOTION_SHA,FORMAL_SHA,'video/mp4',BOARD_ID,BOARD_SHA):
        raise ValueError('Candidate is not the approved v03 motion and exact board chain')
    verdict=next((r for r in motion['history'] if r['shot']==shot),None)
    f=next((s for s in formal['shots'] if s['id']==shot),None)
    if not verdict or verdict['action']!='approve' or verdict['sha']!=MOTION_SHA or not f or (f['in_frame'],f['out_frame_exclusive'])!=(p['scene_in_frame'],p['scene_out_frame_exclusive']):
        raise ValueError('The exact production motion shot has no current independent approval')
    if digest(safe(root/ROOT_MOTION/relative('motion_manifest_file','motion-provenance.json'),root/ROOT_MOTION,True))!=PROOF_SHA:
        raise ValueError('Revised source proof has changed')
    src=safe(root/p['source_path'],root/ROOT_MOTION,True)
    blend=safe(root/p['source_blend'],root/ROOT_MOTION,True)
    if digest(src)!=p['source_sha256'] or digest(blend)!=p['source_blend_sha256']:
        raise ValueError('Revised native MP4 or Blender source has changed')
    seal=CLAY_PINS.get(shot)
    if not seal:raise ValueError('New neutral gray render receipt is not pinned yet')
    grays=safe(root/CLAY_ROOT/'output',root/CLAY_ROOT)
    slug=shot.lower(); n=p['h3_frames']
    camera_name='camera-source-check-s01-040.json' if shot=='S01-040' else 'camera-source-check.json'
    gray_paths={'camera':root/CLAY_ROOT/camera_name,'receipt':grays/f'{slug}-h3-clay-receipt.json',
                'native':grays/f'{slug}-clay-native.mp4','video':grays/f'{slug}-h3-clay-{n:03d}f.mp4','clay_f0':grays/f'{slug}-h3-clay-f0.png'}
    for k,x in gray_paths.items():
        if digest(safe(x,root/CLAY_ROOT,True))!=seal[k]:raise ValueError('Accepted neutral gray bundle bytes changed')
    source_receipt=read_doc(gray_paths['receipt'],safe,root/CLAY_ROOT)
    source_camera=read_doc(gray_paths['camera'],safe,root/CLAY_ROOT)
    if (source_receipt.get('shot'),source_receipt.get('native_frame_count'),source_receipt.get('padded_frames'),
        source_receipt.get('carrier_resolution'),source_receipt.get('fps'),source_receipt.get('latest_motion_source_sha256'))!=(
            shot,p['native_frames'],p['h3_frames'],[608,256],24,p['source_blend_sha256']):
        raise ValueError('Native neutral receipt does not match formal shot setup')
    if source_camera.get('sha256')!=p['source_blend_sha256'] or any(
        source_receipt.get('sha256',{}).get(gray_paths[k].name)!=seal[k] for k in ('camera','native','video','clay_f0')):
        raise ValueError('Neutral receipt or camera record does not attest to pinned source bytes')
    receipt=read_doc(base/'work/input-receipt.json',safe,base)
    approval=read_doc(base/'work/first-frame-approval.json',safe,base)
    batch=read_doc(base/'work/batch.json',safe,base)
    identity={'schema':1,'task':p['task'],'shot':shot,'profile':KEY,'revision':p['shot_version'],
              'formal_source_sha256':FORMAL_SHA,'source_motion_id':MOTION_ID,'source_motion_sha256':MOTION_SHA,
              'source_shot_sha256':p['source_sha256'],'source_blend_sha256':p['source_blend_sha256'],'board_sha256':BOARD_SHA,
              'scene_in_frame':p['scene_in_frame'],'scene_out_frame_exclusive':p['scene_out_frame_exclusive'],'neutral_native_sha256':seal['native'],'neutral_receipt_sha256':seal['receipt']}
    if any(receipt.get(k)!=v for k,v in identity.items()) or receipt.get('mode')!='production' or receipt.get('transform')!=EXACT_TRANSFORM:
        raise ValueError('The revised production receipt is not tied to the exact accepted shot and guide transform')
    if any(approval.get(k)!=v for k,v in identity.items()) or approval.get('verdict')!='approved' or approval.get('source')!='local-reviewed-first-frame' or approval.get('approved_first_frame')!=p['files']['first_frame']:
        raise ValueError('Independent approved photoreal F0 for the revised source is missing')
    if len(str(approval.get('review_note','')).strip())<12:raise ValueError('Record real independent F0 review note')
    paths={k:safe(base/x,base/'inputs',True) for k,x in p['files'].items()}
    if any(f.stat().st_size>CAP for f in paths.values()):raise ValueError('Revised task file exceeds cap')
    hashes={k:digest(f) for k,f in paths.items()}
    if hashes['video']!=seal['video'] or hashes['clay_f0']!=seal['clay_f0']:raise ValueError('Uploaded guide/F0 are not from the pinned revised neutral render')
    with paths['first_frame'].open('rb') as infile:
        header=infile.read(24)
    if (len(header)!=24 or header[:8]!=b'\x89PNG\r\n\x1a\n' or header[12:16]!=b'IHDR'
        or struct.unpack_from('>II',header,16)!=(608,256) or hashes['first_frame']==hashes['clay_f0']):
        raise ValueError('Approved look F0 must be a distinct 608x256 PNG, not the gray carrier F0')

    if any(receipt.get('sha256',{}).get(p['files'][k])!=h for k,h in hashes.items()) or approval.get('sha256')!=hashes['first_frame'] or approval.get('clay_f0_sha256')!=hashes['clay_f0'] or receipt.get('approved_first_frame_sha256')!=hashes['first_frame']:
        raise ValueError('Revised guide/F0 paths no longer match their approved input SHA')
    if set(batch)!= {'workflow','definition','jobs'} or len(batch['jobs'])!=1:raise ValueError('One exact revised task is allowed')
    for k,locked,h in [('workflow',g.GRAPH,SHA_GRAPH),('definition',g.DEFINITION,SHA_DEF)]:
        if (base/'work'/batch[k]).resolve()!=locked.resolve() or digest(safe(locked,root/'platform/comfyui/workflows',True))!=h:
            raise ValueError('Canonical H3 workflow changed')
    job=batch['jobs'][0]
    if set(job)-{'task','parameters','requirements'} or job['task']!=p['task']:raise ValueError('Refuse cross-task workflow or extra overrides')
    params=job['parameters'];expected={'ref_image_size':'match','start_frame':0,'frame_idx':0,'steps':20,'width':608,'height':256,
         'length':p['h3_frames'],'frames':p['h3_frames'],'seed':p['seed'],'prefix':'studio/'+p['task']}
    for k,ext in [('video','mp4'),('first_frame','png')]:
        expected[k]=f'nano-{shot.lower()}-{hashes[k][:24]}.{ext}'
        if receipt.get(k)!=expected[k]:raise ValueError('Uploaded input locator does not match hash')
    prompt=paths['prompt'].read_text(encoding='utf-8-sig').strip()
    if not prompt or len(prompt)>12000:raise ValueError('Prompt missing or too long')
    expected['prompt']=prompt
    if params!=expected:raise ValueError('Revised task parameters differ from pinned limits')
    comparison=None
    if verify_upload:
        if len(clip_mono(paths['first_frame'],safe,digest))!=1:raise ValueError('Approved PNG fails complete local decode')
        decoded(paths['video'],p['h3_frames'],safe,digest)
        comparison=visual_gate(gray_paths['native'],paths['video'],paths['clay_f0'],p,safe,digest)
        for k in ('video','first_frame'):
            h=hashlib.sha256()
            with g.opener.open(g.COMFY+'/view?'+urlencode({'filename':expected[k],'type':'input'}),timeout=9) as stream:
                total=0
                for data in iter(lambda:stream.read(1024*1024),b''):
                    total+=len(data)
                    if total>CAP:raise ValueError('Uploaded guide input exceeds cap')
                    h.update(data)
            if h.hexdigest()!=hashes[k]:raise ValueError('Uploaded ComfyUI input SHA differs')
    return base,p,comparison

def operate(operation,db,story,g,settings,root,out,safe,digest,formal,now,origin,shot,confirmed,read_doc,decoded):
    p=specification(shot,root);base=p['root']
    if settings['comfy']!=g.COMFY:raise ValueError('This revised H3 profile uses only the pinned 8188 endpoint')
    missing=[k for k in required(p) if not (base/k).is_file()]
    plan={**public(p),'missing':missing,'submitted':(base/'submission.json').is_file(),'status':'waiting-approval-and-inputs',
          'collected_files_present':(base/'outputs.json').is_file()}
    if operation=='h3_status':
        live=g.nano_h3_status()
        completed=False;prompt_id=None
        if plan['submitted']:
            try:
                import uuid
                prompt_id=str(uuid.UUID(read_doc(base/'submission.json',safe,base)['prompt_id']))
                job=g.call(g.COMFY,'/history/'+prompt_id).get(prompt_id,{})
                completed=job.get('status',{}).get('status_str')=='success' and job.get('status',{}).get('completed') is True
            except (ValueError,OSError,KeyError,TypeError):
                pass
        if not missing and p['gray_source_pins']:
            try:
                validate(db,story,g,settings,root,out,safe,digest,formal,now,origin,shot,read_doc,decoded,verify_upload=False)
                plan['status']='formal-manifest-checked'
            except (OSError,ValueError,KeyError,TypeError) as exc:plan['blocked']=str(exc)
        return {'plan':plan,'live':live,'comfy_prompt_id':prompt_id,'execution_completed':completed,
                'collected_files_present':plan['collected_files_present'],'queued_by_this_call':False,'formal_candidate_written':False}
    if not confirmed:raise ValueError('Explicit confirmation is required for revised H3 submission or collection')
    if operation=='h3_submit':
        if missing:raise ValueError('Revised shot missing independently approved F0 or exact guide receipts')
        if any((base/x).exists() for x in ('execution.json','submission.json')):raise ValueError('Existing or unresolved revised submission; never resubmit')
        base,_,_=validate(db,story,g,settings,root,out,safe,digest,formal,now,origin,shot,read_doc,decoded)
        live=g.nano_h3_status()
        if not live.get('h3_execute_ready'):return {'plan':plan,'status':'blocked','live':live,'submitted':False}
        return g.run('clip',p['task'],'comfyui',['submit',(base/'work/batch.json').relative_to(root).as_posix()],False,['work/batch.json'])
    if operation=='h3_collect':
        import uuid
        if not (base/'submission.json').is_file():return {'status':'not-submitted','collected':False}
        pid=str(uuid.UUID(read_doc(base/'submission.json',safe,base)['prompt_id']))
        row=g.call(g.COMFY,'/history/'+pid).get(pid,{})
        if row.get('status',{}).get('status_str')!='success' or row['status'].get('completed') is not True:
            return {'status':'not-completed-successfully','collected':False}
        receipt=base/'outputs.json'; output=base/'output'
        if receipt.exists():
            rows=read_doc(receipt,safe,base)
            if not rows or any(not re.fullmatch(r'output/[0-9]+-[A-Za-z0-9_.-]+',r.get('local','')) for r in rows):
                raise ValueError('Existing output receipt incomplete; no overwrite')
            for r in rows:safe(base/r['local'],output,True)
            return {'status':'already-collected','collected_files_present':True}
        if output.exists() and any(output.iterdir()):raise ValueError('Existing output files; no overwrite')
        return g.run('clip',p['task'],'comfyui',['collect',p['task']],False)
    raise ValueError('Unknown revised H3 operation')
