"""Independent action and film-art sign-off. A look anchor is only a reference."""
import base64,hashlib,json,re,uuid
from story_candidates import png_bytes
from runtime_config import RUNTIME,binding,pin,relative

SHOTS=('S01-010','S01-020','S01-030','S01-040','S02-03')
DIMENSIONS=('motion-continuity','film-art')

def reference(root,safe,shot):
    if shot not in SHOTS:raise ValueError('Unknown motion or film review shot')
    tag=shot.lower().replace('-','_')
    sha=pin('film_reference.'+tag)
    if not sha:return None
    location=binding('film_reference_location','runtime')
    if location not in ('runtime','project'):raise ValueError('Film reference must be under an authorized project or runtime root')
    base=RUNTIME if location=='runtime' else root
    f=safe(base/relative('film_reference_'+tag,'unconfigured.png'),base,True)
    if f.suffix.lower()!='.png' or not 24<f.stat().st_size<=12*1024*1024:
        raise ValueError('Invalid private look reference')
    data=f.read_bytes()
    if data[:8]!=b'\x89PNG\r\n\x1a\n' or hashlib.sha256(data).hexdigest()!=sha:
        raise ValueError('Look reference checksum differs from sealed image')
    _,w,h=png_bytes(base64.b64encode(data).decode('ascii'))
    if not (32<=w<=4096 and 32<=h<=4096 and w*h<=8388608):raise ValueError('Reference exceeds visual bounds')
    return (sha,data)

def metadata(root,safe,shot,origin):
    try:r=reference(root,safe,shot)
    except (OSError,ValueError):return None
    if not r:return None
    return dict(shot_id=shot,sha256=r[0],url=f'{origin}/film-reference/{shot}/{r[0]}',reference_only=True)

def current(history,dimension,shot,sha,frames,reference_sha=None):
    latest=next((t for t in history if t.get('review_dimension')==dimension and t.get('shot')==shot),None)
    if not latest or latest.get('sha')!=sha or latest.get('action')!='approve' or latest.get('reviewed_frames')!=[0,frames]:
        return None
    if dimension=='film-art' and (not reference_sha or latest.get('look_reference_sha256')!=reference_sha):
        return None
    return latest['id']

def saved_cockpit_lock(root,safe):
    """No live generation service calls: verify the previously collected local graph/history."""
    from runtime_config import slug
    from revised_h3 import SHA_GRAPH,SHA_DEF
    from three_picture_h3 import CAB4,FILES,graph_for,output_receipt,spec
    task,shot,_,padded,key=spec(CAB4)
    if task.startswith('unconfigured-'):return None
    def blob(path,base,limit=8*1024*1024):
        file=safe(path,base,True)
        if not 1<=file.stat().st_size<=limit:raise ValueError('Saved H3 evidence is outside bounds')
        return file.read_bytes()
    def doc(path,base):return json.loads(blob(path,base).decode('utf-8-sig'))
    try:
        proof=safe(root/relative('project_tasks_dir','local/unconfigured/tasks')/'comfyui'/task,root)
        workspace=safe(root/relative(key+'_input_root','local/unconfigured-film-pilot'),root)
        seals={k:pin(key+'.'+k) for k in ('f0','identity_a','identity_b','guide','prompt','approval')}
        if not all(re.fullmatch('[a-f0-9]{64}',v) for v in seals.values()):return None
        src=blob(workspace/relative(key+'_prompt',FILES['prompt']),workspace,16000)
        app=blob(workspace/relative(key+'_approval',FILES['approval']),workspace,80000)
        if hashlib.sha256(src).hexdigest()!=seals['prompt'] or hashlib.sha256(app).hexdigest()!=seals['approval']:return None
        receipt=doc(proof/'pilot-inputs.json',proof)
        names={k:f'nano-three-{k.replace("_","-")}-{seals[k][:24]}.{ "mp4" if k=="guide" else "png"}' for k in ('f0','identity_a','identity_b','guide')}
        if receipt.get('sha256')!=seals or receipt.get('uploaded')!=names or receipt.get('profile')!=CAB4 or receipt.get('task')!=task:return None
        formal_sha=receipt.get('source_sha256')
        approval=json.loads(app.decode('utf-8-sig'))
        if any(approval.get(k)!=v for k,v in dict(profile=CAB4,task=task,shot=shot,scope=[0,96],fps=24,formal_sha256=formal_sha,
               verdict='approved-inputs-only',roles={k:v for k,v in seals.items() if k!='approval'}).items()):return None
        official=root/'platform/comfyui/workflows'
        raw=blob(official/'minimax-h3-previs-firstframe.api.json',official)
        definition=blob(official/'minimax-h3-previs-firstframe.definition.json',official)
        if hashlib.sha256(raw).hexdigest()!=SHA_GRAPH or hashlib.sha256(definition).hexdigest()!=SHA_DEF:return None
        graph=graph_for(json.loads(raw.decode('utf-8-sig')),names,src.decode('utf-8-sig').strip(),
                        binding(key+'_seed',1703),task,padded)
        executed=blob(proof/'workflow.json',proof)
        if json.loads(executed.decode('utf-8-sig'))!=graph:return None
        launch=doc(proof/'execution.json',proof)
        if launch.get('profile')!=CAB4 or not re.fullmatch('http://127[.]0[.]0[.]1:8[0-9]{3}',str(launch.get('endpoint'))):return None
        uid=str(uuid.UUID(doc(proof/'submission.json',proof)['prompt_id']))
        history=doc(proof/'history.json',proof)
        saved=history.get('prompt')
        if (not isinstance(saved,list) or len(saved)<3 or saved[1]!=uid or saved[2]!=graph or
            history.get('status',{}).get('status_str')!='success' or history['status'].get('completed') is not True):return None
        outputs=doc(proof/'outputs.json',proof)
        if not isinstance(outputs,list) or len(outputs)!=1 or outputs[0].get('node')!='14' or outputs[0].get('remote')!=output_receipt(history.get('outputs'),graph):return None
        file=safe(proof/outputs[0]['local'],proof/'output',True)
        if not 1<=file.stat().st_size<=40*1024*1024:return None
        with file.open('rb') as f:raw_sha=hashlib.file_digest(f,'sha256').hexdigest()
        return dict(source_sha256=formal_sha,prompt_id=uid,pilot_prompt_sha256=seals['prompt'],workflow_sha256=SHA_GRAPH,
            executed_graph_sha256=hashlib.sha256(executed).hexdigest(),pilot_input_approval_sha256=seals['approval'],
            ordered_picture_sha256=[seals[x] for x in ('f0','identity_a','identity_b')],white_model_sha256=seals['guide'],
            raw_sha256=raw_sha,raw_path=file.relative_to(root).as_posix())
    except (OSError,ValueError,TypeError,AttributeError,KeyError):return None

def registered_cockpit_lock(root,safe,digest,asset,output):
    lock=saved_cockpit_lock(root,safe)
    if lock is None:return None
    try:
        expected_id=uuid.uuid5(uuid.NAMESPACE_URL,'nano-h3:S02-03:'+lock['prompt_id']+':'+lock['raw_sha256']).hex
        rel=f'nano-h3-{expected_id}/s02-03-conformed.mp4'
        if asset.get('id')!=expected_id or asset.get('relative_path')!=rel:return None
        video=safe(output/rel,output,True)
        receipt=safe(video.parent/'manifest.json',output,True)
        if not 1<=receipt.stat().st_size<=128000:return None
        manifest=json.loads(receipt.read_text(encoding='utf-8-sig'))
        if any(manifest.get(k)!=asset.get(k) for k in ('id','relative_path','sha256','size','source_sha256','shots','duration','fps','scene','h3_provenance')):
            return None
        exact=digest(video)
        if video.stat().st_size!=manifest['size'] or exact!=manifest['sha256']:return None
        return {**lock,'conformed_candidate_id':expected_id,'conformed_sha256':exact,
                'registration_manifest_sha256':digest(receipt)}
    except (OSError,TypeError,KeyError,ValueError,AttributeError):return None

def exact_cockpit_four_second(asset,lock=None):
    """Qualify the actual 96f cut for independent picture review, not release."""
    h=asset.get('h3_provenance') or {}
    rows=asset.get('shots') or []
    if (asset.get('category'),asset.get('purpose'),asset.get('mime'),asset.get('scene'),asset.get('duration'),
        h.get('source_profile'),h.get('engine'),h.get('preview_only'),h.get('tail_trim_frames'))!=(
        'shot','production','video/mp4','act01/scene02',4,'film-three-picture-cockpit-4s','local ComfyUI MiniMax H3',True,11):
        return False
    if len(rows)!=1 or any(rows[0].get(k)!=v for k,v in dict(id='S02-03',in_frame=0,out_frame_exclusive=96,frames=96,
                                                            clip_in_frame=0,clip_out_frame_exclusive=96).items()):
        return False
    if h.get('eligible_for_reel') is not False or not isinstance(lock,dict):return False
    raw=h.get('raw_decoded') or {}
    if (raw.get('frames'),raw.get('width'),raw.get('height'),raw.get('fps'))!=(107,608,256,24):
        return False
    try: job=str(uuid.UUID(h.get('prompt_id','')))
    except (ValueError,TypeError,AttributeError):return False
    if job!=h.get('prompt_id'):return False
    pics=h.get('ordered_picture_sha256')
    if not isinstance(pics,list) or len(pics)!=3 or len(set(map(str,pics)))!=3 or pics[0]!=h.get('first_frame_sha256'):
        return False
    hashes=('raw_sha256','white_model_sha256','executed_graph_sha256','pilot_input_approval_sha256','pilot_prompt_sha256','workflow_sha256')
    required=(*hashes,'prompt_id','raw_path','ordered_picture_sha256')
    return (all(re.fullmatch('[a-f0-9]{64}',str(x)) for x in (asset.get('sha256'),asset.get('source_sha256'),*pics,*(h.get(k) for k in hashes)))
            and asset.get('source_sha256')==lock.get('source_sha256')
            and asset.get('id')==lock.get('conformed_candidate_id') and asset.get('sha256')==lock.get('conformed_sha256') and all(k in lock and h.get(k)==lock[k] for k in required))

def stamp(root,safe,asset,review,shot,position,dimension,look_sha,whole_clip,registration_lock=None):
    if dimension not in DIMENSIONS or asset.get('category')!='shot' or asset.get('mime')!='video/mp4' or asset.get('purpose')!='production' or asset.get('audition'):
        raise ValueError('Use this review only on the exact played production shot')
    if not (asset.get('h3_provenance') or asset.get('h3_derivative')):
        raise ValueError('A Blender preview or still does not qualify for film sign-off')
    if asset.get('h3_provenance',{}).get('preview_only') and not exact_cockpit_four_second(asset,registration_lock):
        raise ValueError('A short technical pilot is not a formal delivery shot')
    shots=asset.get('shots') or []
    if len(shots)!=1 or shot not in SHOTS or shots[0]['id']!=shot or not position:
        raise ValueError('Select the exact shot and actual playback position')
    length=shots[0]['frames']
    if not 0<=position['clip_frame']<length:raise ValueError('Observed frame exceeds this clip')
    if review=='approve' and not whole_clip:raise ValueError('Approval requires an explicit review of the whole moving clip, not a first frame')
    if dimension=='film-art':
        ref=reference(root,safe,shot)
        if not ref or look_sha!=ref[0]:raise ValueError('Film-art requires the exact current visual-reference SHA')
    elif look_sha:raise ValueError('Look references belong only to film-art review')
    position.update(review_dimension=dimension,look_reference_sha256=look_sha or None,
                    reviewed_frames=[0,length] if whole_clip else None)
    return position
