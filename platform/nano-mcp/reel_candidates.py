from runtime_config import binding, relative, slug
from runtime_config import pin, executable, RUNTIME
"""Strict pilot Reel 01 conformance: 18 s exterior plus 4 s cockpit."""
import hashlib,json,math,re,subprocess,uuid,wave
from pathlib import Path
from motion_candidates import FFMPEG,FFMPEG_SHA
from h3_derivative import SHOT as EDITORIAL_SHOT,EXTERIOR_WINDOWS,PROFILE as LEGACY_EDITORIAL
import film_review as film
import exterior_h3 as exterior

DECLARED=[
 ('S01-010','act01/scene01','r6-original',0,144),
 ('S01-020','act01/scene01','r6-original',144,228),
 ('S01-030','act01/scene01','director-motion-v03',228,300),
 ('S01-040','act01/scene01','director-motion-v03',300,432),
 ('S02-03','act01/scene02','cockpit-sync-r03',0,96),
]
FORMAL_SHA=pin('cockpit_profile.formal_sha')
TOTAL=528

MIX_PROFILE='local-reviewed-mix'
MIX_SAMPLES=22*48000

def reviewed_mix(root,safe,refs,formal,dialogue,captions):
    if not root or not refs or dialogue not in ('approved-original-dialogue','approved-temp-dub') or captions is None:
        raise ValueError('Reviewed local mix requires bindings, five exact shots and a locked approved dialogue cue')
    location=binding('reel_mix_location','runtime')
    if location not in ('runtime','project'):
        raise ValueError('Mix must be under the private runtime or authorized project root')
    anchor=RUNTIME if location=='runtime' else root
    base=safe(anchor/relative('reel_mix_root','reviewed-audio'),anchor)
    wav=safe(base/relative('reel_mix_audio','mix.wav'),base,True)
    rec=safe(base/relative('reel_mix_approval','approval.json'),base,True)
    pins={k:pin('reel_mix.'+k) for k in ('audio','approval')}
    if not all(pins.values()) or not 44<=wav.stat().st_size<=8*1024*1024 or not 1<=rec.stat().st_size<=20000:
        raise ValueError('Reviewed mix WAV/approval seals are missing or out of bounds')
    wb=wav.read_bytes(); rb=rec.read_bytes()
    if hashlib.sha256(wb).hexdigest()!=pins['audio'] or hashlib.sha256(rb).hexdigest()!=pins['approval']:
        raise ValueError('Reviewed mix bytes or approval do not match private seals')
    import io
    try:
        with wave.open(io.BytesIO(wb),'rb') as f:
            if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getnframes(),f.getcomptype())!=(2,2,48000,MIX_SAMPLES,'NONE'):
                raise ValueError('Mix must be exactly 22 seconds of 48 kHz stereo PCM16')
            pcm=f.readframes(MIX_SAMPLES)
            if len(pcm)!=MIX_SAMPLES*4 or not any(pcm):
                raise ValueError('Mix PCM is truncated or entirely silent')
    except (EOFError,wave.Error) as exc:
        raise ValueError('Invalid PCM WAV') from exc
    review=json.loads(rb.decode('utf-8-sig'))
    if not isinstance(review,dict) or (review.get('schema'),review.get('verdict'),review.get('formal_source_sha256'),
         review.get('mix_sha256'),review.get('reel_shots'),review.get('dialogue_status'),review.get('caption_cue'),
         review.get('audio_policy'))!=(1,'approved',formal['sha256'],pins['audio'],refs,dialogue,captions,
                                         'replace-all-source-audio-one-dialogue'):
        raise ValueError('Mix approval does not bind exact WAV, ordered shots, dialogue and caption timing')
    token=review.get('approval_id')
    if not isinstance(token,str) or not 1<=len(token)<=120:
        raise ValueError('Mix approval identifier is required')
    return dict(profile=MIX_PROFILE,sha256=pins['audio'],approval_sha256=pins['approval'],approval_id=token,
                sample_rate=48000,samples=MIX_SAMPLES,channels=2,
                audio_policy='approved local mix replaces all five native audio streams',dialogue_status=dialogue),wb

def digest_file(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def plan(db,story,refs,formal,out,safe,origin,dialogue,captions,mix_profile="",project_root=None,delivery_intent="review-draft"):
    if delivery_intent not in ('review-draft','film-picture-review'):
        raise ValueError('Unknown reel delivery intent')
    if mix_profile not in ("",MIX_PROFILE) or (dialogue=="approved-temp-dub" and mix_profile!=MIX_PROFILE):raise ValueError("Unsupported audio source or temporary-dub scope")
    if formal.get('sha256')!=FORMAL_SHA:raise ValueError('Formal v001 scene source no longer matches')
    if not isinstance(refs,list) or (refs and len(refs)!=5):raise ValueError('Supply exactly five ordered shot references, or none to inspect readiness')
    rows=[];at=0;inputs=[];blockers=[];picture_blockers=[]
    for i,(shot,scene,profile,inframe,endframe) in enumerate(DECLARED):
        n=endframe-inframe
        slot=dict(id=shot,scene=scene,source_profile=profile,clip_in_frame=at,clip_out_frame_exclusive=at+n,in_frame=inframe,out_frame_exclusive=endframe,frames=n)
        at+=n
        look=film.metadata(project_root,safe,shot,origin) if project_root else None
        if not refs:
            eligible=[]
            for z in db.execute("SELECT info FROM story_candidate WHERE json_extract(info,'$.category')='shot' AND json_extract(info,'$.purpose')='production' ORDER BY rowid DESC LIMIT 200"):
                c=json.loads(z['info']);h=c.get('h3_provenance') or c.get('h3_derivative') or {};sc=c.get('shots') or []
                if c.get('scene')!=scene or h.get('source_profile')!=profile or len(sc)!=1 or sc[0].get('id')!=shot:continue
                approved=db.execute("SELECT r.id,r.action,r.sha FROM story_review r LEFT JOIN story_review_video v ON v.review_id=r.id WHERE r.candidate=? AND r.shot IN ('',?) AND coalesce(json_extract(v.position,'$.review_dimension'),'')='' ORDER BY r.rowid DESC LIMIT 1",(c['id'],shot)).fetchone()
                if approved and approved['action']=='approve' and approved['sha']==c['sha256']:
                    eligible.append({'artifact_id':c['id'],'sha256':c['sha256'],'candidate_title':c['title'],'approval_id':approved['id']})
            slot['eligible_reviewed_candidates']=eligible
            picture_blockers.append(shot+' has no bound exact film-art and motion approvals')
            rows.append(slot);continue
        binding=refs[i]
        if set(binding)!= {'shot_id','artifact_id','sha256'} or binding['shot_id']!=shot:raise ValueError('Shot references must match the five exact slot IDs and order')
        value=story.lookup(db,binding['artifact_id'])
        if not value:raise ValueError('Unknown H3 shot candidate: '+shot)
        a=story.get(db,value,out,safe,origin)
        h=a.get('h3_provenance') or {}
        deriv=a.get('h3_derivative')
        if deriv:
            editorial_profile=deriv.get('editorial_profile')
            scope=EXTERIOR_WINDOWS.get(editorial_profile,())
            ext_corr=bool(scope and shot==scope[0])
            legacy_corr=shot==EDITORIAL_SHOT and editorial_profile in (None,LEGACY_EDITORIAL)
            if ((not legacy_corr and not ext_corr) or deriv.get('output_sha256')!=a['sha256'] or deriv.get('generation_submitted') is not False):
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
            if ext_corr:
                checked=deriv.get('decoded_picture_comparison') or {}
                if (h.get('source_profile')!=exterior.PROFILE or delivery_intent!='film-picture-review' or not deriv.get('verified_master_sha256') or
                    checked.get('lossless',{}).get('outside_local_peak')!=0 or checked.get('proxy',{}).get('frame_count_compared')!=n or
                    deriv.get('affected_local_frames')!=list(scope[4:])):
                    raise ValueError('Exterior editorial can only enter independently reviewed picture assembly with technical master/proxy evidence')
                root=out(value['output']); path=safe(root/a['relative_path'],root,True)
                expected=path.parent/'verified-lossless-master.mkv'
                actual=safe(root/deriv.get('master_relative_path',''),root,True)
                if actual!=expected:
                    raise ValueError('Exterior editorial master is not its independent preserved snapshot')
                with actual.open('rb') as f:master_sha=hashlib.file_digest(f,'sha256').hexdigest()
                if master_sha!=deriv['verified_master_sha256']:raise ValueError('Exterior verified master bytes changed')
                srcroot=out(parent_row['output'])
                original=safe(srcroot/parent['relative_path'],srcroot,True)
                with safe(original.parent/'manifest.json',srcroot,True).open('rb') as f:original_receipt=hashlib.file_digest(f,'sha256').hexdigest()
                if original_receipt!=deriv.get('source_registration_sha256'):raise ValueError('Original registration receipt changed')
            if a.get('predecessor',{}).get('id')!=parent.get('id') or a['shots']!=parent['shots']:
                raise ValueError('Derivative must preserve the exact original shot slots')

        source_profile=h.get('source_profile')
        aligned_cabin=shot=='S02-03' and h.get('source_profile')=='film-three-picture-cockpit-4s' and project_root and film.exact_cockpit_four_second(a,film.registered_cockpit_lock(project_root,safe,digest_file,a,out(value['output'])))
        new_exterior=shot in exterior.SLOTS and source_profile==exterior.PROFILE and h.get('reshoot_input_approval_sha256') and h.get('source_workpiece_sha256')
        allied=source_profile==profile or (delivery_intent=='film-picture-review' and (aligned_cabin or new_exterior))
        if not (a['sha256']==binding['sha256'] and a.get('source_sha256')==FORMAL_SHA and a['category']=='shot'
            and a['purpose']=='production' and a['mime']=='video/mp4' and a.get('scene')==scene
            and allied and h.get('engine')=='local ComfyUI MiniMax H3' and h.get('prompt_id')):
            raise ValueError('Not the exact production-bound H3 source: '+shot)
        declared=a.get('shots',[])
        if len(declared)!=1 or any(declared[0].get(k)!=slot[k] for k in ('id','in_frame','out_frame_exclusive','frames')):
            raise ValueError('Shot timings differ from the formal assembly slots: '+shot)
        verdict=next((x for x in a['history'] if x['shot'] in ('',shot) and not x.get('review_dimension')),None)
        motion_id=film.current(a['history'],'motion-continuity',shot,a['sha256'],n)
        art_id=film.current(a['history'],'film-art',shot,a['sha256'],n,look['sha256'] if look else None)
        tech=bool(h.get('raw_decoded') and h.get('raw_sha256') and h.get('prompt_id') and (not deriv or deriv.get('verified_timing')))
        if not tech:picture_blockers.append(shot+' needs technical conformance evidence')
        if not motion_id:picture_blockers.append(shot+' needs an independent motion/continuity decision')
        if not art_id:picture_blockers.append(shot+' needs independent full-clip film-art approval tied to current reference')
        slot.update(technical_verified=tech,motion_review_id=motion_id,film_art_review_id=art_id,
                    film_reference_sha256=look['sha256'] if look else None)
        last_motion=next((x for x in a['history'] if x.get('review_dimension')=='motion-continuity' and x['shot']==shot),None)
        if ((not motion_id and (not verdict or verdict['sha']!=a['sha256'] or verdict['action']!='approve')) or
            (last_motion and last_motion['sha']==a['sha256'] and last_motion['action']=='return')):
            blockers.append(shot+' has no current exact motion/content approval for draft')
        slot.update(source_profile=source_profile,review_limited_preview=bool(aligned_cabin),candidate_id=a['id'],sha256=a['sha256'],raw_sha256=h['raw_sha256'],comfy_prompt_id=h['prompt_id'],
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
        if dialogue not in ('approved-original-dialogue','approved-temp-dub'):raise ValueError('Captions require approved dialogue')
        if not isinstance(captions,dict) or set(captions)!= {'start_frame','end_frame','text'} or not isinstance(captions.get('text'),str) or type(captions['start_frame']) is not int or type(captions['end_frame']) is not int:
            raise ValueError('Caption cue requires approved text and exact reel frame boundaries')
        first,last=captions['start_frame'],captions['end_frame']
        reference=(formal.get('cockpit_dialogue') or '').strip()
        if not 432<=first<last<=TOTAL or not reference or captions['text'].strip()!=reference:
            raise ValueError('Cue text/timing must be scoped to the original in-cockpit dialogue')
        def mark(frame):
            ms=round(frame*1000/24);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);sec,ms=divmod(ms,1000)
            return f'{h:02d}:{m:02d}:{sec:02d},{ms:03d}'
        srt=f'1\n{mark(first)} --> {mark(last)}\n{reference}\n'
    mix=None
    if mix_profile:
        mix,_=reviewed_mix(project_root,safe,refs,formal,dialogue,captions)
    if delivery_intent=='film-picture-review':blockers.extend(picture_blockers)
    return dict(delivery_intent=delivery_intent,film_picture_inputs_ready=not picture_blockers,
                film_picture_blockers=picture_blockers,whole_reel_approved=False,can_adopt=False,mix=mix,shots=rows,duration=22,fps={'numerator':24,'denominator':1},frame_count=TOTAL,
                formal_source_sha256=FORMAL_SHA,can_render=not blockers,blockers=blockers,
                dialogue_status=dialogue,captions_supplied=srt is not None,
                delivery_status='Film-picture review candidate; whole cut and audio are not approved' if delivery_intent=='film-picture-review' else 'Review draft / not final, even if dialogue or continuity was reviewed'),inputs,srt

def execute(db,story,refs,formal,out,safe,digest,now,origin,settings,dialogue,captions,mix_profile="",project_root=None,delivery_intent="review-draft"):
    p,inputs,srt=plan(db,story,refs,formal,out,safe,origin,dialogue,captions,mix_profile,project_root,delivery_intent)
    if not p['can_render']:raise ValueError('; '.join(p['blockers']))
    identity=dict(recipe='nano-reel-av-v2',formal_sha256=FORMAL_SHA,ordered_refs=refs,
                  timing=[(x['id'],x['clip_in_frame'],x['clip_out_frame_exclusive']) for x in p['shots']],
                  native_audio=[x['audio_stream'] for x in p['shots']] if not mix_profile else [],
                  mix_sha256=p['mix']['sha256'] if p['mix'] else None,dialogue_status=dialogue,
                  srt_sha256=hashlib.sha256(srt.encode()).hexdigest() if srt is not None else None)
    if delivery_intent=='film-picture-review':
        identity['delivery_intent']=delivery_intent
        identity['film_art_review_locks']=[x['film_art_review_id'] for x in p['shots']]
        identity['motion_review_locks']=[x['motion_review_id'] for x in p['shots']]
    recipe_sha=hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    key=uuid.uuid5(uuid.NAMESPACE_URL,'nano-reel:'+recipe_sha).hex
    prior=story.lookup(db,key)
    if prior:
        previous=story.get(db,prior,out,safe,origin)
        if previous.get('reel_recipe_sha256')!=recipe_sha or (srt is not None and
            (previous.get('captions') or {}).get('sha256')!=identity['srt_sha256']):
            raise ValueError('Existing reel or its exact subtitle no longer matches; will not overwrite')
        return {**previous,'delivery_intent':delivery_intent,'film_picture_inputs_ready':p['film_picture_inputs_ready'],'film_picture_blockers':p['film_picture_blockers'],'whole_reel_approved':False,'can_adopt':False,'delivery_status':p['delivery_status'],'reused':True}
    ff=safe(FFMPEG,FFMPEG.parent,True)
    if digest(ff)!=FFMPEG_SHA:raise ValueError('Pinned FFmpeg changed')
    output=out(settings['output'])
    rel=f'nano-reel-{key}/scene-assembly-preview.mp4'
    target=safe(output/rel,output if output.exists() else output.parent)
    output.mkdir(exist_ok=True)
    # This exact directory is a reservation. Never clean or overwrite another request's files.
    target.parent.mkdir(exist_ok=False)
    names=(target.name,'cockpit-dialogue.srt','manifest.json','.reviewed-input.wav')
    try:
        with db:
            return encode(db,story,refs,formal,out,safe,digest,now,origin,settings,dialogue,
                          captions,mix_profile,project_root,p,inputs,srt,ff,output,key,rel,target,recipe_sha)
    except BaseException:
        try:
            if safe(target.parent,output).resolve()!=target.parent:raise ValueError('Reservation moved')
            for name in names:
                child=target.parent/name
                if child.is_file() and not child.is_symlink() and safe(child,output,True)==child:
                    child.unlink()
            target.parent.rmdir()
        except (OSError,ValueError):
            pass
        raise

def encode(db,story,refs,formal,out,safe,digest,now,origin,settings,dialogue,captions,
           mix_profile,project_root,p,inputs,srt,ff,output,key,rel,target,recipe_sha):
    args=[str(ff),'-v','error','-nostdin','-n','-xerror','-protocol_whitelist','file','-threads','2']
    filters=[]
    mix_bytes=None
    if mix_profile:
        sealed,mix_bytes=reviewed_mix(project_root,safe,refs,formal,dialogue,captions)
        if sealed!=p["mix"]:raise ValueError("Mix approval changed during execution")
    for index,(inp,s) in enumerate(zip(inputs,p['shots'])):
        args+=['-i',str(inp)]
        seconds=s['frames']/24
        filters.append(f'[{index}:v:0]trim=end_frame={s["frames"]},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{index}]')
        if mix_profile:continue
        if s['audio_stream']:
            filters.append(f'[{index}:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=duration={seconds:.6f},asetpts=PTS-STARTPTS[a{index}]')
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={seconds:.6f},asetpts=PTS-STARTPTS[a{index}]')
    if mix_profile:
        # Use a private exclusive snapshot of the validated bytes, not an untrusted live path.
        tmp_wav=target.parent/'.reviewed-input.wav'
        with tmp_wav.open('xb') as f:f.write(mix_bytes)
        args+=['-i',str(tmp_wav)]
        filters+=[''.join(f'[v{i}]' for i in range(5))+'concat=n=5:v=1:a=0[v]','[5:a:0]asetpts=PTS-STARTPTS[a]']
    else:
        filters.append(''.join(f'[v{i}][a{i}]' for i in range(5))+'concat=n=5:v=1:a=1[v][a]')
    args+=['-filter_complex_threads','2','-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-c:v','libx264','-crf','15','-preset','veryfast','-threads','2',
           '-c:a','aac','-b:a','192k','-movflags','+faststart',str(target)]
    try:run=subprocess.run(args,capture_output=True,timeout=160,creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        if mix_profile:tmp_wav.unlink(missing_ok=True)
    if run.returncode:raise ValueError('FFmpeg did not encode composite; all original input clips are unchanged')
    check=[str(ff),'-hide_banner','-nostdin','-xerror','-err_detect','explode','-protocol_whitelist','file','-threads','2','-i',str(target),
           '-map','0:v:0','-map','0:a:0','-vf','showinfo','-fps_mode','passthrough','-f','null','-']
    result=subprocess.run(check,capture_output=True,timeout=90,text=True,errors='replace',creationflags=subprocess.CREATE_NO_WINDOW)
    frames=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)',result.stderr)
    if result.returncode or len(frames)!=TOTAL or any(int(i)!=j or abs(float(t)-j/24)>.00012 for j,(i,t) in enumerate(frames)):
        raise ValueError('Composite has incorrect frame count or PTS; candidate not registered')
    audio_header=result.stderr.split('Stream mapping:',1)[0]
    audio_streams=re.findall(r'^\s*Stream #0:\d+[^\n]*: Audio: ([^\n]*)',audio_header,re.MULTILINE)
    if len(audio_streams)!=1 or not re.match(r'aac\b.*48000 Hz, stereo\b',audio_streams[0]):
        raise ValueError('Reel must have exactly one stereo 48 kHz AAC track')
    audio=subprocess.run([str(ff),'-v','error','-nostdin','-xerror','-protocol_whitelist','file','-i',str(target),
                          '-map','0:a:0','-c:a','pcm_s16le','-f','s16le','-'],capture_output=True,timeout=50,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    # Allow at most one AAC packet of encoder padding.
    samples,remainder=divmod(len(audio.stdout),4)
    if audio.returncode or remainder or not MIX_SAMPLES<=samples<=MIX_SAMPLES+1024:
        raise ValueError('Reel audio does not decode to the expected 22-second span')
    caption=None
    if srt is not None:
        sidecar=target.parent/'cockpit-dialogue.srt'
        with sidecar.open('x',encoding='utf8',newline='\n') as f:f.write(srt)
        caption=dict(id=uuid.uuid5(uuid.NAMESPACE_URL,'nano-reel-caption:'+key).hex,sha256=digest(sidecar),
                     relative_path=sidecar.relative_to(output).as_posix(),file_name=sidecar.name,
                     cue={'start_frame':captions['start_frame'],'end_frame':captions['end_frame'],'text':captions['text'].strip()},
                     mime='application/x-subrip')
    sha=digest(target)
    item={**p,'reel_recipe_sha256':recipe_sha,'audio_decoded':{'codec':'aac','streams':1,'sample_rate':48000,'samples':samples},'id':key,'category':'edit','purpose':'production','title':('22 秒正式镜头合片候选' if dialogue=='approved-original-dialogue' else '22 秒画面剪辑候选 · 对白尚未验收'),
          'scene':'act01/reel01','workflow':0,'revision':1,'official_source':formal['id'],'source_sha256':FORMAL_SHA,
          'predecessor':None,'upstream':None,'prompt':'','mime':'video/mp4','size':target.stat().st_size,'sha256':sha,'relative_path':rel,'dimensions':[608,256],
          'created_at':now(),'output_config_revision':settings['revision'],'formal_asset_written':False,'captions':caption}
    if dialogue=='approved-temp-dub':
        item['title']='22 s cut with approved temporary dub (not final dialogue)'
    with (target.parent/'manifest.json').open('x',encoding='utf8') as f:json.dump(item,f,ensure_ascii=False,indent=2)
    db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(key,json.dumps(item,ensure_ascii=False),str(output)))
    db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(key,item['title'],'edit',rel,str(output),sha,item['size'],'video/mp4','Reel edit from approved H3 shot candidates; not adopted'))
    if caption is not None:
        db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(caption['id'],'Approved dialogue SRT','edit',caption['relative_path'],str(output),caption['sha256'],
                    sidecar.stat().st_size,caption['mime'],'Exact independently reviewed dialogue caption sidecar'))
    return story.get(db,story.lookup(db,key),out,safe,origin)
