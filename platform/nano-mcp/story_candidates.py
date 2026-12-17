from runtime_config import pin, executable, RUNTIME
import base64,binascii,hashlib,json,re,struct,uuid,zlib
from pathlib import Path

KINDS={'outline','text_board','board'}
SHOTS=['S01-010','S01-020','S01-030','S01-040']
PNG_MAX=4*1024*1024

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS story_candidate(id TEXT PRIMARY KEY, info TEXT NOT NULL, output TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS story_review_video (review_id TEXT PRIMARY KEY, position TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS story_review(id TEXT PRIMARY KEY, candidate TEXT NOT NULL, sha TEXT NOT NULL, shot TEXT NOT NULL, action TEXT NOT NULL, note TEXT NOT NULL, stamp TEXT NOT NULL);
    """)

def png_bytes(value):
    if not isinstance(value,str) or len(value)>4*((PNG_MAX+2)//3):raise ValueError("PNG must be base64, at most 4 MiB")
    try:b=base64.b64decode(value,validate=True)
    except (ValueError,binascii.Error):raise ValueError("Invalid base64 PNG") from None
    if len(b)>PNG_MAX or b[:8]!=b'\x89PNG\r\n\x1a\n':raise ValueError("Invalid PNG signature/size")
    off=8; dims=None; parts=[]; ended=False
    while off+12<=len(b):
        n,k=struct.unpack_from('>I4s',b,off)
        if off+12+n>len(b):break
        p=b[off+8:off+8+n]
        if zlib.crc32(k+p)!=struct.unpack_from('>I',b,off+8+n)[0]:raise ValueError("PNG checksum invalid")
        if k==b'IHDR' and off==8 and n==13:
            w,h,depth,model,comp,filt,inter=struct.unpack('>IIBBBBB',p)
            if not (1<=w<=4096 and 1<=h<=4096 and w*h<=8_000_000 and depth==8 and model in (2,6) and comp==filt==inter==0):raise ValueError("Use non-interlaced 8-bit RGB/RGBA PNG, max 8M pixels")
            dims=(w,h,3 if model==2 else 4)
        elif k==b'IDAT' and dims:parts.append(p)
        elif k==b'IEND' and n==0 and parts:
            ended=off+12==len(b);break
        elif not (k[0]&32):raise ValueError("Unsupported PNG chunk")
        off+=12+n
    if not ended:raise ValueError("Incomplete PNG")
    w,h,c=dims;stride=1+w*c;z=zlib.decompressobj()
    try:raw=z.decompress(b''.join(parts),stride*h+1)
    except zlib.error:raise ValueError("PNG pixel stream invalid") from None
    if len(raw)!=stride*h or not z.eof or z.unused_data or any(raw[y*stride]>4 for y in range(h)):raise ValueError("PNG pixel stream invalid")
    # Rebuild only required chunks: removes arbitrary metadata without altering pixels.
    def chunk(k,p):return struct.pack('>I',len(p))+k+p+struct.pack('>I',zlib.crc32(k+p))
    clean=b[:8]+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2 if c==3 else 6,0,0,0))+chunk(b'IDAT',b''.join(parts))+chunk(b'IEND',b'')
    return clean,w,h

def lookup(db,key):
    return db.execute("SELECT * FROM story_candidate WHERE id=?",(key,)).fetchone()

def get(db,row,approved,safe,urls,check=True):
    a=json.loads(row['info'])
    if check:
        root=approved(row['output']);p=safe(root/a['relative_path'],root,True)
        if p.stat().st_size!=a['size']:raise ValueError("Candidate size no longer matches its pin")
        raw=p.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=a['sha256']:raise ValueError("Candidate SHA no longer matches its pin")
        if a['mime']=='text/markdown':a.update(markdown=raw.decode('utf8'))
    h=[dict(x) for x in db.execute("SELECT r.id,r.sha,r.shot,r.action,r.note,r.stamp,p.position FROM story_review r LEFT JOIN story_review_video p ON p.review_id=r.id WHERE r.candidate=? ORDER BY r.rowid DESC",(a['id'],))]
    for entry in h:
        pos=entry.pop('position',None)
        if pos:entry.update(json.loads(pos))
    whole=next((x for x in h if not x['shot']),None)
    a.update(history=h,status=whole['action'] if whole else 'pending',url=urls+'/media/'+a['id'] if a['mime'] in ('image/png','video/mp4') else None)
    cap=a.get('captions')
    if cap and check:
        root=approved(row['output'])
        try:
            f=safe(root/cap['relative_path'],root,True)
            if f.stat().st_size>65536 or hashlib.sha256(f.read_bytes()).hexdigest()!=cap['sha256']:raise ValueError('Caption sidecar hash changed')
            cap['url']=urls+'/media/'+cap['id']
        except (OSError,ValueError):
            a['captions']=None
            a['captions_error']='Caption sidecar missing or out of date'
    return a

def candidate(db,settings,out,safe,doc,now,category,workflow,title,source_sha256,shot_ids,markdown,shot_text,png_base64,predecessor_id,predecessor_sha256,upstream_id,upstream_sha256,prompt,urls,purpose):
    if purpose not in ("production","test-only"):raise ValueError("Invalid purpose")
    if category not in KINDS or doc.get('error') or source_sha256!=doc.get('sha256') or shot_ids!=SHOTS:raise ValueError("Pinned Scene 01 v001 source SHA and all four ordered shot IDs required")
    if not title.strip() or len(title)>120 or len(prompt)>6000:raise ValueError("Title max 120; prompt max 6000")
    def pin(key,sha,kind):
        if not key and not sha:return None
        if kind=='text_board' and key==doc['id'] and sha==source_sha256:return {"id":key,"sha256":sha,"category":kind,"revision":0}
        r=lookup(db,key)
        if not r:raise ValueError("Unknown parent/upstream candidate")
        found=get(db,r,out,safe,urls)
        if found['sha256']!=sha or found['category']!=kind or found['source_sha256']!=source_sha256 or found.get('purpose','production')!=purpose:raise ValueError("Parent/upstream scope or SHA mismatch")
        return {k:found[k] for k in ('id','sha256','category','revision')}
    if category=='outline' and (upstream_id or upstream_sha256):raise ValueError("Outline uses official scene source only")
    prior=pin(predecessor_id,predecessor_sha256,category)
    upstream=pin(upstream_id,upstream_sha256,'outline' if category=='text_board' else 'text_board') if category!='outline' else None
    if category=='board' and not upstream:raise ValueError("Board requires a pinned text storyboard upstream")
    shots=[{k:x[k] for k in ('id','in_frame','out_frame_exclusive','frames')} for x in doc['shots']]
    if category=='board':
        if markdown or shot_text or not png_base64:raise ValueError("Supply PNG only for visual board; describe guidance by prompt (optional)")
        raw,w,h=png_bytes(png_base64);name='contact-sheet.png';mime='image/png'
    else:
        if png_base64 or not markdown.strip() or len(markdown.encode('utf8'))>65536 or '\x00' in markdown:raise ValueError("Supply nonempty Markdown, max 64 KiB")
        if category=='text_board':
            if list(shot_text)!=SHOTS:raise ValueError("shot_text must contain each official shot ID in order")
            for key,v in shot_text.items():
                if set(v)!= {'picture','sound','cut'} or any(not x.strip() or len(x)>1600 or '\x00' in x for x in v.values()):raise ValueError("Each shot needs nonempty picture / sound / cut, max 1600 each")
                shots[SHOTS.index(key)].update(v)
            markdown=markdown.rstrip()+'\n\n'+'\n\n'.join('### '+x['id']+'\n\n'+ '\n\n'.join(k+': '+x[k] for k in ('picture','sound','cut')) for x in shots)
        elif shot_text:raise ValueError("Scene outline takes Markdown only")
        raw=markdown.encode('utf8');name='candidate.md';mime='text/markdown'
    root=out(settings['output']);key=uuid.uuid4().hex;rel='nano-story-'+key+'/'+name
    target=safe(root/rel,root if root.is_dir() else root.parent)
    root.mkdir(exist_ok=True);target.parent.mkdir(exist_ok=False)
    sha=hashlib.sha256(raw).hexdigest()
    with target.open('xb') as f:f.write(raw)
    if category=='board':dimensions=[w,h]
    else:dimensions=None
    info=dict(id=key,category=category,title=title.strip(),scene='act01/scene01',purpose=purpose,workflow=workflow,revision=(prior['revision']+1 if prior else 1),official_source=doc['id'],source_sha256=source_sha256,shots=shots,fps=doc['fps'],predecessor=prior,upstream=upstream,prompt=prompt,relative_path=rel,mime=mime,size=len(raw),sha256=sha,dimensions=dimensions,created_at=now(),output_config_revision=settings['revision'],formal_asset_written=False)
    (target.parent/'manifest.json').write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf8')
    db.execute("INSERT INTO story_candidate VALUES (?,?,?)",(key,json.dumps(info,ensure_ascii=False),str(root)))
    if mime=='image/png':
        db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(key,info['title'],category,rel,str(root),sha,len(raw),mime,'Scene 01 boarded candidate; not formally adopted'))
    return get(db,lookup(db,key),out,safe,urls)

def review(db,subject,sha,shot,action,note,now,position=None):
    if sha!=subject['sha256'] or (shot and shot not in {entry['id'] for entry in subject['shots']}):raise ValueError("Review SHA or shot scope mismatch")
    if len(note)>2000 or not note.strip():raise ValueError("Review note required (max 2000)")
    key=uuid.uuid4().hex
    db.execute("INSERT INTO story_review VALUES (?,?,?,?,?,?,?)",(key,subject['id'],sha,shot,action,note.strip(),now()))
    if position is not None:db.execute("INSERT INTO story_review_video VALUES (?,?)",(key,json.dumps(position)))
