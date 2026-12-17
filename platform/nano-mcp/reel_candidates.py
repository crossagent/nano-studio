from runtime_config import binding, relative, slug
from runtime_config import pin, executable, RUNTIME
"""Strict pilot Reel 01 conformance: 18 s exterior plus 4 s cockpit."""
import json,math,subprocess,uuid
from pathlib import Path
from motion_candidates import FFMPEG,FFMPEG_SHA
from h3_derivative import SHOT as EDITORIAL_SHOT

DECLARED=[
 ('S01-010','act01/scene01','r6-original',0,144),
 ('S01-020','act01/scene01','r6-original',144,228),
 ('S01-030','act01/scene01','director-motion-v03',228,300),
 ('S01-040','act01/scene01','director-motion-v03',300,432),
 ('S02-03','act01/scene02','cockpit-sync-r03',0,96),
]
FORMAL_SHA=pin('cockpit_profile.formal_sha')
TOTAL=528

def plan(db,story,refs,formal,out,safe,origin,dialogue,captions):
    if formal.get('sha256')!=FORMAL_SHA:raise ValueError('Formal v001 scene source no longer matches')
    if not isinstance(refs,list) or (refs and len(refs)!=5):raise ValueError('Supply exactly five ordered shot references, or none to inspect readiness')
    rows=[];at=0;inputs=[];blockers=[]
    for i,(shot,scene,profile,inframe,endframe) in enumerate(DECLARED):
        n=endframe-inframe
        slot=dict(id=shot,scene=scene,source_profile=profile,clip_in_frame=at,clip_out_frame_exclusive=at+n,in_frame=inframe,out_frame_exclusive=endframe,frames=n)
        at+=n
        if not refs:
            eligible=[]
            for z in db.execute("SELECT info FROM story_candidate WHERE json_extract(info,'$.category')='shot' AND json_extract(info,'$.purpose')='production' ORDER BY rowid DESC LIMIT 200"):
                c=json.loads(z['info']);h=c.get('h3_provenance') or c.get('h3_derivative') or {};sc=c.get('shots') or []
                if c.get('scene')!=scene or h.get('source_profile')!=profile or len(sc)!=1 or sc[0].get('id')!=shot:continue
                approved=db.execute("SELECT id,action,sha FROM story_review WHERE candidate=? AND shot IN ('',?) ORDER BY rowid DESC LIMIT 1",(c['id'],shot)).fetchone()
                if approved and approved['action']=='approve' and approved['sha']==c['sha256']:
                    eligible.append({'artifact_id':c['id'],'sha256':c['sha256'],'candidate_title':c['title'],'approval_id':approved['id']})
            slot['eligible_reviewed_candidates']=eligible
            rows.append(slot);continue
        binding=refs[i]
        if set(binding)!= {'shot_id','artifact_id','sha256'} or binding['shot_id']!=shot:raise ValueError('Shot references must match the five exact slot IDs and order')
        value=story.lookup(db,binding['artifact_id'])
        if not value:raise ValueError('Unknown H3 shot candidate: '+shot)
        a=story.get(db,value,out,safe,origin)
        h=a.get('h3_provenance') or {}
        deriv=a.get('h3_derivative')
        if deriv:
            if shot!=EDITORIAL_SHOT or deriv.get('output_sha256')!=a['sha256'] or deriv.get('generation_submitted') is not False:
                raise ValueError('Unsupported or altered local H3 derivative')
            parent_row=story.lookup(db,deriv.get('parent_id'))
            if not parent_row:raise ValueError('Derivative original not found')
            parent=story.get(db,parent_row,out,safe,origin)
            h=parent.get('h3_provenance') or {}
            if (parent.get('sha256'),h.get('raw_sha256'),h.get('prompt_id'),parent.get('source_sha256'))!=(
                 deriv.get('parent_sha256'),deriv.get('original_raw_sha256'),deriv.get('original_prompt_id'),FORMAL_SHA):
                raise ValueError('Derivative cannot be traced to the same real initial H3 receipt')
            if not any(r['id']==deriv.get('source_review') and r['sha']==parent['sha256'] and r['action']=='return'
                       and r['shot'] in ('',shot) for r in parent['history']):
                raise ValueError('Original same-SHA return recorded in derivative provenance is missing')
            if a.get('predecessor',{}).get('id')!=parent.get('id') or a['shots']!=parent['shots']:
                raise ValueError('Derivative must preserve the exact original shot slots')

        if not (a['sha256']==binding['sha256'] and a.get('source_sha256')==FORMAL_SHA and a['category']=='shot'
            and a['purpose']=='production' and a['mime']=='video/mp4' and a.get('scene')==scene
            and h.get('source_profile')==profile and h.get('engine')=='local ComfyUI MiniMax H3' and h.get('prompt_id')):
            raise ValueError('Not the exact production-bound final-quality H3 source: '+shot)
        declared=a.get('shots',[])
        if len(declared)!=1 or any(declared[0].get(k)!=slot[k] for k in ('id','in_frame','out_frame_exclusive','frames')):
            raise ValueError('Shot timings differ from the formal assembly slots: '+shot)
        verdict=next((x for x in a['history'] if x['shot'] in ('',shot)),None)
        if not verdict or verdict['sha']!=a['sha256'] or verdict['action']!='approve':
            blockers.append(shot+' has no current exact-content approval')
        slot.update(candidate_id=a['id'],sha256=a['sha256'],raw_sha256=h['raw_sha256'],comfy_prompt_id=h['prompt_id'],
                    approval_id=verdict['id'] if verdict and verdict['action']=='approve' else None,
                    audio_stream=bool((deriv or {}).get('verified_timing',h.get('raw_decoded',{})).get('audio')))
        if deriv:slot.update(derived_from_id=deriv['parent_id'],derived_from_sha256=deriv['parent_sha256'],treatment=deriv['treatment'])
        if shot=='S02-03':
            d=next((x for x in a['history'] if x.get('dialogue_status')),None)
            slot['dialogue_verified']=bool(d and d['action']=='approve' and d['sha']==a['sha256']
                 and d['dialogue_status']=='approved-original-dialogue' and slot['audio_stream'])
        rows.append(slot)
        inputs.append(safe(out(value['output'])/a['relative_path'],out(value['output']),True))
    if not refs:blockers.append('Five exact independently reviewed production H3 candidates have not been bound')
    if dialogue=='approved-original-dialogue' and not rows[-1].get('dialogue_verified'):blockers.append('Cockpit dialogue lacks a separate approved same-SHA acknowledgement')
    srt=None
    if captions is not None:
        if dialogue!='approved-original-dialogue':raise ValueError('Captions timing is only attached after actual dialogue approval')
        if set(captions)!= {'start_frame','end_frame','text'} or type(captions['start_frame']) is not int or type(captions['end_frame']) is not int:
            raise ValueError('Caption cue requires approved text and exact reel frame boundaries')
        first,last=captions['start_frame'],captions['end_frame']
        reference=(formal.get('cockpit_dialogue') or '').strip()
        if not 432<=first<last<=TOTAL or not reference or captions['text'].strip()!=reference:
            raise ValueError('Cue text/timing must be scoped to the original in-cockpit dialogue')
        def mark(frame):
            ms=round(frame*1000/24);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);sec,ms=divmod(ms,1000)
            return f'{h:02d}:{m:02d}:{sec:02d},{ms:03d}'
        srt=f'1\n{mark(first)} --> {mark(last)}\n{reference}\n'
    return dict(shots=rows,duration=22,fps={'numerator':24,'denominator':1},frame_count=TOTAL,
                formal_source_sha256=FORMAL_SHA,can_render=not blockers,blockers=blockers,
                dialogue_status=dialogue,captions_supplied=srt is not None,
                delivery_status='picture and dialogue candidate' if dialogue=='approved-original-dialogue' else 'picture cut / dialogue not verified; not final'),inputs,srt

def execute(db,story,refs,formal,out,safe,digest,now,origin,settings,dialogue,captions):
    p,inputs,srt=plan(db,story,refs,formal,out,safe,origin,dialogue,captions)
    if not p['can_render']:raise ValueError('; '.join(p['blockers']))
    ff=safe(FFMPEG,FFMPEG.parent,True)
    if digest(ff)!=FFMPEG_SHA:raise ValueError('Pinned FFmpeg changed')
    output=out(settings['output'])
    key=uuid.uuid4().hex
    rel=f'nano-reel-{key}/scene-assembly-preview.mp4'
    target=safe(output/rel,output if output.exists() else output.parent)
    output.mkdir(exist_ok=True);target.parent.mkdir(exist_ok=False)
    args=[str(ff),'-v','error','-nostdin','-n','-xerror','-protocol_whitelist','file','-threads','2']
    filters=[]
    for index,(inp,s) in enumerate(zip(inputs,p['shots'])):
        args+=['-i',str(inp)]
        seconds=s['frames']/24
        filters.append(f'[{index}:v:0]trim=end_frame={s["frames"]},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{index}]')
        if s['audio_stream']:
            filters.append(f'[{index}:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=duration={seconds:.6f},asetpts=PTS-STARTPTS[a{index}]')
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={seconds:.6f},asetpts=PTS-STARTPTS[a{index}]')
    filters.append(''.join(f'[v{i}][a{i}]' for i in range(5))+'concat=n=5:v=1:a=1[v][a]')
    args+=['-filter_complex_threads','2','-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-c:v','libx264','-crf','15','-preset','veryfast','-threads','2',
           '-c:a','aac','-b:a','192k','-movflags','+faststart',str(target)]
    run=subprocess.run(args,capture_output=True,timeout=160,creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode:raise ValueError('FFmpeg did not encode composite; all original input clips are unchanged')
    check=[str(ff),'-hide_banner','-nostdin','-xerror','-err_detect','explode','-protocol_whitelist','file','-threads','2','-i',str(target),
           '-map','0:v:0','-map','0:a:0','-vf','showinfo','-fps_mode','passthrough','-f','null','-']
    result=subprocess.run(check,capture_output=True,timeout=90,text=True,errors='replace',creationflags=subprocess.CREATE_NO_WINDOW)
    import re
    frames=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)',result.stderr)
    if result.returncode or len(frames)!=TOTAL or any(int(i)!=j or abs(float(t)-j/24)>.00012 for j,(i,t) in enumerate(frames)):
        raise ValueError('Composite has incorrect frame count or PTS; candidate not registered')
    caption=None
    if srt is not None:
        sidecar=target.parent/'cockpit-dialogue.srt'
        with sidecar.open('x',encoding='utf8',newline='\n') as f:f.write(srt)
        caption=dict(id=uuid.uuid5(uuid.NAMESPACE_URL,'nano-reel-caption:'+key).hex,sha256=digest(sidecar),
                     relative_path=sidecar.relative_to(output).as_posix(),file_name=sidecar.name,
                     cue={'start_frame':captions['start_frame'],'end_frame':captions['end_frame'],'text':captions['text'].strip()},
                     mime='application/x-subrip')
    sha=digest(target)
    item={**p,'id':key,'category':'edit','purpose':'production','title':('22 秒正式镜头合片候选' if dialogue=='approved-original-dialogue' else '22 秒画面剪辑候选 · 对白尚未验收'),
          'scene':'act01/reel01','workflow':0,'revision':1,'official_source':formal['id'],'source_sha256':FORMAL_SHA,
          'predecessor':None,'upstream':None,'prompt':'','mime':'video/mp4','size':target.stat().st_size,'sha256':sha,'relative_path':rel,'dimensions':[608,256],
          'created_at':now(),'output_config_revision':settings['revision'],'formal_asset_written':False,'captions':caption}
    (target.parent/'manifest.json').write_text(json.dumps(item,ensure_ascii=False,indent=2),encoding='utf8')
    db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(key,json.dumps(item,ensure_ascii=False),str(output)))
    db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(key,item['title'],'edit',rel,str(output),sha,item['size'],'video/mp4','Reel edit from approved H3 shot candidates; not adopted'))
    if caption is not None:
        db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(caption['id'],'Approved dialogue SRT','edit',caption['relative_path'],str(output),caption['sha256'],
                    sidecar.stat().st_size,caption['mime'],'Exact original-dialogue-reviewed caption sidecar'))
    return story.get(db,story.lookup(db,key),out,safe,origin)
