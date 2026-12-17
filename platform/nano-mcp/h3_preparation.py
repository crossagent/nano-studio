"""Prepare the already approved R6 front two shots, without queueing any model."""
import base64,hashlib,json,os,re,struct,uuid
from pathlib import Path
from urllib.request import Request
from urllib.error import HTTPError
from urllib.parse import urlencode
from story_candidates import png_bytes, PNG_MAX

MAX=40*1024*1024
SHOTS={'S01-010','S01-020'}

def combo(node,name,field):
    spec=node.get(name,{}).get('input',{}).get('required',{}).get(field)
    if not isinstance(spec,list) or not spec:raise ValueError('ComfyUI input schema changed: '+name)
    values=spec[0] if isinstance(spec[0],list) else (spec[1].get('options') if spec[0]=='COMBO' and len(spec)>1 and isinstance(spec[1],dict) else None)
    if not isinstance(values,list) or any(not isinstance(x,str) for x in values):raise ValueError('ComfyUI COMBO options unavailable: '+name)
    return values

def names(shot,padded):
    tag=shot.lower()
    return {'first_frame':f'inputs/{tag}-first-frame-approved.png','clay_f0':f'inputs/{tag}-clay-f0.png',
            'video':f'inputs/{tag}-clay-{padded:03d}f.mp4','prompt':f'inputs/{tag}-prompt.txt'}

def lookup_remote(g,name):
    path=g.COMFY+'/view?'+urlencode({'filename':name,'type':'input'})
    try:
        with g.opener.open(path,timeout=8) as response:
            d=hashlib.sha256();total=0
            for block in iter(lambda:response.read(1024*1024),b''):
                total+=len(block)
                if total>MAX:raise ValueError('ComfyUI upload exceeds its scoped limit')
                d.update(block)
            return d.hexdigest()
    except HTTPError as error:
        if error.code==404:return None
        raise ValueError('Local ComfyUI input lookup failed') from None

def upload(g,path,name,sha,ext):
    existing=lookup_remote(g,name)
    if existing==sha:return False
    if existing is not None:raise ValueError('Hash-addressed ComfyUI input already holds different bytes; no overwrite')
    boundary='nano-'+uuid.uuid4().hex
    data=path.read_bytes()
    if len(data)>MAX or hashlib.sha256(data).hexdigest()!=sha:raise ValueError('Approved local input changed before upload')
    mime='video/mp4' if ext=='mp4' else 'image/png'
    head=f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\ninput\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\nfalse\r\n--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'.encode('ascii')
    req=Request(g.COMFY+'/upload/image',data=head+data+f'\r\n--{boundary}--\r\n'.encode('ascii'),
                headers={'Content-Type':f'multipart/form-data; boundary={boundary}'},method='POST')
    with g.opener.open(req,timeout=20) as r:
        raw=r.read(32769)
        if len(raw)>32768:raise ValueError('ComfyUI upload receipt exceeds bounds')
    receipt=json.loads(raw)
    if receipt.get('name')!=name or receipt.get('subfolder','') or receipt.get('type')!='input' or lookup_remote(g,name)!=sha:
        raise ValueError('Content-addressed local upload could not be verified')
    return True

def inspect(g,settings,doc,shot,read_doc,safe,digest):
    if shot not in SHOTS:raise ValueError('Prepare supports only the still-current R6 010/020 source guides')
    if settings['comfy']!=g.COMFY:raise ValueError('ComfyUI runtime profile differs from the closed adapter')
    task=g.FINAL_TASKS[shot]
    if task.startswith('unconfigured-'):raise ValueError('No machine-local approved H3 task binding')
    if not doc.get('sha256'):raise ValueError('Official storyboard source is unavailable')
    n,padded,seed=g.SLOTS[shot]
    f=next((x for x in doc['shots'] if x['id']==shot),None)
    if not f or f['frames']!=n:raise ValueError('Formal shot count changed')
    base=g.safe_dir(g.TASKROOT/'comfyui'/task,g.TASKROOT/'comfyui')
    files=names(shot,padded)
    required=['work/first-frame-approval.json',*files.values(),'task.json']
    missing=[x for x in required if not (base/x).is_file()]
    info=dict(task=task,shot=shot,source_profile='r6-original',native_frames=n,planned_frames=padded,missing=missing,
              planned_actions=['validate exact approved F0 and guide','reuse or upload exact bytes locally','write receipt and batch if new'],submitted=False,generated=False)
    if missing:return info,None
    approval=read_doc(base/'work/first-frame-approval.json',safe,base)
    shape={'schema':1,'shot':shot,'revision':'R6','verdict':'approved','source':'local-reviewed-first-frame','approved_first_frame':files['first_frame']}
    if any(approval.get(k)!=v for k,v in shape.items()):raise ValueError('Independent exact R6 F0 approval is required')
    task_doc=read_doc(base/'task.json',safe,base)
    if task_doc.get('schema')!=1 or task_doc.get('domain')!='clip':raise ValueError('Require the existing canonical clip task')
    data={k:safe(base/v,base/'inputs',True) for k,v in files.items()}
    if any(q.stat().st_size<1 or q.stat().st_size>MAX for q in data.values()):raise ValueError('Input file size is out of bounds')
    sha={k:digest(path) for k,path in data.items()}
    if approval.get('sha256')!=sha['first_frame'] or approval.get('clay_f0_sha256')!=sha['clay_f0'] or sha['clay_f0']==sha['first_frame']:
        raise ValueError('Approved photo source hash must match exact bytes and differ from gray reference')
    with data['first_frame'].open('rb') as handle:head=handle.read(24)
    if len(head)!=24 or head[:8]!=b'\x89PNG\r\n\x1a\n' or head[12:16]!=b'IHDR' or struct.unpack_from('>II',head,16)!=(608,256):
        raise ValueError('Approved first frame must be a distinct correctly framed 608x256 PNG')
    if data['first_frame'].stat().st_size>PNG_MAX:
        raise ValueError('Approved PNG exceeds the safe parser limit')
    _,width,height=png_bytes(base64.b64encode(data['first_frame'].read_bytes()).decode('ascii'))
    if (width,height)!=(608,256):raise ValueError('Approval PNG did not fully decode to 608x256')

    source=g.BTASK/'output/r6'
    for key,source_file in (('video',f'{shot.lower()}-h3-clay-{padded:03d}f.mp4'),('clay_f0',f'{shot.lower()}-h3-clay-f0.png')):
        if digest(safe(source/source_file,source,True))!=sha[key]:raise ValueError('Approved local guide bytes differ from the canonical R6 package')
    prompt=data['prompt'].read_text(encoding='utf-8-sig').strip()
    if not prompt or len(prompt)>12000:raise ValueError('The scoped prompt is missing or too large')
    workflow=g.local_file(g.GRAPH,g.ROOT/'platform/comfyui/workflows')
    definition=g.local_file(g.DEFINITION,g.ROOT/'platform/comfyui/workflows')
    if digest(workflow)!='fdd832b2899b01eea1a6d143f81e3f113d0c9e7ba6541eef5fe5c5f63946f631' or digest(definition)!='eeccc9aa957793c80a3043080c0155e233dc4c569e20325e0ecb16ec7a29ab39':
        raise ValueError('Checked-in H3 graph and definition checksum changed')
    info.update(approved_first_frame_sha256=sha['first_frame'],guide_sha256=sha['video'],source_sha256=doc['sha256'])
    return info,(base,files,data,sha,prompt,workflow,definition,seed)

def prepare(g,settings,doc,shot,confirmed,read_doc,safe,digest):
    info,x=inspect(g,settings,doc,shot,read_doc,safe,digest)
    return prepare_verified_bundle(g,shot,confirmed,info,x,lambda verify:g.final_frame_record(shot,verify_upload=verify))

def prepare_verified_bundle(g,shot,confirmed,info,x,verify_receipt):
    if x is None:return {**info,'status':'blocked-missing-inputs','uploaded':[],'written':[]}
    base,files,data,sha,prompt,workflow,definition,seed=x[:8]
    extra_identity=x[8] if len(x)>8 else {}
    work=g.safe_dir(base/'work',base); found=work/'input-receipt.json'; batch=work/'batch.json'
    if found.exists() and batch.exists():
        verify_receipt(confirmed)
        return {**info,'status':'already-prepared-verified' if confirmed else 'already-prepared-local','uploaded':[],'written':[]}
    if found.exists() or batch.exists():raise ValueError('Partial preparation already exists: inspect files without overwriting them')
    if not confirmed:return {**info,'status':'ready-for-confirmation','uploaded':[],'written':[]}
    if any((base/y).exists() for y in ('execution.json','submission.json','workflow.json','inputs.json')):
        raise ValueError('An earlier task reservation or submission exists; do not prepare it again')
    lock=work/'.nano-h3-prepare.lock'
    with lock.open('x',encoding='utf8') as f:f.write('Local Nano one-writer; inspect if interrupted\n')
    try:
        remote={'first_frame':f'nano-{shot.lower()}-{sha["first_frame"][:24]}.png','video':f'nano-{shot.lower()}-{sha["video"][:24]}.mp4'}
        wrote=[]
        for k,ext,node,field in [('first_frame','png','LoadImage','image'),('video','mp4','LoadVideo','file')]:
            if upload(g,data[k],remote[k],sha[k],ext):wrote.append(k)
            allowed=combo(g.call(g.COMFY,'/object_info/'+node),node,field)
            if remote[k] not in allowed:raise ValueError('Verified file is not selectable by the installed '+node+' COMBO')
        receipt=dict(schema=1,task=info['task'],shot=shot,revision='R6',mode='production',
            **remote,approved_first_frame_sha256=sha['first_frame'],source_sha256=info['source_sha256'],
            sha256={files[k]:v for k,v in sha.items()})
        receipt.update(extra_identity)
        params=dict(ref_image_size='match',start_frame=0,frame_idx=0,steps=20,width=608,height=256,length=info['planned_frames'],
                    frames=info['planned_frames'],seed=seed,prefix='studio/'+info['task'],prompt=prompt,**remote)
        closed=dict(workflow=os.path.relpath(workflow,work).replace(os.sep,'/'),definition=os.path.relpath(definition,work).replace(os.sep,'/'),
                    jobs=[dict(task=info['task'],parameters=params,requirements='Approved formal local first frame and exact 24fps native guide')])
        g.atomic_exclusive_json(found,receipt)
        g.atomic_exclusive_json(batch,closed)
        verify_receipt(True)
        return {**info,'status':'prepared-verified','uploaded':wrote,'written':['work/input-receipt.json','work/batch.json']}
    finally:
        lock.unlink()
