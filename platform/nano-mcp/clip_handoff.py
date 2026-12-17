"""Private editable revisions, clip handoff exports and append-only distribution records."""
import base64,hashlib,json,re,shutil,subprocess,uuid
from pathlib import Path
from runtime_config import RUNTIME,binding,file_json,relative,pin
from story_candidates import png_bytes

ROLE={'white_model_video':('video/mp4','.mp4'),'rendered_first_frame':('image/png','.png')}
ORIGINS={'source-rendered','independently-generated-from-same-camera'}
NATIVE={'.blend','.psd','.kra','.xcf','.clip','.aep','.prproj','.drp','.fcpxml'}
SHA=re.compile('[0-9a-f]{64}')
SHOT=re.compile('S[0-9]{2}-[0-9]{2,3}')
CHECKS={'camera','hands','prop_contact'}
LIMIT=384*1024**2

def init(db):
    for schema in (
        'CREATE TABLE IF NOT EXISTS production_work_revision (id TEXT PRIMARY KEY, info TEXT NOT NULL, output TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS clip_handoff_export (id TEXT PRIMARY KEY, info TEXT NOT NULL, output TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS clip_handoff_review (id TEXT PRIMARY KEY, export_id TEXT NOT NULL, info TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS deliverable_release_event (id TEXT PRIMARY KEY, export_id TEXT NOT NULL, info TEXT NOT NULL, output TEXT NOT NULL)',
    ):db.execute(schema)

def stable(tag,value):
    canonical=json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
    sha=hashlib.sha256(canonical).hexdigest()
    return uuid.uuid5(uuid.NAMESPACE_URL,tag+':'+sha).hex,sha

def load(db,table,key):
    # table always comes from one of the module's fixed internal literals.
    z=db.execute(f'SELECT * FROM {table} WHERE id=?',(key,)).fetchone()
    if z is None:raise ValueError('Unknown exact work, export or release identifier')
    return json.loads(z['info']),Path(z['output']) if 'output' in z.keys() else None

def deployment_manifest(root,safe,digest):
    from pathlib import PurePosixPath
    expect=file_json(RUNTIME/'production-pins.json').get('clip_handoff.manifest')
    if not expect:return None,None,None
    if not isinstance(expect,str) or not SHA.fullmatch(expect):raise ValueError('Invalid manifest SHA')
    rules=file_json(RUNTIME/'production-bindings.json')
    location=rules.get('clip_handoff_location') or 'runtime'
    if location not in ('runtime','project'):raise ValueError('Project handoff input must be local and approved')
    val=rules.get('clip_handoff_manifest') or 'handoff/manifest.json'
    if not isinstance(val,str) or '\\' in val or ':' in val:raise ValueError('Invalid handoff manifest locator')
    rel=PurePosixPath(val)
    if rel.is_absolute() or '..' in rel.parts or not rel.parts:raise ValueError('Unscoped handoff manifest locator')
    anchor=RUNTIME if location=='runtime' else root
    manifest=safe(anchor/Path(*rel.parts),anchor,True)
    if not 1<=manifest.stat().st_size<=128000:raise ValueError('Handoff manifest exceeds size cap')
    raw=manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expect:raise ValueError('Handoff manifest does not match machine seal')
    d=json.loads(raw.decode('utf-8-sig'))
    if not isinstance(d,dict) or d.get('schema')!=1 or not isinstance(d.get('shots'),dict):
        raise ValueError('Invalid private handoff source manifest')
    return manifest.parent,d['shots'],expect

def local(base,row,safe,digest,ext):
    from pathlib import PurePosixPath
    if not isinstance(row,dict) or not isinstance(row.get('path'),str) or not SHA.fullmatch(str(row.get('sha256'))):
        raise ValueError('Missing sealed file locator or hash')
    val=row['path'];p=PurePosixPath(val)
    if not p.parts or p.is_absolute() or '..' in p.parts or ':' in val or '\\' in val:raise ValueError('Private file locator must be relative')
    q=safe(base/Path(*p.parts),base,True)
    if q.suffix.lower() not in ext or not 1<=q.stat().st_size<=LIMIT or digest(q)!=row['sha256']:
        raise ValueError('Private file shape or immutable bytes mismatch')
    return q

def inspection(root,safe,digest,shot,origin):
    if not SHOT.fullmatch(shot):raise ValueError('Select the exact shot ID')
    base,scope,seal=deployment_manifest(root,safe,digest)
    result=dict(shot_id=shot,manifest_seal_sha256=seal,ready=False,blockers=[],files={},source_work=None)
    row=(scope or {}).get(shot)
    if not row:
        result['blockers']=['No sealed current editable revision for this shot','Missing white model video','Missing rendered first frame']
        return result,{},None
    if not isinstance(row,dict) or row.get('shot_id')!=shot or not isinstance(row.get('revision'),str) or not 1<=len(row['revision'])<=80:
        raise ValueError('Wrong handoff shot or editable revision')
    camera=row.get('camera'); frames=row.get('frames'); fps=row.get('fps')
    if not isinstance(camera,str) or not 1<=len(camera)<=100 or fps!=24 or type(frames) is not int or not 1<=frames<=432:
        raise ValueError('Camera and exact 24fps range must be sealed')
    raw={}
    try:
        src=row['source']
        raw['source']=local(base,src,safe,digest,NATIVE)
        source_id,_=stable('nano-editable-work',{k:v for k,v in dict(shot=shot,revision=row['revision'],sha256=src['sha256']).items()})
        result['source_work']={'id':source_id,'sha256':src['sha256'],'revision':row['revision'],'format':raw['source'].suffix.lower(),'kind':'editable-production-work'}
    except (KeyError,ValueError,OSError):result['blockers'].append('Missing or altered editable source')
    result.update(camera=camera,frames=frames,fps=24)
    expected_scope=(shot,row.get('source',{}).get('sha256'),row['revision'],camera,24,frames)
    def scope(f):
        return (f.get('shot_id'),f.get('source_sha256'),f.get('source_revision'),f.get('camera'),f.get('fps'),f.get('frames'))
    exports=row.get('exports',{})
    if not isinstance(exports,dict):raise ValueError('Invalid handoff export declaration')
    if 'appearance_first_frame' in exports and 'rendered_first_frame' in exports:
        raise ValueError('Choose one primary first-frame role, not two aliases')
    for role,(mime,ext) in ROLE.items():
        try:
            actual='appearance_first_frame' if role=='rendered_first_frame' and 'appearance_first_frame' in exports else role
            f=exports[actual]
            if scope(f)!=expected_scope:
                raise ValueError('Export belongs to another shot/camera/editable revision')
            if role=='rendered_first_frame' and f.get('render_frame')!=0:raise ValueError('Primary appearance frame must be frame zero')
            raw[role]=local(base,f,safe,digest,{ext})
            result['files'][role]={'mime':mime,'sha256':f['sha256'],'kind':role,
                                  'url':f'{origin}/handoff-source/{shot}/{role}/{f["sha256"]}'}
            if actual=='appearance_first_frame':
                kind=f.get('provenance_kind'); reason=f.get('provenance_note')
                if kind not in ORIGINS or not isinstance(reason,str) or not 12<=len(reason.strip())<=1000:
                    raise ValueError('Explicit primary first-frame provenance is required')
                prov={'kind':kind,'note':reason.strip()}
                if kind=='independently-generated-from-same-camera' or f.get('source_receipt_path') or f.get('source_receipt_sha256'):
                    receipt=local(base,{'path':f.get('source_receipt_path'),'sha256':f.get('source_receipt_sha256')},safe,digest,{'.json'})
                    if receipt.stat().st_size>128000:raise ValueError('Appearance provenance receipt exceeds the permitted size')
                    parsed=json.loads(receipt.read_text(encoding='utf-8-sig'))
                    if not isinstance(parsed,dict):raise ValueError('Appearance source requires a technical receipt object')
                    if kind=='independently-generated-from-same-camera':
                        b=parsed.get('editable_blend',{}); v=parsed.get('white_model_video',{}); picture=parsed.get('aligned_first_frame',{})
                        if not all(isinstance(part,dict) for part in (b,v,picture)):raise ValueError('Malformed technical receipt roles')
                        timing=v.get('export',{})
                        if not isinstance(timing,dict) or (
                          parsed.get('schema'),parsed.get('kind'),parsed.get('shot'),parsed.get('revision'),parsed.get('camera'),
                          parsed.get('no_review_or_publish'),b.get('sha256'),v.get('sha256'),picture.get('sha256'),
                          timing.get('frames'),timing.get('fps'))!=(
                            1,'production-input-provenance-not-an-approval',shot,row['revision'],camera,True,
                            row['source']['sha256'],exports['white_model_video']['sha256'],f['sha256'],frames,24):
                            raise ValueError('Source receipt does not bind this exact workpiece, camera, video, or appearance frame')
                        dims=timing.get('dimensions')
                        if (not isinstance(dims,list) or len(dims)!=2 or any(type(v) is not int or v<=0 for v in dims)
                            or picture.get('dimensions')!=dims):
                            raise ValueError('Technical appearance and video raster claims differ')
                        prov['declared_raster'] = dims
                    raw['appearance_receipt']=receipt
                    prov['receipt_sha256']=f['source_receipt_sha256']
                result['first_frame_provenance']=prov
        except (KeyError,ValueError,OSError,AttributeError,TypeError):
            result['files'].pop(role,None)
            raw.pop(role,None)
            label='appearance_first_frame' if role=='rendered_first_frame' else role
            result['blockers'].append(f'Missing, wrong revision or altered: {label}')
    if row.get('evidence'):
        try:
            gray=row['evidence']['gray_first_frame']
            if scope(gray)!=expected_scope or gray.get('render_frame')!=0 or gray['sha256']==result['files'].get('rendered_first_frame',{}).get('sha256'):
                raise ValueError('Gray first-frame evidence must be distinct and share the exact camera and edit revision')
            raw['gray_first_frame']=local(base,gray,safe,digest,{'.png'})
            result['gray_reference']={'kind':'gray-alignment-only','mime':'image/png','sha256':gray['sha256'],
                                      'url':f'{origin}/handoff-source/{shot}/gray_first_frame/{gray["sha256"]}'}
        except (KeyError,ValueError,OSError,AttributeError,TypeError):
            result['blockers'].append('Declared optional gray alignment evidence is altered or does not match the same scope')
    result['ready']=not result['blockers']
    return result,raw,row

def identity(art):
    proof={k:art[k] for k in ('shot_id','camera','fps','frames','source_work')}
    proof['content']={k:v['sha256'] for k,v in art['files'].items()}
    if art.get('first_frame_provenance'):proof['appearance_origin']=art['first_frame_provenance']
    if art.get('gray_reference'):proof['gray_evidence_sha256']=art['gray_reference']['sha256']
    return stable('nano-clip-handoff-v1',proof)

def challenge(root,safe,digest,shot,origin,config):
    art,raw,row=inspection(root,safe,digest,shot,origin)
    source=art.get('source_work') or {}
    output_id,output_sha=identity(art) if art['ready'] else ('','')
    _,token=stable('nano-handoff-confirmation-v1',dict(
        manifest=art['manifest_seal_sha256'],shot=shot,revision=source.get('revision'),source_id=source.get('id'),
        source_sha256=source.get('sha256'),content={k:v['sha256'] for k,v in art['files'].items()},
        expected_export_sha=output_sha,output_config_revision=config['revision']))
    art.update(confirmation_token=token,expected_handoff_id=output_id,expected_handoff_sha256=output_sha,
               output_config_revision=config['revision'])
    return art,raw,row

def assert_current(art,token,source_id,source_sha,export_sha):
    src=art.get('source_work') or {}
    if not token or not src or (token,source_id,source_sha,export_sha)!=(
            art.get('confirmation_token'),src.get('id'),src.get('sha256'),art.get('expected_handoff_sha256')):
        raise ValueError('Confirmed workpiece or attachment version is stale; inspect the same shot again')

def native_info(db,key,root,out,safe,digest):
    a,path=load(db,'production_work_revision',key)
    f=safe(out(path)/a['relative_path'],out(path),True)
    if digest(f)!=a['sha256']:raise ValueError('Editable work snapshot no longer matches its pin')
    return a,f

def verify_parts(part,path,out,safe,digest):
    root=out(path)
    for r in part['files'].values():
        if digest(safe(root/r['relative_path'],root,True))!=r['sha256']:raise ValueError('Independent deliverable file changed')
    return root

def detail(db,key,out,safe,digest,origin):
    a,path=load(db,'clip_handoff_export',key)
    verify_parts(a,path,out,safe,digest)
    history=[json.loads(r['info']) for r in db.execute('SELECT info FROM clip_handoff_review WHERE export_id=? ORDER BY rowid DESC',(key,))]
    proof=a.get('first_frame_provenance') or {}
    if proof.get('receipt_sha256'):
        anchor=out(path)
        target=anchor/next(iter(a['files'].values()))['relative_path']
        if digest(safe(target.parent/'appearance-provenance.json',anchor,True))!=proof['receipt_sha256']:
            raise ValueError('Appearance provenance receipt changed after export')
    if a.get('gray_reference'):
        gray=a['gray_reference'];go=out(path)
        if digest(safe(go/gray['relative_path'],go,True))!=gray['sha256']:raise ValueError('Gray alignment evidence changed')
        gray['url']=f'{origin}/handoff-export/{key}/gray_first_frame/{gray["sha256"]}'
    for role,item in a['files'].items():item['url']=f'{origin}/handoff-export/{key}/{role}/{item["sha256"]}'
    active=[json.loads(r['info']) for r in db.execute('SELECT info FROM deliverable_release_event WHERE export_id=? ORDER BY rowid DESC',(key,))]
    return dict(a,review_history=history,releases=active,source_work=native_info(db,a['source_id'],path,out,safe,digest)[0],
                can_publish=bool(history and history[0]['verdict']=='approve'))

def copy_exact(source,target,sha,digest):
    with source.open('rb') as f,target.open('xb') as w:shutil.copyfileobj(f,w)
    if digest(target)!=sha:raise ValueError('File changed during snapshot/export; not registered')

def discard(created,safe,root):
    for d,files in reversed(created):
        try:
            if safe(d,root).resolve()!=d:continue
            for f in files:
                if f.is_file() and not f.is_symlink() and safe(f,root,True)==f:f.unlink()
            d.rmdir()
        except (OSError,ValueError):pass

def immutable_package(dest,foldername,files,metadata,manifest_name,safe,digest,created):
    """Stage owned files under one sibling; atomically rename only verified data.
    Recover a filesystem-first crash by checking every sealed byte and stable record.
    Temporary dirs are never indexed or served.
    """
    final=safe(dest/foldername,dest)
    def record_and_verify():
        mf=safe(final/manifest_name,dest,True)
        if mf.stat().st_size>262144:raise ValueError('Invalid recovery manifest')
        old=json.loads(mf.read_text(encoding='utf8'))
        if not isinstance(old,dict) or any(old.get(k)!=v for k,v in metadata.items() if k!='created_at'):
            raise ValueError('Existing filesystem release has a conflicting immutable manifest; no overwrite')
        for name,source,sha in files:
            if digest(safe(final/name,dest,True))!=sha:raise ValueError('Existing filesystem release has conflicting bytes; no overwrite')
        return old
    if final.exists():return record_and_verify()
    stage=safe(dest/(foldername+'.pending-'+uuid.uuid4().hex),dest)
    stage.mkdir(exist_ok=False)
    temp_files=[stage/name for name,_,_ in files]+[stage/manifest_name]
    created.append((stage,temp_files))
    for (name,source,sha),target in zip(files,temp_files):copy_exact(source,target,sha,digest)
    with temp_files[-1].open('x',encoding='utf8') as f:json.dump(metadata,f,ensure_ascii=False,indent=2)
    # On Windows a present destination is not silently replaced by rename.
    if final.exists():raise ValueError('Output already exists; retry for verified recovery')
    stage.rename(final)
    created[-1]=(final,[final/name for name,_,_ in files]+[final/manifest_name])
    return record_and_verify()

def snapshot_work(db,art,raw,out,safe,digest,shot,settings,now,guard=lambda:None):
    if not art.get('source_work') or not raw.get('source'):
        raise ValueError('No sealed editable production workpiece for this shot')
    work=art['source_work']; wid=work['id']
    if db.execute('SELECT 1 FROM production_work_revision WHERE id=?',(wid,)).fetchone():
        return {**native_info(db,wid,None,out,safe,digest)[0],'reused':True}
    dest=out(settings['output']);dest.mkdir(exist_ok=True)
    created=[]
    try:
        with db:
            name='editable-source'+work['format'];folder=f'nano-editable-{wid}'
            work.update(relative_path=folder+'/'+name,shot_id=shot,created_at=now())
            item=immutable_package(dest,folder,[(name,raw['source'],work['sha256'])],work,'work.json',safe,digest,created)
            guard()
            db.execute('INSERT INTO production_work_revision VALUES (?,?,?)',(wid,json.dumps(item,ensure_ascii=False),str(dest)))
            return item
    except BaseException:
        discard(created,safe,dest);raise

def export(db,root,out,safe,digest,shot,origin,settings,now,decode,plan=None,guard=lambda:None):
    key,art,raw,source_row=plan or export_plan(root,safe,digest,shot,origin)
    if db.execute('SELECT 1 FROM clip_handoff_export WHERE id=?',(key,)).fetchone():
        return {**detail(db,key,out,safe,digest,origin),'reused':True}
    frame=raw['rendered_first_frame']; png=frame.read_bytes()
    if hashlib.sha256(png).hexdigest()!=art['files']['rendered_first_frame']['sha256']:raise ValueError('Render changed before export')
    _,w,h=png_bytes(base64.b64encode(png).decode('ascii'))
    v=decode(raw['white_model_video'],art['frames'],safe,digest)
    if (w,h)!=(v['width'],v['height']) or (v['frames'],v['fps'])!=(art['frames'],24):
        raise ValueError('White model and rendered first frame do not share exact raster and timeline')
    provenance=art.get('first_frame_provenance') or {}
    if provenance.get('kind')=='independently-generated-from-same-camera' and (provenance.get('declared_raster')!=[w,h] or v.get('square_pixels') is not True):
        raise ValueError('Appearance receipt raster disagrees with both decoded media')
    dest=out(settings['output']); dest.mkdir(exist_ok=True)
    created=[]
    try:
        with db:
            work=art['source_work']; wid=work['id']
            if not db.execute('SELECT 1 FROM production_work_revision WHERE id=?',(wid,)).fetchone():
                name='editable-source'+work['format']
                folder=f'nano-editable-{wid}'
                work.update(relative_path=folder+'/'+name,shot_id=shot,created_at=now())
                work=immutable_package(dest,folder,[(name,raw['source'],work['sha256'])],work,'work.json',safe,digest,created)
                art['source_work']=work
                db.execute('INSERT INTO production_work_revision VALUES (?,?,?)',(wid,json.dumps(work,ensure_ascii=False),str(dest)))
            else:art['source_work']=native_info(db,wid,root,out,safe,digest)[0]
            folder=f'nano-handoff-{key}'
            files=[]
            for role,name in zip(ROLE,('white-model-video.mp4','rendered-first-frame.png')):
                item=art['files'][role]
                item.update(relative_path=folder+'/'+name)
                files.append((name,raw[role],item['sha256']))
                item.pop('url',None)
            if art.get('gray_reference'):
                gray=art['gray_reference']
                b=raw['gray_first_frame'].read_bytes()
                _,gw,gh=png_bytes(base64.b64encode(b).decode('ascii'))
                if (gw,gh)!=(w,h):raise ValueError('Gray alignment reference has a different raster')
                gray.update(relative_path=folder+'/gray-alignment-evidence.png')
                gray.pop('url',None);files.append(('gray-alignment-evidence.png',raw['gray_first_frame'],gray['sha256']))
            if raw.get('appearance_receipt'):
                q=art['first_frame_provenance']
                files.append(('appearance-provenance.json',raw['appearance_receipt'],q['receipt_sha256']))
            art.update(created_at=now(),output_config_revision=settings['revision'],source_id=wid,
                export_preset='same-camera-blender-handoff-v1',tool_receipt={'kind':'operator-sealed prerender import','decoded':v,'dimensions':[w,h]})
            art=immutable_package(dest,folder,files,art,'manifest.json',safe,digest,created)
            guard()
            db.execute('INSERT INTO clip_handoff_export VALUES (?,?,?)',(key,json.dumps(art,ensure_ascii=False),str(dest)))
            return detail(db,key,out,safe,digest,origin)
    except BaseException:
        discard(created,safe,dest);raise

def decode_video(path,expected,safe,digest):
    from motion_candidates import FFMPEG,FFMPEG_SHA
    ff=safe(FFMPEG,FFMPEG.parent,True)
    if digest(ff)!=FFMPEG_SHA:raise ValueError('Trusted FFmpeg changed')
    x=subprocess.run([str(ff),'-hide_banner','-nostdin','-xerror','-protocol_whitelist','file','-threads','1','-copyts',
        '-i',str(path),'-map','0:v:0','-vf','showinfo','-fps_mode','passthrough','-f','null','-'],
        capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    marks=re.findall(r'n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-\d.]+)\s+.*?\bs:\s*(\d+)x(\d+)',x.stderr)
    if x.returncode or 'Video: h264' not in x.stderr or len(marks)!=expected:
        raise ValueError('White model video is not a complete decodable H264 clip')
    wh={(int(w),int(h)) for i,t,w,h in marks}
    if len(wh)!=1 or any(int(i)!=n or abs(float(t)-n/24)>.00015 for n,(i,t,_,_) in enumerate(marks)):
        raise ValueError('White model video does not preserve exact zero-based 24fps timing')
    w,h=wh.pop()
    if w*h>8388608:raise ValueError('White model preview resolution exceeds the approved cap')
    sample_aspects=re.findall(r'\bsar:\s*(\d+)/(\d+)',x.stderr)
    square_pixels=(len(sample_aspects)==expected and all(int(an)==int(ad) and int(an)>0 for an,ad in sample_aspects))
    return dict(frames=expected,fps=24,width=w,height=h,square_pixels=square_pixels)

def export_plan(root,safe,digest,shot,origin,inspection_result=None):
    art,raw,row=inspection_result or inspection(root,safe,digest,shot,origin)
    if not art['ready']:raise ValueError('; '.join(art['blockers']))
    key,sha=identity(art)
    art={k:v for k,v in art.items() if k not in ('confirmation_token','expected_handoff_id','expected_handoff_sha256','output_config_revision')}
    art.update(id=key,sha256=sha,kind='clip-handoff-deliverable',published=False)
    return key,art,raw,row

def review(db,key,sha,video_sha,f0_sha,verdict,note,frame,check,full,out,safe,digest,origin,now):
    a=detail(db,key,out,safe,digest,origin)
    if (a['sha256'],a['files']['white_model_video']['sha256'],a['files']['rendered_first_frame']['sha256'])!=(sha,video_sha,f0_sha):
        raise ValueError('Approval must bind current deliverable and both exact file hashes')
    if verdict not in ('approve','return') or type(frame) is not int or not 0<=frame<a['frames'] or not note.strip() or len(note)>2000:
        raise ValueError('Select actual review frame and a reason')
    if not isinstance(check,dict) or set(check)!=CHECKS or any(type(x) is not bool for x in check.values()):
        raise ValueError('Review must separately mark camera, hands and prop contact')
    if verdict=='approve' and (not full or not all(check.values())):raise ValueError('Approval requires a whole cut, camera, hands and prop-contact checks')
    id=uuid.uuid4().hex
    item=dict(id=id,kind='handoff-review',verdict=verdict,sha256=sha,source_id=a['source_id'],shot_id=a['shot_id'],
              source_sha256=a['source_work']['sha256'],camera=a['camera'],fps=a['fps'],frames=a['frames'],white_model_video_sha256=video_sha,rendered_first_frame_sha256=f0_sha,
              frame=frame,clip_seconds=frame/24,checks=check,reviewed_full_clip=full,note=note.strip(),created_at=now())
    db.execute('INSERT INTO clip_handoff_review VALUES (?,?,?)',(id,key,json.dumps(item,ensure_ascii=False)))
    return detail(db,key,out,safe,digest,origin)

def publish(db,key,sha,review_id,out,safe,digest,origin,now,settings,guard=lambda:None):
    a=detail(db,key,out,safe,digest,origin)
    if a['sha256']!=sha or not a['can_publish'] or a['review_history'][0]['id']!=review_id:
        raise ValueError('Only exact independently approved same-version deliverables can be published')
    id,_=stable('nano-release-v1',dict(export_id=key,sha256=sha,approval_id=review_id,destination='local-nano-library'))
    if any(e['kind']=='withdrawn' and e['release_id']==id for e in a['releases']):
        raise ValueError('This release was withdrawn; review again before any new release')
    prior=next((e for e in a['releases'] if e['id']==id),None)
    if prior:
        _,where=load(db,'deliverable_release_event',id)
        verify_parts(prior,where,out,safe,digest)
        return {**prior,'reused':True}
    _,where=load(db,'clip_handoff_export',key)
    dest=out(settings['output']);dest.mkdir(exist_ok=True)
    folder=f'nano-release-{id}'
    created=[]
    try:
        with db:
            rows={};files=[]
            for role,name in zip(ROLE,('white-model-video.mp4','rendered-first-frame.png')):
                src=a['files'][role]
                files.append((name,safe(out(where)/src['relative_path'],out(where),True),src['sha256']))
                rows[role]=dict(sha256=src['sha256'],mime=src['mime'],relative_path=folder+'/'+name)
            release=dict(id=id,kind='published',export_id=key,source_id=a['source_id'],sha256=sha,approval_id=review_id,
                         shot_id=a['shot_id'],destination='local-nano-library',files=rows,created_at=now())
            if a.get('first_frame_provenance'):release['first_frame_provenance']=a['first_frame_provenance']
            release=immutable_package(dest,folder,files,release,'release.json',safe,digest,created)
            guard()
            db.execute('INSERT INTO deliverable_release_event VALUES (?,?,?,?)',(id,key,json.dumps(release,ensure_ascii=False),str(dest)))
            return release
    except BaseException:
        discard(created,safe,dest);raise


def withdraw(db,id,note,now):
    r,path=load(db,'deliverable_release_event',id)
    if r['kind']!='published' or not note.strip() or len(note)>2000:raise ValueError('Select an exact publication and reason to withdraw')
    x,_=stable('nano-release-withdraw-v1',id)
    prior=db.execute('SELECT info FROM deliverable_release_event WHERE id=?',(x,)).fetchone()
    if prior:return {**json.loads(prior['info']),'reused':True}
    event=dict(id=x,kind='withdrawn',release_id=id,export_id=r['export_id'],note=note.strip(),created_at=now())
    db.execute('INSERT INTO deliverable_release_event VALUES (?,?,?,?)',(x,r['export_id'],json.dumps(event,ensure_ascii=False),str(path)))
    return event

def listing(db):
    work=[json.loads(i['info']) for i in db.execute('SELECT info FROM production_work_revision ORDER BY rowid DESC LIMIT 100')]
    items=[json.loads(i['info']) for i in db.execute('SELECT info FROM clip_handoff_export ORDER BY rowid DESC LIMIT 100')]
    events=[json.loads(i['info']) for i in db.execute('SELECT info FROM deliverable_release_event ORDER BY rowid DESC')]
    gone={x['release_id'] for x in events if x['kind']=='withdrawn'}
    # Do not expose a filesystem path, only provenance and case-sensitive relative output filenames.
    return dict(production_work=work,deliverables=items,published=[x for x in events if x['kind']=='published' and x['id'] not in gone],
                publication_history=events[:100])

def queue(db,root,safe,digest,origin):
    frozen=listing(db)
    shots=['S01-010','S01-020','S01-030','S01-040','S02-03']
    try:
        _,scope,_=deployment_manifest(root,safe,digest)
        shots=list(dict.fromkeys(shots+[x for x in (scope or {}) if SHOT.fullmatch(x)]))[:32]
    except (ValueError,OSError):pass
    out=[]
    for shot in shots:
        try:a,_,_=inspection(root,safe,digest,shot,origin)
        except (OSError,ValueError) as exc:
            a={'ready':False,'blockers':['当前封签或来源未通过校验；打开镜头复核'],'source_work':None}
        active_id=identity(a)[0] if a['ready'] else None
        editions=[]
        for candidate in (d for d in frozen['deliverables'] if d['shot_id']==shot):
            key=candidate['id']
            latest=db.execute('SELECT info FROM clip_handoff_review WHERE export_id=? ORDER BY rowid DESC LIMIT 1',(key,)).fetchone()
            review=json.loads(latest['info']) if latest else None
            events=[x for x in frozen['publication_history'] if x['export_id']==key]
            status=('published' if any(x['export_id']==key for x in frozen['published']) else
                    'withdrawn' if events and events[0]['kind']=='withdrawn' else
                    'returned' if review and review['verdict']=='return' else
                    'reviewed' if review else 'pending')
            editions.append(dict(id=key,sha256=candidate['sha256'],revision=candidate['source_work']['revision'],status=status,
                                 current=key==active_id,note=review['note'] if review and review['verdict']=='return' else None))
        out.append(dict(shot_id=shot,status=('missing' if not a['ready'] else 'prepared' if not any(x['id']==active_id for x in editions)
                        else next(x['status'] for x in editions if x['id']==active_id)),
                        revision=(a['source_work'] or {}).get('revision'),blockers=a['blockers'],versions=editions))
    return out
