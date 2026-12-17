from runtime_config import binding, relative, slug
from runtime_config import pin, executable, RUNTIME
"""Exact completed Scene 02 legacy Shot 03, motion-only. Never used as an H3 generated clip."""
import json,re,shutil,subprocess,uuid
from pathlib import Path
from motion_candidates import FFMPEG,FFMPEG_SHA

PROFILE='cockpit-r02'
FORMAL_SHA=pin('cockpit_profile.formal_sha')
ROOT_REL=relative('cockpit_task_root','local/unconfigured/cockpit')
MANIFEST_SHA=pin('cockpit_profile.manifest_sha')
BLEND_SHA=pin('cockpit_profile.blend_sha')
NATIVE_SHA=pin('cockpit_profile.native_sha')
PREVIEW_SHA=pin('cockpit_profile.preview_sha')
FINAL_TASK=slug('cockpit_h3_task','unconfigured-cockpit-task')
EXTERIOR_ID=pin('cockpit_profile.exterior_id')
EXTERIOR_SHA=pin('cockpit_profile.exterior_sha')

def readiness(root):
    return {'source_profile':PROFILE,'shot':'S02-03','scene':'act01/scene02','native_frames':96,'h3_frames':107,'trim_tail_frames':11,
            'scene_in_frame':0,'scene_out_frame_exclusive':96,'reel_in_frame':432,'reel_out_frame_exclusive':528,
            'scope':'legacy formal shot 03, not S01-030; retain hard cut after S01-040',
            'task':FINAL_TASK,'status':'motion-approved-in-native-review; H3 inputs and app-to-job bind not released',
            'blockers':['native neutral guide and same-frame approved beauty SHA','review on exact Nano cabin candidate',
                        'approved cabin-specific input receipt and local generated output history','actual Mandarin dialogue, lip-sync and warning FX content review'],
            'formal_asset_written':False,'queued_by_this_call':False}

def motion_import(db,story,settings,root,out,safe,digest,formal,now,origin,purpose,media_sha,source_sha,shot_ids):
    if source_sha!=FORMAL_SHA or formal.get('sha256')!=FORMAL_SHA or media_sha!=PREVIEW_SHA or shot_ids!=['S02-03']:
        raise ValueError('Exact existing Scene 02 cabin motion proof and formal source pins required')
    task=root/ROOT_REL;manifest=safe(task/relative('cockpit_manifest_file','delivery.json'),task,True)
    blend=safe(task/relative('cockpit_source_blend','work/cockpit.blend'),task,True)
    native=safe(task/relative('cockpit_native_file','output/native-preview.mp4'),task,True)
    raw=safe(task/relative('cockpit_review_file','output/cabin-previs.mp4'),task,True)
    if (digest(manifest),digest(blend),digest(native),digest(raw))!=(MANIFEST_SHA,BLEND_SHA,NATIVE_SHA,PREVIEW_SHA):
        raise ValueError('Cabin motion file or provenance has changed')
    a=story.lookup(db,EXTERIOR_ID)
    if not a or story.get(db,a,out,safe,origin)['sha256']!=EXTERIOR_SHA:raise ValueError('Exact prior exterior cut is missing')
    artifact=uuid.uuid5(uuid.NAMESPACE_URL,f'nano-cockpit:{purpose}:{PREVIEW_SHA}').hex
    hit=story.lookup(db,artifact)
    if hit:return story.get(db,hit,out,safe,origin)
    exe=safe(FFMPEG,FFMPEG.parent,True)
    if digest(exe)!=FFMPEG_SHA:raise ValueError('Approved local FFmpeg changed')
    cmd=[str(exe),'-hide_banner','-nostdin','-xerror','-err_detect','explode','-protocol_whitelist','file','-threads','2','-i',str(raw),
         '-map','0:v:0','-map','0:a:0','-vf','showinfo','-fps_mode','passthrough','-f','null','-']
    check=subprocess.run(cmd,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=45,creationflags=subprocess.CREATE_NO_WINDOW)
    rows=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)\s+.*?\bs:\s*(\d+)x(\d+)',check.stderr)
    if check.returncode or len(rows)!=96 or any(int(n)!=i or abs(float(t)-i/24)>.0001 or (w,h)!=('512','214') for i,(n,t,w,h) in enumerate(rows)):
        raise ValueError('Cabin motion-only proof does not completely decode to 96f@24')
    db.execute('BEGIN IMMEDIATE')
    hit=story.lookup(db,artifact)
    if hit:return story.get(db,hit,out,safe,origin)
    output=out(settings['output'])
    rel=f'nano-cockpit-{artifact}/cabin-previs.mp4'
    target=safe(output/rel,output if output.exists() else output.parent)
    output.mkdir(exist_ok=True);target.parent.mkdir(exist_ok=False)
    with raw.open('rb') as r,target.open('xb') as w:shutil.copyfileobj(r,w)
    if digest(target)!=PREVIEW_SHA:raise ValueError('Copied cockpit preview does not match the exact source SHA')
    item=dict(id=artifact,title='驾驶舱 S02-03 · R02 动态预演（临时音效、无对白）',category='previs',purpose=purpose,workflow=0,revision=2,scene='act01/scene02',
              sha256=PREVIEW_SHA,source_sha256=FORMAL_SHA,official_source=formal['id'],source_key=PROFILE,manifest_sha256=MANIFEST_SHA,
              native_sha256=NATIVE_SHA,blend_sha256=BLEND_SHA,upstream={'id':EXTERIOR_ID,'sha256':EXTERIOR_SHA,'category':'previs','revision':3},
              predecessor=None,prompt='',relative_path=rel,mime='video/mp4',size=target.stat().st_size,dimensions=[512,214],duration=4,
              audio_state='temporary effects only; no dialogue',shots=[dict(id='S02-03',in_frame=0,out_frame_exclusive=96,frames=96,clip_in_frame=0,clip_out_frame_exclusive=96)],
              fps=formal['fps'],created_at=now(),output_config_revision=settings['revision'],formal_asset_written=False)
    (target.parent/'manifest.json').write_text(json.dumps(item,ensure_ascii=False,indent=2),encoding='utf8')
    db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(artifact,json.dumps(item,ensure_ascii=False),str(output)))
    db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(artifact,item['title'],'previs',rel,str(output),PREVIEW_SHA,item['size'],'video/mp4',item['audio_state']))
    return story.get(db,story.lookup(db,artifact),out,safe,origin)
