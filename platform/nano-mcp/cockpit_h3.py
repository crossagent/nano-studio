"""Closed Scene 02 Shot 03 H3 profile. All instance bindings and approval bytes are local."""
import base64,json,re,uuid
from pathlib import Path
from urllib.parse import urlencode
from runtime_config import binding,relative,slug,pin
from story_candidates import PNG_MAX,png_bytes
from h3_preparation import MAX
from revised_h3 import SHA_GRAPH,SHA_DEF,visual_gate

PROFILE='cockpit-sync-r03'
SHOT='S02-03'
NATIVE=96
PADDED=107
TASK=slug('cockpit_sync_task','unconfigured-cockpit-sync')
SEED=binding('cockpit_sync_seed',303)
SOURCE_ROOT=relative('cockpit_sync_source_root','local/unconfigured/cockpit-sync')
SOURCES={
  'animation':relative('cockpit_sync_animation_file','work/approved-motion.blend'),
  'speech_timing':relative('cockpit_sync_timing_file','motion-timing.json'),
  'camera':relative('cockpit_sync_camera_file','camera.json'),
  'receipt':relative('cockpit_sync_gray_receipt','output/guide-receipt.json'),
  'native':relative('cockpit_sync_native_gray','output/native-guide.mp4'),
  'video':relative('cockpit_sync_padded_guide','output/padded-guide.mp4'),
  'clay_f0':relative('cockpit_sync_clay_f0','output/gray-f0.png'),
}
KEYS={k:'cockpit_sync.'+k for k in SOURCES}
FILES={'first_frame':'inputs/s02-03-first-frame-approved.png','clay_f0':'inputs/s02-03-clay-f0.png',
       'video':'inputs/s02-03-clay-107f.mp4','prompt':'inputs/s02-03-prompt.txt'}

def inspect(g,settings,doc,shot,read_doc,safe,digest):
    if shot!=SHOT or settings['comfy']!=g.COMFY:raise ValueError('Cockpit execution permits only the exact bound Scene 02 Shot 03 on the loopback profile')
    p={k:pin(v) for k,v in KEYS.items()}
    base=g.TASKROOT/'comfyui'/TASK
    needed=['task.json','work/first-frame-approval.json',*FILES.values()]
    missing=[x for x in needed if not (base/x).is_file()]
    info=dict(task=TASK,shot=SHOT,source_profile=PROFILE,revision='R03',scene='act01/scene02',native_frames=NATIVE,
              planned_frames=PADDED,scene_in_frame=0,scene_out_frame_exclusive=NATIVE,reel_in_frame=432,reel_out_frame_exclusive=528,
              missing=missing,source_seal_present=all(p.values()),submitted=False,generated=False,
              dialogue='requires review of actual generated audio; temporary performance reference is never approved dialogue')
    if TASK.startswith('unconfigured-') or not all(p.values()) or missing:return info,None
    if not doc.get('sha256') or not doc.get('cockpit_dialogue'):raise ValueError('Official scene text and timing scope unavailable')
    base=g.safe_dir(base,g.TASKROOT/'comfyui')
    actual={k:safe(g.ROOT/SOURCE_ROOT/q,g.ROOT/SOURCE_ROOT,True) for k,q in SOURCES.items()}
    if any(digest(q)!=p[k] for k,q in actual.items()):raise ValueError('Sealed cockpit source/guide/receipts changed')
    gray=read_doc(actual['receipt'],safe,g.ROOT/SOURCE_ROOT)
    camera=read_doc(actual['camera'],safe,g.ROOT/SOURCE_ROOT)
    if (gray.get('shot'),gray.get('fps'),gray.get('native_frame_count'),gray.get('padded_frames'),gray.get('carrier_resolution'),gray.get('latest_motion_source_sha256'))!=(SHOT,24,NATIVE,PADDED,[608,256],p['animation']):
        raise ValueError('Cockpit source receipt is not the exact 96/107f guide')
    timing=read_doc(actual['speech_timing'],safe,g.ROOT/SOURCE_ROOT)
    if (camera.get('start'),camera.get('end'),camera.get('native_frames'),camera.get('h3_frames'),camera.get('fps'))!=(433,528,96,107,24):
        raise ValueError('Cabin evaluation is bound to the formal cross-scene source frame range')
    if timing.get('motion_new_sha256')!=p['animation'] or timing.get(binding('cockpit_sync_action_lock_field','camera_and_action_match_confirmed')) is not True:
        raise ValueError('The approved neutral guide is not tied to the independently checked revised action timing')
    if camera.get('sha256')!=p['animation'] or any(gray.get('sha256',{}).get(actual[k].name)!=p[k] for k in ('camera','native','video','clay_f0')):
        raise ValueError('Cockpit camera lock and independent neutral receipt do not agree')
    taskdoc=read_doc(base/'task.json',safe,base)
    if taskdoc.get('schema')!=1 or taskdoc.get('domain')!='clip':raise ValueError('Cockpit must be its own canonical clip task')
    identity=dict(schema=1,task=TASK,shot=SHOT,profile=PROFILE,revision='R03',source_sha256=doc['sha256'],source_animation_sha256=p['animation'],
                  source_gray_receipt_sha256=p['receipt'],source_timing_sha256=p['speech_timing'],scene_in_frame=0,scene_out_frame_exclusive=NATIVE)
    a=read_doc(base/'work/first-frame-approval.json',safe,base)
    if any(a.get(k)!=v for k,v in identity.items()) or (a.get('verdict'),a.get('source'),a.get('approved_first_frame'))!=('approved','local-reviewed-first-frame',FILES['first_frame']):
        raise ValueError('Need independent same-motion R03 appearance approval on the fixed cockpit scope')
    if not isinstance(a.get('review_note'),str) or len(a['review_note'].strip())<12:
        raise ValueError('Record actual independent appearance approval notes')
    data={k:safe(base/f,base/'inputs',True) for k,f in FILES.items()}
    if any(not 1<=q.stat().st_size<=MAX for q in data.values()):raise ValueError('Cockpit task input exceeds bounds')
    sha={k:digest(q) for k,q in data.items()}
    if (sha['video'],sha['clay_f0'],sha['first_frame'],a.get('clay_f0_sha256'))!=(p['video'],p['clay_f0'],a.get('sha256'),p['clay_f0']) or sha['first_frame']==p['clay_f0']:
        raise ValueError('Cockpit guide or first frame does not match the independent approval')
    if data['first_frame'].stat().st_size>PNG_MAX:raise ValueError('Approved cockpit PNG exceeds parser limit')
    _,w,h=png_bytes(base64.b64encode(data['first_frame'].read_bytes()).decode('ascii'))
    if (w,h)!=(608,256):raise ValueError('Approved cockpit PNG must decode to 608x256')
    prompt=data['prompt'].read_text(encoding='utf-8-sig').strip()
    if not prompt or len(prompt)>12000 or doc['cockpit_dialogue'] not in prompt:
        raise ValueError('Scoped prompt must include the exact official cockpit dialogue text')
    graph=g.local_file(g.GRAPH,g.ROOT/'platform/comfyui/workflows')
    definition=g.local_file(g.DEFINITION,g.ROOT/'platform/comfyui/workflows')
    if digest(graph)!=SHA_GRAPH or digest(definition)!=SHA_DEF:raise ValueError('Canonical H3 workflow changed')
    info.update(source_sha256=doc['sha256'],approved_first_frame_sha256=sha['first_frame'],guide_sha256=sha['video'])
    return info,(base,FILES,data,sha,prompt,graph,definition,SEED,identity,actual)

def cooked(g,settings,doc,shot,read_doc,safe,digest,decode,upload=True):
    info,x=inspect(g,settings,doc,shot,read_doc,safe,digest)
    if x is None:raise ValueError('Cockpit first-frame approval, sealed source or formal task is incomplete')
    base,files,data,sha,prompt,graph,definition,seed,identity,original=x
    receipt=read_doc(base/'work/input-receipt.json',safe,base)
    if any(receipt.get(k)!=v for k,v in identity.items()) or receipt.get('mode')!='production' or receipt.get('approved_first_frame_sha256')!=sha['first_frame']:
        raise ValueError('Cockpit input receipt differs from current source/approval scope')
    if any(receipt.get('sha256',{}).get(files[k])!=x for k,x in sha.items()):raise ValueError('Exact cockpit input checksum mismatch')
    batch=read_doc(base/'work/batch.json',safe,base)
    if set(batch)!= {'workflow','definition','jobs'} or len(batch['jobs'])!=1:
        raise ValueError('The cabin manifest must have exactly one job')
    if (base/'work'/batch['workflow']).resolve()!=graph or (base/'work'/batch['definition']).resolve()!=definition:
        raise ValueError('Unexpected cabin graph reference')
    job=batch['jobs'][0]
    if job.get('task')!=TASK or set(job)-{'task','parameters','requirements'}:raise ValueError('Out of scope cabin batch')
    remote={'first_frame':f'nano-{SHOT.lower()}-{sha["first_frame"][:24]}.png','video':f'nano-{SHOT.lower()}-{sha["video"][:24]}.mp4'}
    expected=dict(ref_image_size='match',start_frame=0,frame_idx=0,steps=20,width=608,height=256,length=PADDED,frames=PADDED,
                  seed=seed,prefix='studio/'+TASK,prompt=prompt,**remote)
    if job.get('parameters')!=expected or any(receipt.get(k)!=x for k,x in remote.items()):
        raise ValueError('Only immutable cabin parameters permitted')
    assessment=None
    if upload:
        from h3_preparation import lookup_remote
        if any(lookup_remote(g,x)!=sha[k] for k,x in remote.items()):raise ValueError('Real cabin input bytes unavailable on loopback ComfyUI')
        decode(data['video'],PADDED,safe,digest)
        assessment=visual_gate(original['native'],data['video'],data['clay_f0'],{'native_frames':NATIVE,'h3_frames':PADDED},safe,digest)
    return base,info,assessment

def status(g,settings,doc,shot,read_doc,safe,digest,decode):
    try:info,x=inspect(g,settings,doc,shot,read_doc,safe,digest)
    except (OSError,ValueError,KeyError,TypeError) as e:
        info={'shot':SHOT,'status':'blocked','missing':[],'blocked':str(e),'submitted':False};x=None
    completed=False;pid=None
    if x:
        base=x[0]
        if (base/'submission.json').is_file():
            try:
                pid=str(uuid.UUID(read_doc(base/'submission.json',safe,base)['prompt_id']))
                job=g.call(g.COMFY,'/history/'+pid).get(pid,{})
                completed=job.get('status',{}).get('status_str')=='success' and job['status'].get('completed') is True
                info['submitted']=True
            except (ValueError,OSError,KeyError,TypeError):pass
        if (base/'outputs.json').is_file():info['collected_files_present']=True
        try:
            cooked(g,settings,doc,shot,read_doc,safe,digest,decode,upload=False)
            info['status']='formal-manifest-checked'
        except (OSError,ValueError,KeyError,TypeError) as e:
            info['status']='waiting-input-preparation';info['blocked']=str(e)
    return {'plan':info,'live':g.nano_h3_status(),'execution_completed':completed,'comfy_prompt_id':pid,
            'collected_files_present':bool(info.get('collected_files_present')),'formal_candidate_written':False,'queued_by_this_call':False}
