"""Register one bound local editorial derivative of a returned actual H3 shot."""
import json,re,shutil,uuid
from runtime_config import relative,pin,binding,slug
from revised_h3 import clip_mono

PROFILE='local-editorial'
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

def design(db,story,g,source_id,sha,out,safe,digest,origin,doc):
    row=story.lookup(db,source_id)
    if not row:raise ValueError('Unknown original H3 source')
    a=story.get(db,row,out,safe,origin);h=a.get('h3_provenance') or {};s=a.get('shots') or []
    if not (0<FRAMES<=158 and OUT_FRAME-IN_FRAME==FRAMES and 0<EDIT_START<EDIT_STOP<FRAMES and EDIT_START<=ACCENT_IN<=ACCENT_OUT<EDIT_STOP):
        raise ValueError('No exact approved machine-local editorial scope')
    if not doc.get('sha256') or (a['category'],a['purpose'],a['mime'],a['sha256'],a['source_sha256'],h.get('source_profile'),h.get('engine'))!=(
        'shot','production','video/mp4',sha,doc['sha256'],SOURCE_PROFILE,'local ComfyUI MiniMax H3'):
        raise ValueError('Correction requires exact original generated H3 candidate, not a preview or prior derivative')
    if len(s)!=1 or (s[0]['id'],s[0]['in_frame'],s[0]['out_frame_exclusive'],s[0]['frames'])!=(SHOT,IN_FRAME,OUT_FRAME,FRAMES):
        raise ValueError('Only the returned configured formal editorial scope is supported')
    if not re.fullmatch('[a-f0-9]{64}',str(h.get('raw_sha256'))):raise ValueError('Original H3 output SHA is missing')
    actual_prompt=str(uuid.UUID(h.get('prompt_id','')))
    if not h.get('raw_decoded',{}).get('audio'):raise ValueError('Original generated audio is missing')
    last=next((r for r in a['history'] if r['shot'] in ('',SHOT)),None)
    if not last or last['action']!='return' or last['sha']!=sha:
        raise ValueError('Latest original exact-SHA review must be a recorded return')
    seal={k:pin('local_editorial.'+k) for k in PATHS}
    if not all(seal.values()):raise ValueError('Local editorial output/receipt/recipe bindings are incomplete')
    base=g.ROOT/ROOT
    actual={k:safe(base/q,base,True) for k,q in PATHS.items()}
    for k,q in actual.items():
        cap=40*1024*1024 if k=='media' else 65536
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
    if frames!=list(range(EDIT_START,EDIT_STOP)) or reviewed.get('new_accents')!=[ACCENT_IN,ACCENT_OUT] or not isinstance(reviewed.get('audio_processing'),dict):
        raise ValueError('Local editorial receipt does not match the bounded edit review window')
    plan=dict(parent_id=source_id,parent_sha256=sha,shot=SHOT,source_profile=h['source_profile'],source_review=last['id'],
              original_prompt_id=actual_prompt,original_raw_sha256=h['raw_sha256'],source_sha256=a['source_sha256'],
              editorial_receipt_sha256=seal['receipt'],editorial_recipe_sha256=seal['recipe'],output_sha256=seal['media'],
              affected_local_frames=[EDIT_START,EDIT_STOP],duration=FRAMES/24,frames=FRAMES,scene_in_frame=IN_FRAME,scene_out_frame_exclusive=OUT_FRAME,
              treatment='Localized recovery/correction from existing H3 images and original-audio retiming; no new inference',
              assessment='Technical lineage only; independent picture/sound review still required',generation_submitted=False)
    src=safe(out(row['output'])/a['relative_path'],out(row['output']),True)
    return plan,a,src,actual['media']

def register(g,db,story,settings,source_id,sha,out,safe,digest,origin,doc,now,decode):
    plan,parent,source,media=design(db,story,g,source_id,sha,out,safe,digest,origin,doc)
    key=uuid.uuid5(uuid.NAMESPACE_URL,'nano-local-editorial:'+source_id+':'+plan['output_sha256']).hex
    got=story.lookup(db,key)
    if got:return story.get(db,got,out,safe,origin)
    queue=g.call(g.COMFY,'/queue')
    if not isinstance(queue.get('queue_running'),list) or not isinstance(queue.get('queue_pending'),list) or queue['queue_running'] or queue['queue_pending']:
        raise ValueError('Local ComfyUI must be idle before bounded technical decode')
    source_check=decode(source,FRAMES,safe,digest)
    measured=decode(media,FRAMES,safe,digest,require_unique=True)
    if not (source_check.get('audio') and measured.get('audio')):raise ValueError('Original or corrected audio missing')
    a=clip_mono(source,safe,digest);b=clip_mono(media,safe,digest)
    if len(a)!=FRAMES or len(b)!=FRAMES:raise ValueError('Frame positions do not match')
    diffs=[sum(abs(x-y) for x,y in zip(m,n))/len(m) for m,n in zip(a,b)]
    outside=max(diffs[:EDIT_START]+diffs[EDIT_STOP:]);inside=max(diffs[EDIT_START:EDIT_STOP])
    if outside>5.0 or inside<2.0:
        raise ValueError('Editorial is unchanged or differs too far outside its pinned picture window')
    db.execute('BEGIN IMMEDIATE')
    got=story.lookup(db,key)
    if got:return story.get(db,got,out,safe,origin)
    dest=out(settings['output']);rel=f'nano-editorial-{key}/local-shot-correction.mp4'
    path=safe(dest/rel,dest if dest.exists() else dest.parent)
    dest.mkdir(exist_ok=True);path.parent.mkdir(exist_ok=False)
    with media.open('rb') as r,path.open('xb') as w:shutil.copyfileobj(r,w)
    checksum=digest(path)
    if checksum!=plan['output_sha256']:raise ValueError('Copied editorial bytes changed')
    provenance={**plan,'verified_timing':measured,'gray_comparison':{'outside_max':round(outside,3),'within_max':round(inside,3)}}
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
