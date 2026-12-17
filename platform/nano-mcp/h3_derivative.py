"""Register one bound local editorial derivative of a returned actual H3 shot."""
import json,re,shutil,subprocess,uuid
from runtime_config import relative,pin,binding,slug
from revised_h3 import clip_mono
from pathlib import Path

PROFILE='local-editorial'
EXT040='local-editorial-exterior-040'
SHOT=slug('local_editorial_shot','unconfigured-shot')
FRAMES=binding('local_editorial_frames',0)
IN_FRAME=binding('local_editorial_scene_in',0)
OUT_FRAME=binding('local_editorial_scene_out',0)
EDIT_START=binding('local_editorial_edit_in',0)
EDIT_STOP=binding('local_editorial_edit_out',0)
ACCENT_IN=binding('local_editorial_accent_in',0)
ACCENT_OUT=binding('local_editorial_accent_out',0)
SOURCE_PROFILE=slug('local_editorial_source_profile','unconfigured-source')
ROOT=relative('local_editorial_root','local/unconfigured/editorial')
PATHS={
 'media':relative('local_editorial_media','review.mp4'),
 'receipt':relative('local_editorial_receipt','receipt.json'),
 'recipe':relative('local_editorial_recipe','recipe.py'),
}

def edit_scope(profile):
    if profile==PROFILE:
        return SHOT,FRAMES,IN_FRAME,OUT_FRAME,EDIT_START,EDIT_STOP,ACCENT_IN,ACCENT_OUT,SOURCE_PROFILE,ROOT,PATHS,'local_editorial'
    if profile!=EXT040:raise ValueError('Unknown editorial scope')
    prefix='local_editorial_exterior_040'
    return ('S01-040',132,300,432,binding(prefix+'_edit_in',0),binding(prefix+'_edit_out',0),
            None,None,'film-exterior-locked-revision',relative(prefix+'_root','local/unconfigured/exterior-editorial'),
            {k:relative(prefix+'_'+k,opt) for k,opt in {'media':'review.mp4','receipt':'receipt.json','recipe':'method.txt','lossless':'verified-master.mkv'}.items()},prefix)

def pixel_bounds(source,media,n,first,last,safe,digest,exact_master=False):
    from motion_candidates import FFMPEG,FFMPEG_SHA
    ff=safe(FFMPEG,FFMPEG.parent,True)
    if digest(ff)!=FFMPEG_SHA:raise ValueError('Trusted FFmpeg changed')
    argv=[str(ff),'-hide_banner','-nostdin','-v','error','-xerror','-protocol_whitelist','file','-threads','1',
       '-i',str(source),'-i',str(media),'-filter_complex_threads','1',
       '-filter_complex','[0:v]format=yuv420p,settb=1/24,setpts=N[a];[1:v]format=yuv420p,settb=1/24,setpts=N[b];[a][b]blend=all_mode=difference:shortest=1,signalstats,metadata=print:file=-',
       '-an','-f','null','-']
    run=subprocess.run(argv,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=65,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    groups=re.split(r'(?m)^frame:\s*\d+[^\n]*\n',run.stdout)[1:]
    if run.returncode or len(groups)!=n:raise ValueError('Exact per-frame full-raster comparison unavailable')
    data=[]
    for g in groups:
        measures=dict(re.findall(r'lavfi[.]signalstats[.]([YUV](?:MAX|AVG))=(\d+(?:[.]\d+)?)',g))
        if len(measures)!=6:raise ValueError('Incomplete three-plane full-raster metrics')
        data.append(tuple(float(measures[x]) for x in ('YAVG','UAVG','VAVG','YMAX','UMAX','VMAX')))
    out=data[:first]+data[last:]
    if exact_master:
        peak=max(max(x[3:]) for x in out)
        changed=max(max(x[:3]) for x in data[first:last])
        if peak!=0:raise ValueError('Lossless master changes a pixel beyond the authorized window')
        if changed<.15:raise ValueError('Lossless master contains no actual local correction')
        return dict(outside_local_peak=peak,changed_inside=changed,frame_count_compared=n)
    # The browser-compatible encoding is compared to the independently sealed full master.
    # Evaluate all three decoded planes and each frame, not container metadata.
    averages=[max(x[:3]) for x in data]
    if max(averages)>2 or sum(averages)/n>1:raise ValueError('Playback proxy is not a bounded re-encoding of the corrected master')
    return dict(proxy_max_average_per_frame=max(averages),proxy_average=sum(averages)/n,frame_count_compared=n)

def master_timing(path,expected,safe,digest):
    from motion_candidates import FFMPEG,FFMPEG_SHA
    ff=safe(FFMPEG,FFMPEG.parent,True)
    if digest(ff)!=FFMPEG_SHA:raise ValueError('Trusted FFmpeg changed')
    z=subprocess.run([str(ff),'-hide_banner','-nostdin','-xerror','-threads','1','-copyts','-i',str(path),'-map','0:v:0',
        '-vf','showinfo','-fps_mode','passthrough','-f','null','-'],capture_output=True,text=True,encoding='utf8',errors='replace',
        timeout=65,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    marks=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)\s+.*?\bs:\s*(\d+)x(\d+)',z.stderr)
    # Matroska is millisecond-based; exact 24fps sample points round by up to half a millisecond.
    if z.returncode or 'Video: ffv1' not in z.stderr or 'Audio: ' in z.stderr or len(marks)!=expected or any(
          int(f)!=i or abs(float(t)-i/24)>.001 or (w,h)!=('608','256') for i,(f,t,w,h) in enumerate(marks)):
        raise ValueError('FFV1 master must be the exact silent 608×256 / 24 fps shot')
    return dict(frames=expected,fps=24,dimensions=[608,256],audio=False)

def design(db,story,g,source_id,sha,out,safe,digest,origin,doc,profile=PROFILE):
    SHOT,FRAMES,IN_FRAME,OUT_FRAME,EDIT_START,EDIT_STOP,ACCENT_IN,ACCENT_OUT,SOURCE_PROFILE,ROOT,PATHS,prefix=edit_scope(profile)
    row=story.lookup(db,source_id)
    if not row:raise ValueError('Unknown original H3 source')
    a=story.get(db,row,out,safe,origin);h=a.get('h3_provenance') or {};s=a.get('shots') or []
    if not (0<FRAMES<=158 and OUT_FRAME-IN_FRAME==FRAMES and 0<EDIT_START<EDIT_STOP<FRAMES and ((profile==EXT040 and 60<=EDIT_START<EDIT_STOP<=77) or (profile==PROFILE and EDIT_START<=ACCENT_IN<=ACCENT_OUT<EDIT_STOP))):
        raise ValueError('No exact approved machine-local editorial scope')
    if not doc.get('sha256') or (a['category'],a['purpose'],a['mime'],a['sha256'],a['source_sha256'],h.get('source_profile'),h.get('engine'))!=(
        'shot','production','video/mp4',sha,doc['sha256'],SOURCE_PROFILE,'local ComfyUI MiniMax H3'):
        raise ValueError('Correction requires exact original generated H3 candidate, not a preview or prior derivative')
    if len(s)!=1 or (s[0]['id'],s[0]['in_frame'],s[0]['out_frame_exclusive'],s[0]['frames'])!=(SHOT,IN_FRAME,OUT_FRAME,FRAMES):
        raise ValueError('Only the returned configured formal editorial scope is supported')
    if not re.fullmatch('[a-f0-9]{64}',str(h.get('raw_sha256'))):raise ValueError('Original H3 output SHA is missing')
    actual_prompt=str(uuid.UUID(h.get('prompt_id','')))
    if not h.get('raw_decoded',{}).get('audio'):raise ValueError('Original generated audio is missing')
    last=next((r for r in a['history'] if r['shot'] in ('',SHOT) and
              (profile==PROFILE or r.get('review_dimension') in (None,'film-art'))),None)
    if not last or last['action']!='return' or last['sha']!=sha:
        raise ValueError('Latest original exact-SHA review must be a recorded return')
    seal={k:pin(prefix+'.'+k) for k in PATHS}
    if not all(seal.values()):raise ValueError('Local editorial output/receipt/recipe bindings are incomplete')
    base=g.ROOT/ROOT
    actual={k:safe(base/q,base,True) for k,q in PATHS.items()}
    for k,q in actual.items():
        cap=160*1024*1024 if k=='lossless' else 40*1024*1024 if k=='media' else 65536
        if not 1<=q.stat().st_size<=cap or digest(q)!=seal[k]:raise ValueError('Local editorial seal mismatch: '+k)
    if seal['media']==sha:raise ValueError('Local editorial file matches the original; not a revision')
    reviewed=json.loads(actual['receipt'].read_text(encoding='utf-8-sig'))
    if (reviewed.get('shot'),reviewed.get('source_candidate_id'),reviewed.get('source_candidate_sha256'),
        reviewed.get('source_raw_h3_sha256'),reviewed.get('source_return_record'),reviewed.get('timeline_scene_frames'),
        reviewed.get('local_frames'),reviewed.get('unique_frames'),reviewed.get('fps'),reviewed.get('candidate_sha256'),
        reviewed.get('candidate_bytes'),reviewed.get('formal_write'))!=(
            SHOT,source_id,sha,h['raw_sha256'],last['id'],[IN_FRAME,OUT_FRAME],FRAMES,FRAMES,24,seal['media'],actual['media'].stat().st_size,False):
        raise ValueError('Local editorial receipt does not attest the approved source relationship and exact new bytes')
    changed=reviewed.get('changed_luminosity',[])
    frames=[t.get('frame') for t in changed if isinstance(t,dict)]
    if profile==EXT040:
        if ((reviewed.get('source_prompt_id'),reviewed.get('editorial_method'),reviewed.get('affected_local_frames'),
             reviewed.get('lossless_master_sha256'),reviewed.get('proxy_audio'))!=
            (actual_prompt,'localized-flash-correction',[EDIT_START,EDIT_STOP],seal['lossless'],'silent')):
            raise ValueError('Exact A5 H3 run and declared local flash window are required')
        candidate_id=uuid.uuid5(uuid.NAMESPACE_URL,'nano-h3:'+SHOT+':'+actual_prompt+':'+h['raw_sha256']).hex
        root=out(row['output'])
        final=safe(root/a['relative_path'],root,True)
        registration=safe(final.parent/'manifest.json',root,True)
        if registration.stat().st_size>128000 or candidate_id!=source_id:raise ValueError('Missing original conformed job record')
        rec=json.loads(registration.read_text(encoding='utf-8-sig'))
        if any(rec.get(k)!=a.get(k) for k in ('id','sha256','shot','source_sha256','shots','h3_provenance')):
            raise ValueError('Parent conformed MP4 differs from original immutable registration')
        from exterior_h3 import PROFILE as EXTERIOR,task_for
        from three_picture_h3 import output_receipt
        locked=g.safe_dir(g.TASKROOT/'comfyui'/task_for(SHOT),g.TASKROOT/'comfyui')
        def prior(name):
            f=safe(locked/name,locked,True)
            if f.stat().st_size>4*1024*1024:raise ValueError('Parent history exceeds bound')
            return json.loads(f.read_text(encoding='utf-8-sig'))
        stored=safe(locked/'workflow.json',locked,True)
        graph=prior('workflow.json'); history=prior('history.json'); live_prompt=history.get('prompt')
        if (digest(stored)!=h.get('executed_graph_sha256') or prior('submission.json').get('prompt_id')!=actual_prompt or
            prior('execution.json').get('profile')!=EXTERIOR or history.get('status',{}).get('status_str')!='success' or
            history.get('status',{}).get('completed') is not True or not isinstance(live_prompt,list) or len(live_prompt)<3 or
            live_prompt[1]!=actual_prompt or live_prompt[2]!=graph):
            raise ValueError('Parent must bind its actual archived successful prompt and immutable graph')
        result=prior('outputs.json')
        if not isinstance(result,list) or len(result)!=1 or result[0].get('node')!='14' or result[0].get('remote')!=output_receipt(history.get('outputs'),graph):
            raise ValueError('Original generated receipt is not its one expected SaveVideo output')
        raw=safe(locked/result[0]['local'],locked/'output',True)
        if raw.relative_to(g.ROOT).as_posix()!=h.get('raw_path') or digest(raw)!=h['raw_sha256']:
            raise ValueError('Locked original raw output bytes differ')
    elif frames!=list(range(EDIT_START,EDIT_STOP)) or reviewed.get('new_accents')!=[ACCENT_IN,ACCENT_OUT] or not isinstance(reviewed.get('audio_processing'),dict):
        raise ValueError('Local editorial receipt does not match the bounded edit review window')
    plan=dict(editorial_profile=profile,parent_id=source_id,parent_sha256=sha,shot=SHOT,source_profile=h['source_profile'],source_review=last['id'],
              original_prompt_id=actual_prompt,original_raw_sha256=h['raw_sha256'],source_sha256=a['source_sha256'],
              editorial_receipt_sha256=seal['receipt'],editorial_recipe_sha256=seal['recipe'],output_sha256=seal['media'],
              affected_local_frames=[EDIT_START,EDIT_STOP],duration=FRAMES/24,frames=FRAMES,scene_in_frame=IN_FRAME,scene_out_frame_exclusive=OUT_FRAME,
              treatment='Localized recovery/correction from existing H3 images and original-audio retiming; no new inference',
              assessment='Technical lineage only; independent picture/sound review still required',generation_submitted=False)
    if profile==EXT040:
        plan['treatment']='Localized correction of excessive lightning using verified real H3 images; no new H3 inference or automatic film approval'
        plan['source_registration_sha256']=digest(registration)
        plan['verified_master_sha256']=seal['lossless']
        plan['proxy_audio']='silent — final sound separate'
    src=safe(out(row['output'])/a['relative_path'],out(row['output']),True)
    return plan,a,src,actual['media']

def local_master(g,safe,digest):
    _,_,_,_,_,_,_,_,_,root,paths,prefix=edit_scope(EXT040)
    d=safe(g.ROOT/root,g.ROOT);m=safe(d/paths['lossless'],d,True)
    if digest(m)!=pin(prefix+'.lossless'):raise ValueError('Lossless master changed after inspection')
    return m

def register(g,db,story,settings,source_id,sha,out,safe,digest,origin,doc,now,decode,profile=PROFILE):
    SHOT,FRAMES,_,_,EDIT_START,EDIT_STOP,*_=edit_scope(profile)
    plan,parent,source,media=design(db,story,g,source_id,sha,out,safe,digest,origin,doc,profile)
    key=uuid.uuid5(uuid.NAMESPACE_URL,'nano-local-editorial:'+source_id+':'+plan['output_sha256']).hex
    got=story.lookup(db,key)
    if got:return story.get(db,got,out,safe,origin)
    queue=g.call(g.COMFY,'/queue')
    if not isinstance(queue.get('queue_running'),list) or not isinstance(queue.get('queue_pending'),list) or queue['queue_running'] or queue['queue_pending']:
        raise ValueError('Local ComfyUI must be idle before bounded technical decode')
    source_check=decode(source,FRAMES,safe,digest)
    measured=decode(media,FRAMES,safe,digest,require_unique=True)
    if profile==EXT040:
        if measured.get('audio'):raise ValueError('Expected explicitly silent editorial proxy')
        master=local_master(g,safe,digest)
        exact=master_timing(master,FRAMES,safe,digest)
        pm=pixel_bounds(source,master,FRAMES,EDIT_START,EDIT_STOP,safe,digest,True)
        playback=pixel_bounds(master,media,FRAMES,EDIT_START,EDIT_STOP,safe,digest)
        comparison=dict(lossless=pm,lossless_timing=exact,proxy=playback)
    else:
        if not (source_check.get('audio') and measured.get('audio')):raise ValueError('Original or corrected audio missing')
        a=clip_mono(source,safe,digest);b=clip_mono(media,safe,digest)
        if len(a)!=FRAMES or len(b)!=FRAMES:raise ValueError('Frame positions do not match')
        diffs=[sum(abs(x-y) for x,y in zip(m,n))/len(m) for m,n in zip(a,b)]
        outside=max(diffs[:EDIT_START]+diffs[EDIT_STOP:]);inside=max(diffs[EDIT_START:EDIT_STOP])
        if outside>5.0 or inside<2.0:
            raise ValueError('Editorial is unchanged or differs too far outside its pinned picture window')
        comparison={'outside_max':round(outside,3),'within_max':round(inside,3)}
    db.execute('BEGIN IMMEDIATE')
    got=story.lookup(db,key)
    if got:return story.get(db,got,out,safe,origin)
    dest=out(settings['output']);rel=f'nano-editorial-{key}/local-shot-correction.mp4'
    path=safe(dest/rel,dest if dest.exists() else dest.parent)
    dest.mkdir(exist_ok=True);path.parent.mkdir(exist_ok=False)
    with media.open('rb') as r,path.open('xb') as w:shutil.copyfileobj(r,w)
    checksum=digest(path)
    if checksum!=plan['output_sha256']:raise ValueError('Copied editorial bytes changed')
    provenance={**plan,'verified_timing':measured,('decoded_picture_comparison' if profile==EXT040 else 'gray_comparison'):comparison}
    if profile==EXT040:
        source_master=local_master(g,safe,digest)
        master=path.parent/'verified-lossless-master.mkv'
        with source_master.open('rb') as a,master.open('xb') as b:shutil.copyfileobj(a,b)
        if digest(master)!=plan['verified_master_sha256']:raise ValueError('Verified lossless master changed during snapshot')
        provenance['master_relative_path']=master.relative_to(dest).as_posix()
    item=dict(id=key,category='shot',purpose='production',title=f'{SHOT} · 实际 H3 画面局部修订（待审）',scene=parent['scene'],
              revision=parent['revision']+1,workflow=0,official_source=parent['official_source'],source_sha256=parent['source_sha256'],
              predecessor={'id':source_id,'sha256':sha,'category':'shot','revision':parent['revision']},
              upstream=None,prompt='',h3_derivative=provenance,relative_path=rel,mime='video/mp4',size=path.stat().st_size,sha256=checksum,
              shots=parent['shots'],duration=parent['duration'],fps=parent['fps'],dimensions=parent['dimensions'],
              created_at=now(),output_config_revision=settings['revision'],formal_asset_written=False)
    g.atomic_exclusive_json(path.parent/'manifest.json',item)
    db.execute('insert into story_candidate values (?,?,?)',(key,json.dumps(item,ensure_ascii=False),str(dest)))
    db.execute('insert into media values (?,?,?,?,?,?,?,?,?)',(key,item['title'],'shot',rel,str(dest),checksum,item['size'],'video/mp4','Actual local editorial derivative of generated pixels and audio; no new inference'))
    return story.get(db,story.lookup(db,key),out,safe,origin)
