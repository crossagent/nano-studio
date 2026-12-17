from runtime_config import binding, relative, slug
from runtime_config import pin, executable, RUNTIME
"""Scoped local validation and registration for an approved Blender scene-motion task."""
import hashlib,json,math,re,shutil,subprocess,uuid
from pathlib import Path

ROOT_REL=relative('motion_task_root','local/unconfigured/motion')
FFMPEG=executable("ffmpeg_executable",RUNTIME/"not-configured-ffmpeg.exe")
FFMPEG_SHA=pin('motion_candidates.ffmpeg_sha')
PROV_SHA=pin('motion_candidates.prov_sha')
SOURCE_KEY=slug('motion_profile_key','versioned-motion')
VIDEO_SHA=pin('cockpit_profile.exterior_sha')
VIDEO_REL=relative('motion_source_file','output/motion-preview.mp4')
KINDS={'Outline':'outline','Text storyboard':'text_board','Illustrated storyboard':'board'}
SHOTS=['S01-030','S01-040']

def verify_video(path,safe,digest):
    exe=safe(FFMPEG,FFMPEG.parent,True)
    if digest(exe)!=FFMPEG_SHA:raise ValueError("Trusted FFmpeg SHA changed, video registration held")
    try:
        r=subprocess.run([str(exe),'-hide_banner','-nostdin','-xerror','-err_detect','explode','-protocol_whitelist','file','-threads','2','-i',str(path),
                          '-map','0:v:0','-map','0:a:0','-vf','showinfo','-fps_mode','passthrough','-f','null','-'],
                         capture_output=True,text=True,encoding='utf8',errors='replace',timeout=45,creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError,subprocess.SubprocessError) as exc:raise ValueError("Local full video/audio decode failed") from exc
    if r.returncode or not re.search(r'Video: h264',r.stderr) or not re.search(r'Audio: aac',r.stderr):
        raise ValueError("MP4 did not fully decode with H264 video and AAC audio")
    matches=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)\s+.*?\bs:\s*(\d+)x(\d+)',r.stderr)
    if len(matches)!=204 or any(int(n)!=i or abs(float(t)-i/24)>.0001 or (w,h)!=('512','214') for i,(n,t,w,h) in enumerate(matches)):
        raise ValueError("MP4 not 204 decoded 512x214 frames on an exact 24fps timeline")
    return {"engine":exe.name,"engine_sha256":FFMPEG_SHA,"decoded_frames":len(matches),"audio":"AAC decoded","fps":{"numerator":24,"denominator":1}}

def pin_video(db,story,settings,root,out,safe,digest,doc,now,urls,key,media_sha,source_sha,shot_ids,board_id,board_sha,purpose):
    if key!=SOURCE_KEY or media_sha!=VIDEO_SHA or shot_ids!=SHOTS or source_sha!=doc.get('sha256'):
        raise ValueError("Unknown scene proof or mismatched immutable source, shot sequence or media SHA")
    task=safe(root/ROOT_REL,root)
    manifest=safe(task/relative('motion_manifest_file','motion-provenance.json'),task,True)
    video=safe(task/VIDEO_REL,task,True)
    if video.stat().st_size!=673331 or digest(video)!=VIDEO_SHA or digest(manifest)!=PROV_SHA:
        raise ValueError("Blender task output or provenance has changed")
    proof=json.loads(manifest.read_text(encoding='utf8'))
    if proof['provenance']['formal_script_sha256']!=source_sha or proof['selection']['rate']!=24:
        raise ValueError("Task proof does not match formal shot table")
    links={}
    for upstream in proof['provenance']['nano_approved_artifacts']:
        kind=KINDS[upstream['role']]
        row=story.lookup(db,upstream['id'])
        if not row:raise ValueError("Missing exact approved upstream candidate")
        a=story.get(db,row,out,safe,urls)
        if not (a['category']==kind and a['purpose']=='production' and a['sha256']==upstream['sha256'] and a['source_sha256']==source_sha and a['status']=='approve'):
            raise ValueError("Upstream must be the exact approved production outline, text and board")
        links[kind]={k:a[k] for k in ('id','sha256','category','revision')}
    if links['board']['id']!=board_id or links['board']['sha256']!=board_sha:raise ValueError("Board SHA/ID mismatch")
    for downstream, upstream in [('board','text_board'),('text_board','outline')]:
        link=story.get(db,story.lookup(db,links[downstream]['id']),out,safe,urls).get('upstream')
        if not link or any(link[k]!=links[upstream][k] for k in ('id','sha256')):
            raise ValueError("Approved inputs are not the same production lineage")
    shots=[];clip=0
    for label,name in zip(SHOTS,('first_shot','second_shot')):
        a=next(x for x in doc['shots'] if x['id']==label)
        b=proof['selection'][name]
        if (label,a['in_frame'],a['out_frame_exclusive'])!=(b['shot'],b['startInclusive'],b['endExclusive']):
            raise ValueError("Shot range does not match formal scene frames")
        shots.append({**{k:a[k] for k in ('id','in_frame','out_frame_exclusive','frames')},'clip_in_frame':clip,'clip_out_frame_exclusive':clip+a['frames']})
        clip+=a['frames']
    if clip!=204:raise ValueError("Shot durations do not total 204 frames")
    artifact=uuid.uuid5(uuid.NAMESPACE_URL,f'nano-motion:{purpose}:{SOURCE_KEY}:{VIDEO_SHA}').hex
    existing=story.lookup(db,artifact)
    if existing:return story.get(db,existing,out,safe,urls)
    checked=verify_video(video,safe,digest)
    db.execute("BEGIN IMMEDIATE")
    existing=story.lookup(db,artifact)
    if existing:return story.get(db,existing,out,safe,urls)
    output=out(settings['output'])
    name='motion-preview.mp4'
    rel=f'nano-motion-{artifact}/{name}'
    target=safe(output/rel,output if output.exists() else output.parent)
    output.mkdir(exist_ok=True);target.parent.mkdir(exist_ok=False)
    with video.open('rb') as r,target.open('xb') as w:shutil.copyfileobj(r,w,1024*1024)
    if digest(target)!=VIDEO_SHA:raise ValueError("Copied MP4 failed SHA integrity")
    item=dict(id=artifact,title='S01-030／040 动态预演 · 版本锁定',category='previs',purpose=purpose,workflow=0,revision=3,scene='act01/scene01',
              sha256=VIDEO_SHA,source_sha256=source_sha,official_source=doc['id'],source_key=key,source_rel=(ROOT_REL/VIDEO_REL).as_posix(),manifest_sha256=PROV_SHA,
              upstream=links['board'],upstream_chain=links,predecessor=None,prompt='',relative_path=rel,mime='video/mp4',size=target.stat().st_size,
              dimensions=[512,214],duration=8.5,decoded=checked,shots=shots,fps=doc['fps'],created_at=now(),output_config_revision=settings['revision'],formal_asset_written=False)
    (target.parent/'manifest.json').write_text(json.dumps(item,ensure_ascii=False,indent=2),encoding='utf8')
    db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(artifact,json.dumps(item,ensure_ascii=False),str(output)))
    db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(artifact,item['title'],'previs',rel,str(output),VIDEO_SHA,item['size'],item['mime'],'Local Blender scene motion, anchored to formal shots, not approved or adopted by registration'))
    return story.get(db,story.lookup(db,artifact),out,safe,urls)

def position(subject,shot,time):
    if not math.isfinite(time) or not 0<=time<subject['duration']:raise ValueError(f"Clip review second outside [0,{subject['duration']})")
    f=math.floor(time*24+1e-8)
    current=next((s for s in subject['shots'] if s['clip_in_frame']<=f<s['clip_out_frame_exclusive']),None)
    if not current or (shot and current['id']!=shot):raise ValueError("Review time belongs to a different shot")
    return {"clip_seconds":time,"clip_frame":f,"scene_frame":current['in_frame']+f-current['clip_in_frame'],"at_shot":current['id'],"scene":current.get('scene') or subject.get('scene')}
