"""Explicit exterior reshoots; never repoints existing formal tasks."""
import base64,copy,hashlib,json,re,uuid
from runtime_config import binding,pin,relative,slug
from h3_preparation import MAX,lookup_remote,upload
from story_candidates import png_bytes
from revised_h3 import SHA_GRAPH,SHA_DEF,visual_gate
from three_picture_h3 import ensure_schema,output_receipt

PROFILE='film-exterior-locked-revision'
SLOTS={'S01-010':(0,144,158),'S01-020':(144,228,90),'S01-030':(228,300,73),'S01-040':(300,432,141)}
FILES={'f0':'approved-look-f0.png','guide':'guide-padded.mp4','native':'native-white-model.mp4',
       'gray_f0':'native-white-f0.png','workpiece':'source.blend','prompt':'prompt.txt','approval':'input-approval.json'}

def task_for(shot):
    if shot not in SLOTS:raise ValueError('Select an exact exterior shot')
    return slug('film_exterior_'+shot[-3:]+'_task','unconfigured-exterior-'+shot[-3:])

def tasks():
    return {task_for(s) for s in SLOTS if not task_for(s).startswith('unconfigured-')}

def inspect(g,cfg,formal,shot,safe,digest,read):
    task=task_for(shot); tag='film_exterior_'+shot[-3:]
    start,stop,padded=SLOTS[shot];native=stop-start
    if cfg['comfy']!=g.COMFY:raise ValueError('Exterior reshoot must use configured loopback')
    mark=next((v for v in formal.get('shots',[]) if v['id']==shot),None)
    if not mark or (mark['in_frame'],mark['out_frame_exclusive'],mark['frames'])!=(start,stop,native):raise ValueError('Exterior shot table has changed')
    pins={k:pin(tag+'.'+k) for k in FILES}
    stat=dict(profile=PROFILE,task=task,shot=shot,source_scope=[start,stop],native_frames=native,planned_frames=padded,
              requested_native_dimensions=[608,256],configured=not task.startswith('unconfigured-') and all(pins.values()),submitted=False)
    if not stat['configured']:return stat,None
    if (list(task_for(x) for x in SLOTS).count(task)!=1 or task in set(g.FINAL_TASKS.values())|set(g.REVISED_TASKS.values())|{
        slug('cockpit_sync_task','unconfigured-cockpit-sync'),slug('film_pilot_task','unconfigured-film-three-picture'),slug('film_cab4_task','unconfigured-film-cab4')}):
        raise ValueError('New exterior revision must have its own distinct nonhistorical task')
    root=safe(g.ROOT/relative(tag+'_input_root','local/unconfigured-exterior'),g.ROOT)
    paths={k:safe(root/relative(tag+'_'+k,name),root,True) for k,name in FILES.items()}
    for k,f in paths.items():
        cap=384*1024**2 if k=='workpiece' else MAX
        if not 1<=f.stat().st_size<=cap or digest(f)!=pins[k]:raise ValueError('Exterior input bytes not sealed: '+k)
    if paths['workpiece'].suffix.lower()!='.blend':raise ValueError('Editable Blender source required')
    expected=dict(schema=1,profile=PROFILE,task=task,shot=shot,scope=[start,stop],fps=24,formal_sha256=formal['sha256'],
                  verdict='approved-inputs-only',roles={k:v for k,v in pins.items() if k!='approval'})
    approval=read(paths['approval'],safe,root)
    if (not isinstance(approval,dict) or any(approval.get(k)!=v for k,v in expected.items()) or
        not isinstance(approval.get('camera'),str) or not 1<=len(approval['camera'])<=128 or
        not isinstance(approval.get('review_note'),str) or len(approval['review_note'].strip())<12):
        raise ValueError('Exact independently checked same-camera frame, source and neutral guide required')
    if pins['f0']==pins['gray_f0']:raise ValueError('Neutral F0 is not an approved look image')
    for land in ('f0','gray_f0'):
        b=paths[land].read_bytes()
        if hashlib.sha256(b).hexdigest()!=pins[land]:raise ValueError('F0 changed during inspection')
        _,w,h=png_bytes(base64.b64encode(b).decode('ascii'))
        if (w,h)!=(608,256):raise ValueError('Exterior same-camera still does not match guide raster')
    prompt=paths['prompt'].read_text(encoding='utf-8-sig').strip()
    if (not prompt or len(prompt)>10000 or '<Picture1>' not in prompt or '<Video1>' not in prompt or
        re.findall(r'<Picture(?!1>)[^>]+>',prompt) or re.findall(r'<Video(?!1>)[^>]+>',prompt)):
        raise ValueError('Exterior prompt must refer to only the one real approved photo and neutral guide')
    if digest(g.GRAPH)!=SHA_GRAPH or digest(g.DEFINITION)!=SHA_DEF:raise ValueError('Canonical exterior graph changed')
    base=g.safe_dir(g.TASKROOT/'comfyui'/task,g.TASKROOT/'comfyui')
    stat.update(ready_inputs_sha256=pins,approved_camera=approval['camera'],source_workpiece_sha256=pins['workpiece'],
                prepared=(base/'exterior-inputs.json').is_file(),submitted=(base/'submission.json').is_file(),
                collected=(base/'outputs.json').is_file())
    return stat,(base,paths,pins,prompt,mark,approval['camera'],tag)

def compile_graph(canonical,names,prompt,seed,task,frames):
    if frames not in tuple(v[2] for v in SLOTS.values()):raise ValueError('Unsupported exterior native H3 carrier')
    g=copy.deepcopy(canonical)
    if (g['5']['inputs']['ref_images.ref_image_0'],g['25']['inputs']['image'])!=(['19',0],['19',0]):raise ValueError('Single-photo pinned graph changed')
    g['19']['inputs']['image']=names['f0']
    g['22']['inputs']['file']=names['guide']
    g['23']['inputs'].update(start_frame=0,length=frames)
    g['25']['inputs']['frame_idx']=0
    g['5']['inputs'].update(prompt=prompt,width=608,height=256,length=frames,ref_image_size='match')
    g['8']['inputs']['noise_seed']=seed
    g['9']['inputs']['steps']=20
    g['14']['inputs']['filename_prefix']='studio/'+task
    return g

def context(g,stat,x,safe,read):
    base,paths,pins,prompt,mark,camera,tag=x
    names={k:f'nano-exterior-{stat["shot"].lower()}-{pins[k][:24]}.{ext}' for k,ext in (('f0','png'),('guide','mp4'))}
    graph=compile_graph(read(g.GRAPH,safe,g.GRAPH.parent),names,prompt,binding(tag+'_seed',1703),stat['task'],stat['planned_frames'])
    entry=dict(profile=PROFILE,task=stat['task'],shot=stat['shot'],scope=stat['source_scope'],
               camera=camera,sha256=pins,uploaded=names)
    return names,graph,entry

def receipt(g,base,expected,safe,read):
    uuid_actual=str(uuid.UUID(read(base/'submission.json',safe,base)['prompt_id']))
    local=read(base/'execution.json',safe,base)
    if local.get('profile')!=PROFILE or local.get('endpoint')!=g.COMFY or read(base/'workflow.json',safe,base)!=expected:
        raise ValueError('Exterior execution differs from its sealed source task')
    item=g.call(g.COMFY,'/history/'+uuid_actual).get(uuid_actual,{})
    status=item.get('status',{}); graph=item.get('prompt')
    if status.get('status_str')!='success' or status.get('completed') is not True or not isinstance(graph,list) or len(graph)<3 or graph[2]!=expected:
        raise ValueError('No successful exact exterior run in local history')
    return uuid_actual,item,output_receipt(item.get('outputs'),expected)

def ready_remote(g,base,pins,names,entry,safe,read):
    if read(base/'exterior-inputs.json',safe,base)!=entry or any(lookup_remote(g,n)!=pins[k] for k,n in names.items()):
        raise ValueError('Exterior approved exact inputs are not verified on local ComfyUI')

def operate(g,cfg,formal,shot,safe,digest,read,decode,op,confirmed):
    stat,x=inspect(g,cfg,formal,shot,safe,digest,read)
    if op=='h3_status':return stat
    if not confirmed or not x:raise ValueError('Scope preparation requires approved exact inputs and confirmation')
    base,paths,pins,_,_,_,_=x
    names,graph,entry=context(g,stat,x,safe,read)
    task=stat['task']
    if op=='h3_prepare':
        ensure_schema(g)
        a=decode(paths['native'],stat['native_frames'],safe,digest)
        b=decode(paths['guide'],stat['planned_frames'],safe,digest,required_tail_hold=stat['planned_frames']-stat['native_frames'])
        if a['audio'] or b['audio']:raise ValueError('Use white-model guide video without production audio')
        visual_gate(paths['native'],paths['guide'],paths['gray_f0'],{'native_frames':stat['native_frames'],'h3_frames':stat['planned_frames']},safe,digest)
        base.mkdir(parents=True,exist_ok=True)
        f=base/'exterior-inputs.json'
        if f.exists():
            ready_remote(g,base,pins,names,entry,safe,read)
            return {**stat,'prepared':True,'reused':True}
        lock=base/'prepare.lock'
        with lock.open('x'):pass
        try:
            for k,name in names.items():upload(g,paths[k],name,pins[k],'mp4' if k=='guide' else 'png')
            g.atomic_exclusive_json(f,entry)
        finally:lock.unlink()
        return {**stat,'prepared':True}
    ready_remote(g,base,pins,names,entry,safe,read)
    if op=='h3_submit':
        if any((base/k).exists() for k in ('execution.json','submission.json','workflow.json')):
            raise ValueError('Exterior task already used or uncertain; do not resubmit')
        ensure_schema(g)
        if not g.nano_h3_status()['h3_execute_ready']:raise ValueError('Comfy queue and resource guards not satisfied')
        g.atomic_exclusive_json(base/'execution.json',{'endpoint':g.COMFY,'profile':PROFILE,'status':'reserved'})
        g.atomic_exclusive_json(base/'workflow.json',graph)
        started=g.call(g.COMFY,'/prompt',{'prompt':graph})
        uid=str(uuid.UUID(started['prompt_id']))
        g.atomic_exclusive_json(base/'submission.json',started)
        return {**stat,'prompt_id':uid,'submitted':True}
    if op!='h3_collect':raise ValueError('Invalid exterior operation')
    uid,_,result=receipt(g,base,graph,safe,read)
    if (base/'outputs.json').is_file():
        rows=read(base/'outputs.json',safe,base)
        if not isinstance(rows,list) or len(rows)!=1 or rows[0].get('node')!='14' or rows[0].get('remote')!=result:
            raise ValueError('Already-collected exterior receipt conflicts with actual generated result')
        safe(base/rows[0]['local'],base/'output',True)
        return {**stat,'collected':True,'prompt_id':uid,'reused':True}
    return g.run('clip',task,'comfyui',['collect',task],False)

def registration(g,cfg,formal,shot,safe,digest,read):
    stat,x=inspect(g,cfg,formal,shot,safe,digest,read)
    if not x:raise ValueError('No approved exterior reshoot')
    base,_,pins,_,mark,_,_=x
    names,graph,entry=context(g,stat,x,safe,read)
    ready_remote(g,base,pins,names,entry,safe,read)
    uid,item,_=receipt(g,base,graph,safe,read)
    return base,uid,item,pins,mark,graph
