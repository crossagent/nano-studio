"""A bounded 72+1 frame pilot with three distinct locally approved picture inputs."""
import base64,hashlib,json,re,uuid
from pathlib import Path
from runtime_config import binding,pin,relative,slug
from h3_preparation import MAX,lookup_remote,upload
from story_candidates import png_bytes
from revised_h3 import SHA_GRAPH,SHA_DEF

PROFILE='film-three-picture-pilot'
CAB4='film-three-picture-cockpit-4s'
PROFILES=(PROFILE,CAB4)
TASK=slug('film_pilot_task','unconfigured-film-three-picture')
SHOT=slug('film_pilot_shot','unconfigured-shot')
NATIVE=72
PADDED=73
ROLES=('f0','identity_a','identity_b','guide','prompt','approval')
FILES={'f0':'picture1.png','identity_a':'picture2.png','identity_b':'picture3.png',
       'guide':'video1.mp4','prompt':'prompt.txt','approval':'approval.json'}
def spec(profile):
    if profile==PROFILE:return TASK,SHOT,NATIVE,PADDED,'film_pilot'
    if profile==CAB4:
        return slug('film_cab4_task','unconfigured-film-cab4'),'S02-03',96,107,'film_cab4'
    raise ValueError('Unknown three-picture profile')

def official(formal,shot,profile=PROFILE):
    _,_,native,_,_=spec(profile)
    mark=next((s for s in formal.get('shots',[]) if s['id']==shot),None)
    if shot=='S02-03' and formal.get('cockpit_dialogue'):
        return {'id':shot,'frames':native,'in_frame':0,'out_frame_exclusive':native}
    if profile!=PROFILE or not mark or mark['frames']!=native:raise ValueError('Three-picture pilot requires exact approved formal 72-frame slot')
    return mark

def inspect(g,settings,formal,shot,safe,digest,read,profile=PROFILE):
    task,scoped,native,padded,key=spec(profile)
    if settings['comfy']!=g.COMFY or (not task.startswith('unconfigured-') and shot!=scoped):raise ValueError('Wrong film-pilot slot or endpoint')
    mark=official(formal,shot,profile)
    seal={k:pin(key+'.'+k) for k in ROLES}
    base=g.safe_dir(g.TASKROOT/'comfyui'/task,g.TASKROOT/'comfyui')
    stat=dict(preview_only=True,eligible_for_reel=False,requested_native_dimensions=[608,256],profile=profile,task=task,shot=shot,edit_range=[mark['in_frame'],mark['out_frame_exclusive']],
              native_frames=native,planned_frames=padded,role_order=['Picture1: same-camera first frame',
                'Picture2: identity A','Picture3: identity B','Video1: animated guide'],
              configured=not task.startswith('unconfigured-') and all(seal.values()),submitted=False,generated=False)
    if not stat['configured']:return stat,None
    other=spec(CAB4 if profile==PROFILE else PROFILE)[0]
    if task in set(g.FINAL_TASKS.values())|set(g.REVISED_TASKS.values())|{slug('cockpit_sync_task','unconfigured-cockpit-sync'),other}:
        raise ValueError('A three-picture pilot cannot reuse an existing formal generation task')
    root=safe(g.ROOT/relative(key+'_input_root','local/unconfigured-film-pilot'),g.ROOT)
    paths={k:safe(root/relative(key+'_'+k,name),root,True) for k,name in FILES.items()}
    if any(not 1<=v.stat().st_size<=MAX or digest(v)!=seal[k] for k,v in paths.items()):
        raise ValueError('Three-picture pilot bytes differ from independent approval')
    a=read(paths['approval'],safe,root)
    expected=dict(schema=1,verdict='approved-inputs-only',profile=profile,task=task,shot=shot,
                  formal_sha256=formal['sha256'],scope=[mark['in_frame'],mark['out_frame_exclusive']],
                  roles={k:seal[k] for k in ROLES if k!='approval'},fps=24)
    if not isinstance(a,dict) or any(a.get(k)!=v for k,v in expected.items()) or not str(a.get('review_note','')).strip():
        raise ValueError('Pilot approval must bind exact formal slot, guide and every role SHA, never a film-art signoff')
    if len({seal[x] for x in ('f0','identity_a','identity_b')})!=3:raise ValueError('Three role images must be distinct')
    for k in ('f0','identity_a','identity_b'):
        b=paths[k].read_bytes()
        if hashlib.sha256(b).hexdigest()!=seal[k]:raise ValueError('Picture changed during inspection')
        _,w,h=png_bytes(base64.b64encode(b).decode('ascii'))
        if k=='f0' and (w,h)!=(608,256):raise ValueError('Picture1 must be same-camera 608×256')
    prompt=paths['prompt'].read_text(encoding='utf-8-sig').strip()
    if not prompt or len(prompt)>10000 or not all(x in prompt for x in ('<Picture1>','<Picture2>','<Picture3>','<Video1>')):
        raise ValueError('Prompt must describe each actual connected input role')
    if digest(g.GRAPH)!=SHA_GRAPH or digest(g.DEFINITION)!=SHA_DEF:raise ValueError('Pilot canonical H3 graph changed')
    stat.update(approved_inputs_sha256=seal,formal_sha256=formal['sha256'])
    return stat,(base,paths,seal,prompt,mark)

def graph_for(canonical,names,prompt,seed,task,padded=PADDED):
    if padded not in (73,107):raise ValueError('Only the verified 73 or 107 frame carrier grid is supported')
    import copy
    graph=copy.deepcopy(canonical)
    if list(graph['5']['inputs']['ref_images.ref_image_0'])!=['19',0] or graph['25']['inputs']['image']!=['19',0]:
        raise ValueError('Canonical first-frame H3 wiring changed')
    for node in ('26','27'):
        if node in graph:raise ValueError('Unexpected extra nodes in canonical graph')
    graph['19']['inputs']['image']=names['f0']
    for n,role,index in (('26','identity_a',1),('27','identity_b',2)):
        graph[n]=dict(class_type='LoadImage',inputs={'image':names[role]})
        graph['5']['inputs'][f'ref_images.ref_image_{index}']=[n,0]
    graph['5']['inputs'].update(prompt=prompt,width=608,height=256,length=padded,ref_image_size='match')
    graph['22']['inputs']['file']=names['guide']
    graph['23']['inputs'].update(start_frame=0,length=padded)
    graph['25']['inputs']['frame_idx']=0
    graph['8']['inputs']['noise_seed']=seed
    graph['9']['inputs']['steps']=20
    graph['14']['inputs']['filename_prefix']='studio/'+task
    return graph

def ensure_schema(g):
    classes=g.call(g.COMFY,'/object_info')
    mod=classes.get('MiniMaxH3ReferenceToVideo',{}).get('input',{})
    def capacity(group,prefix,field,count):
        val=mod.get('optional',{}).get(group)
        if not isinstance(val,list) or len(val)!=2 or val[0]!='COMFY_AUTOGROW_V3' or not isinstance(val[1],dict):return False
        outer=val[1]
        template=outer.get('template')
        if not isinstance(template,dict):return False
        # Comfy's live wire places the capacity in the template. Some
        # SDKs expose the corresponding outer shape. Never merge both.
        keys={'prefix','min','max'}
        outer_has=bool(keys & outer.keys())
        inner_has=bool(keys & template.keys())
        if outer_has==inner_has:return False
        limits=template if inner_has else outer
        schema=template.get('input')
        required=schema.get('required') if isinstance(schema,dict) else None
        shape=required.get(field) if isinstance(required,dict) else None
        minimum=limits.get('min',0)
        return (limits.get('prefix')==prefix and isinstance(shape,list) and shape and shape[0]=='IMAGE'
                and type(limits.get('max')) is int and limits['max']>=count
                and type(minimum) is int and 0<=minimum<=count)
    if not (capacity('ref_images','ref_image_','ref_image',3) and capacity('ref_videos','ref_video_','ref_video',1)):
        raise ValueError('Live H3 node does not expose three real reference images and guide video')
    for node,key in (('LoadImage','image'),('LoadVideo','file')):
        opt=classes.get(node,{}).get('input',{}).get('required',{}).get(key,[])
        if not isinstance(opt,list) or not opt or not (isinstance(opt[0],list) or (opt[0]=='COMBO' and isinstance(opt[-1],dict) and isinstance(opt[-1].get('options'),list))):
            raise ValueError('Live ComfyUI combo schema does not support bounded pilot inputs')

def state(g,settings,doc,shot,safe,digest,read,decode,op,confirmed,profile=PROFILE):
    task,_,native,padded,key=spec(profile)
    stat,private=inspect(g,settings,doc,shot,safe,digest,read,profile)
    if op=='h3_status':
        if private:
            base=private[0]
            stat.update(prepared=(base/'pilot-inputs.json').is_file(),submitted=(base/'submission.json').is_file(),
                        collected=(base/'outputs.json').is_file())
        return stat
    if not confirmed or private is None:raise ValueError('Exact input approval and explicit execution confirmation required')
    base,paths,seal,prompt,mark=private
    names={k:f'nano-three-{k.replace("_","-")}-{seal[k][:24]}.{ "mp4" if k=="guide" else "png"}' for k in ('f0','identity_a','identity_b','guide')}
    canonical=read(g.GRAPH,safe,g.GRAPH.parent)
    graph=graph_for(canonical,names,prompt,binding(key+'_seed',1703),task,padded)
    receipt=dict(profile=profile,task=task,sha256=seal,uploaded=names,source_sha256=doc['sha256'])
    if op=='h3_prepare':
        ensure_schema(g)
        guide_proof=decode(paths['guide'],padded,safe,digest,required_tail_hold=padded-native)
        if guide_proof.get('frames')!=padded or guide_proof.get('audio'):
            # The shared decoder already rejects any wrong count; no AV upload if it did not verify.
            raise ValueError('Guide did not report the exact decoded frame count')
        base.mkdir(parents=True,exist_ok=True)
        prepared=base/'pilot-inputs.json'
        if prepared.exists():
            if read(prepared,safe,base)!=receipt or any(lookup_remote(g,v)!=seal[k] for k,v in names.items()):
                raise ValueError('Existing private pilot receipt mismatch')
            return {**stat,'prepared':True,'reused':True}
        with (base/'prepare.lock').open('x'):pass
        try:
            for k,v in names.items():upload(g,paths[k],v,seal[k],'mp4' if k=='guide' else 'png')
            g.atomic_exclusive_json(prepared,receipt)
        finally:(base/'prepare.lock').unlink()
        return {**stat,'prepared':True,'reused':False}
    if read(base/'pilot-inputs.json',safe,base)!=receipt or any(lookup_remote(g,v)!=seal[k] for k,v in names.items()):
        raise ValueError('Prepare and verify every remote input before execution or collection')
    if op=='h3_submit':
        if any((base/x).exists() for x in ('execution.json','workflow.json','submission.json')):
            raise ValueError('An existing or uncertain pilot execution cannot be submitted again')
        ensure_schema(g)
        if not g.nano_h3_status()['h3_execute_ready']:raise ValueError('Existing H3 VRAM/commit/RAM/queue guards not satisfied')
        g.atomic_exclusive_json(base/'execution.json',{'endpoint':g.COMFY,'profile':profile,'status':'reserved'})
        g.atomic_exclusive_json(base/'workflow.json',graph)
        actual=g.call(g.COMFY,'/prompt',{'prompt':graph})
        job=str(uuid.UUID(actual['prompt_id']))
        g.atomic_exclusive_json(base/'submission.json',actual)
        return {**stat,'submitted':True,'prompt_id':job}
    if op!='h3_collect':raise ValueError('Unknown film pilot operation')
    job,item=history(g,base,graph,safe,read,profile)
    if (base/'outputs.json').exists():
        rows=read(base/'outputs.json',safe,base)
        if not isinstance(rows,list) or len(rows)!=1 or rows[0].get('node')!='14' or rows[0].get('remote')!=output_receipt(item.get('outputs'),graph):raise ValueError('Ambiguous existing pilot collection')
        safe(base/rows[0]['local'],base/'output',True)
        return {**stat,'collected':True,'reused':True,'prompt_id':job}
    return g.run('clip',task,'comfyui',['collect',task],False)

def output_receipt(outputs,expected):
    """The input-node thumbnail is not a generated result."""
    if not isinstance(outputs,dict) or set(outputs) not in ({'14'},{'14','22'}):
        raise ValueError('Unexpected ComfyUI pilot output nodes')
    def image_at(node):
        value=outputs.get(node)
        if not isinstance(value,dict) or not isinstance(value.get('images'),list) or len(value['images'])!=1:
            raise ValueError('Pilot history requires one correctly scoped media locator per displayed node')
        entry=value['images'][0]
        if not isinstance(entry,dict) or set(value)-{'images','animated'}:
            raise ValueError('Unexpected pilot media preview shape')
        if 'animated' in value and value['animated']!=[True]:raise ValueError('Unexpected pilot media preview flags')
        return entry
    if '22' in outputs:
        guide=image_at('22')
        if (guide.get('type'),guide.get('subfolder'),guide.get('filename'))!=(
             'input','',expected['22']['inputs']['file']):
            raise ValueError('LoadVideo history does not match the pinned read-only guide')
    out=image_at('14')
    folder,base=expected['14']['inputs']['filename_prefix'].split('/',1)
    name=out.get('filename')
    if (out.get('type')!='output' or out.get('subfolder')!=folder or not isinstance(name,str)
        or not re.fullmatch(re.escape(base)+r'_[0-9]{5,}_[.]mp4',name)):
        raise ValueError('Only the unique task-scoped generated SaveVideo MP4 is valid')
    return out

def history(g,base,expected,safe,read,profile=PROFILE):
    job=str(uuid.UUID(read(base/'submission.json',safe,base)['prompt_id']))
    execution=read(base/'execution.json',safe,base)
    if execution.get('endpoint')!=g.COMFY or execution.get('profile')!=profile or read(base/'workflow.json',safe,base)!=expected:
        raise ValueError('Local pilot graph or execution envelope changed')
    item=g.call(g.COMFY,'/history/'+job).get(job,{})
    status=item.get('status',{})
    prompt=item.get('prompt')
    if status.get('status_str')!='success' or status.get('completed') is not True or not isinstance(prompt,list) or len(prompt)<3 or prompt[2]!=expected:
        raise ValueError('Three-picture run has no exact successful live graph history')
    output_receipt(item.get('outputs'),expected)
    return job,item

def registration(g,settings,doc,shot,safe,digest,read,profile=PROFILE):
    task,_,native,padded,key=spec(profile)
    stat,x=inspect(g,settings,doc,shot,safe,digest,read,profile)
    if x is None:raise ValueError('No sealed three-picture task')
    base,paths,seal,prompt,mark=x
    names={k:f'nano-three-{k.replace("_","-")}-{seal[k][:24]}.{ "mp4" if k=="guide" else "png"}' for k in ('f0','identity_a','identity_b','guide')}
    receipt=dict(profile=profile,task=task,sha256=seal,uploaded=names,source_sha256=doc['sha256'])
    if read(base/'pilot-inputs.json',safe,base)!=receipt or any(lookup_remote(g,v)!=seal[k] for k,v in names.items()):
        raise ValueError('Exact pilot inputs are absent or changed on local ComfyUI')
    graph=graph_for(read(g.GRAPH,safe,g.GRAPH.parent),names,prompt,binding(key+'_seed',1703),task,padded)
    job,item=history(g,base,graph,safe,read,profile)
    return base,job,item,seal,mark,graph
