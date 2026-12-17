"""Register a private, existing listening draft without re-encoding production media."""
import array, hashlib, io, json, re, subprocess, uuid, wave
from pathlib import Path
from runtime_config import RUNTIME,binding,relative,pin
import reel_candidates as reel

PROFILE='local-reel-audition'
STATUS='temporary-audio-audition-unreviewed'
FILES={'video':'preview.mp4','wav':'mix.wav','srt':'cue.srt','receipt':'receipt.json'}
LIMIT={'video':128*1024*1024,'wav':8*1024*1024,'srt':4096,'receipt':20000}

def details(db,story,refs,formal,out,safe,digest,origin,root,artifact_id,media_sha,cue):
    old=story.lookup(db,artifact_id)
    if not old:raise ValueError('Exact picture-only reel required')
    parent=story.get(db,old,out,safe,origin)
    if (parent.get('category'),parent.get('purpose'),parent.get('dialogue_status'),parent.get('sha256'),parent.get('frame_count'))!=(
         'edit','production','dialogue-unverified-cut',media_sha,reel.TOTAL) or parent.get('audition'):
        raise ValueError('Audition source must be exact existing 22-second picture cut')
    if (parent.get('dimensions'),parent.get('duration'),parent.get('fps'),parent.get('scene'))!=([608,256],22,{'numerator':24,'denominator':1},'act01/reel01'):
        raise ValueError('Audition parent must be exact 608x256, 22 seconds at 24 fps')
    intent=parent.get('delivery_intent','review-draft')
    if intent not in ('review-draft','film-picture-review'):
        raise ValueError('Audition requires a recognized existing picture-cut intent')
    if intent=='film-picture-review':
        directory=out(old['output'])
        source=safe(directory/parent['relative_path'],directory,True)
        manifest=safe(source.parent/'manifest.json',directory,True)
        if not 0<manifest.stat().st_size<=256*1024:
            raise ValueError('Invalid original picture-cut manifest')
        archive=json.loads(manifest.read_text(encoding='utf-8-sig'))
        marker=str(archive.get('reel_recipe_sha256',''))
        if (not re.fullmatch('[0-9a-f]{64}',marker) or
            uuid.uuid5(uuid.NAMESPACE_URL,'nano-reel:'+marker).hex!=artifact_id or
            any(archive.get(k)!=parent.get(k) for k in
                ('id','sha256','reel_recipe_sha256','delivery_intent','shots','source_sha256','frame_count',
                 'dimensions','duration','fps','scene','relative_path'))):
            raise ValueError('Audition requires the original immutable film-picture reel manifest')
    p,_,_=reel.plan(db,story,refs,formal,out,safe,origin,'dialogue-unverified-cut',None,
                    project_root=root,delivery_intent=intent)
    if not p['can_render']:raise ValueError('; '.join(p['blockers']))
    if intent=='film-picture-review':
        locks=lambda items:[(x.get('motion_review_id'),x.get('film_art_review_id'),x.get('film_reference_sha256')) for x in items]
        if locks(parent['shots'])!=locks(p['shots']):
            raise ValueError('Film picture approvals have changed since this exact reel was encoded')
    slots=lambda xs:[(x['id'],x['candidate_id'],x['sha256'],x['clip_in_frame'],x['clip_out_frame_exclusive']) for x in xs]
    if slots(parent['shots'])!=slots(p['shots']):raise ValueError('Audition does not preserve the exact five original shot candidates')
    if (not isinstance(cue,dict) or set(cue)!= {'start_frame','end_frame','text'} or
        any(type(cue[x]) is not int for x in ('start_frame','end_frame')) or not isinstance(cue['text'],str) or
        not 432<=cue['start_frame']<cue['end_frame']<=528 or not (formal.get('cockpit_dialogue') or '').strip() or
        cue['text'].strip()!=(formal.get('cockpit_dialogue') or '').strip()):
        raise ValueError('Audition caption must bind exact formal line and cockpit frame interval')
    location=binding('reel_audition_location','runtime')
    if location not in ('runtime','project'):raise ValueError('Invalid audition root')
    anchor=RUNTIME if location=='runtime' else root
    base=safe(anchor/relative('reel_audition_root','audition'),anchor)
    seals={k:pin('reel_audition.'+k) for k in FILES}
    if not all(seals.values()):raise ValueError('Audition file and technical receipt seals are missing')
    paths={k:safe(base/relative('reel_audition_'+k,n),base,True) for k,n in FILES.items()}
    if any(not 0<path.stat().st_size<=LIMIT[k] or digest(path)!=seals[k] for k,path in paths.items()):
        raise ValueError('Audition local source missing, oversized or failed SHA verification')
    r=json.loads(paths['receipt'].read_text(encoding='utf-8-sig'))
    expected=dict(schema=1,status=STATUS,source_id=artifact_id,source_sha256=media_sha,formal_source_sha256=formal['sha256'],
                  reel_shots=refs,caption_cue=cue,video_sha256=seals['video'],wav_sha256=seals['wav'],srt_sha256=seals['srt'])
    if not isinstance(r,dict) or any(r.get(k)!=v for k,v in expected.items()) or any(k in r for k in ('verdict','approved','approval_id')):
        raise ValueError('Audition technical receipt mismatches the source or claims an approval')
    srt=paths['srt'].read_bytes()
    def mark(frame):
        ms=round(frame*1000/24); m,ms=divmod(ms,60000);sec,ms=divmod(ms,1000)
        return f'00:{m:02d}:{sec:02d},{ms:03d}'
    want=f"1\n{mark(cue['start_frame'])} --> {mark(cue['end_frame'])}\n{cue['text'].strip()}\n"
    actual_lines=srt.decode('utf-8-sig').strip().splitlines()
    wanted=want.strip().splitlines()
    if actual_lines[:2]!=wanted[:2] or ''.join(x.strip() for x in actual_lines[2:])!=wanted[2] or '' in actual_lines[2:]:
        raise ValueError('SRT bytes do not match exact audition cue')
    wav=paths['wav'].read_bytes()
    if hashlib.sha256(wav).hexdigest()!=seals['wav'] or hashlib.sha256(srt).hexdigest()!=seals['srt']:
        raise ValueError('Audition local input changed during inspection')
    try:
        with wave.open(io.BytesIO(wav),'rb') as f:
            if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getnframes(),f.getcomptype())!=(2,2,48000,reel.MIX_SAMPLES,'NONE'):
                raise ValueError('Invalid audition WAV shape')
            pcm=f.readframes(reel.MIX_SAMPLES)
            if len(pcm)!=reel.MIX_SAMPLES*4 or not any(pcm):raise ValueError('Audition WAV is truncated or silent')
    except (EOFError,wave.Error) as exc:raise ValueError('Unreadable audition WAV') from exc
    p.update(audition=dict(profile=PROFILE,preview_only=True,sha256=seals['wav'],receipt_sha256=seals['receipt']),
             dialogue_status=STATUS,can_render=False,can_register_preview=True,can_adopt=False,final_mix_approved=False,
             parent=dict(id=artifact_id,sha256=media_sha,category='edit',revision=parent['revision']),
             preview_sha256=seals['video'],delivery_status='Temporary dialogue audition only; not listening-approved or final')
    return p,paths,pcm,srt,safe(out(old['output'])/parent['relative_path'],out(old['output']),True)

def verify_video_clock(log):
    headers=log.split('Stream mapping:',1)[0]
    streams=re.findall(r'^\s*Stream #0:\d+[^\n]*: Video: ([^\n]*)',headers,re.MULTILINE)
    if len(streams)!=1 or not re.match(r'h264\b',streams[0]):
        raise ValueError('Audition and original require exactly one H264 picture track')
    frames=re.findall(r'(?m)\bn:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([+-]?[\d.]+)[^\n]*?\bsar:\s*(\d+/\d+)\s+s:\s*(\d+)x(\d+)',log)
    if len(frames)!=reel.TOTAL or any(int(i)!=j or abs(float(t)-j/24)>.00012
        or (sar,w,h)!=('1/1','608','256') for j,(i,t,sar,w,h) in enumerate(frames)):
        raise ValueError('Audition and original must decode all 528 square-pixel 608x256 frames at exact zero-based 24 fps PTS')

def verify_packet_audio(ff,source,target,pcm,srt):
    def run(cmd,binary=False):
        z=subprocess.run([str(ff),'-hide_banner','-nostdin','-xerror','-protocol_whitelist','file','-threads','1',*cmd],
                         capture_output=True,timeout=55,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if z.returncode:raise ValueError('Cannot verify audition streams')
        return z.stdout if binary else (z.stdout.decode('utf8','replace'),z.stderr.decode('utf8','replace'))
    def stream(path):
        res,_=run(['-i',str(path),'-map','0:v:0','-c','copy','-f','streamhash','-hash','sha256','-'])
        return res.strip()
    v=stream(source)
    if not re.fullmatch(r'0,v,SHA256=[0-9a-f]{64}',v) or stream(target)!=v:
        raise ValueError('Audition picture differs from the exact original reel packet stream')
    def video_clock(path):
        _,log=run(['-copyts','-i',str(path),'-map','0:v:0','-vf','showinfo','-fps_mode','passthrough','-f','null','-'])
        verify_video_clock(log)
    video_clock(source)
    video_clock(target)
    _,log=run(['-copyts','-i',str(target),'-map','0:a:0','-af','asettb=1/48000,ashowinfo','-f','null','-'])
    headers=log.split('Stream mapping:',1)[0]
    streams=re.findall(r'^\s*Stream #0:\d+[^\n]*: Audio: ([^\n]*)',headers,re.MULTILINE)
    subtitles=re.findall(r'^\s*Stream #0:\d+[^\n]*: Subtitle: ([^\n]*)',headers,re.MULTILINE)
    if len(streams)!=1 or not re.match(r'aac\b.*48000 Hz, stereo\b',streams[0]) or len(subtitles)!=1:
        raise ValueError('Audition requires exactly one stereo AAC and one embedded caption track')
    blocks=re.findall(r'n:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:[^\n]*?nb_samples:(\d+)',log)
    cursor=0
    for k,(n,pts,count) in enumerate(blocks):
        if int(n)!=k or int(pts)!=cursor or not 0<int(count)<=1024:
            raise ValueError('Audition audio does not start at zero or has a gap/overlap')
        cursor+=int(count)
    if not reel.MIX_SAMPLES<=cursor<=reel.MIX_SAMPLES+1024:
        raise ValueError('Audition audio timestamps do not span the exact 22-second mix')
    embedded,_=run(['-copyts','-i',str(target),'-map','0:s:0','-c:s','srt','-f','srt','-'])
    def normalized_cue(txt):
        lines=txt.strip().splitlines()
        return (lines[:2],''.join(x.strip() for x in lines[2:])) if len(lines)>=3 and '' not in lines[2:] else None
    if not normalized_cue(embedded) or normalized_cue(embedded)!=normalized_cue(srt.decode('utf-8-sig')):
        raise ValueError('Embedded subtitle does not match the same exact pinned external cue')
    raw=run(['-i',str(target),'-map','0:a:0','-c:a','pcm_s16le','-f','s16le','-'],True)
    if len(raw)!=cursor*4:
        raise ValueError('Audition PCM duration disagrees with decoded stream timestamps')
    def samples(data):
        a=array.array('h'); a.frombytes(data)
        if __import__('sys').byteorder!='little':a.byteswap()
        return a
    aa,bb=samples(pcm),samples(raw)
    # Every 0.25 seconds, check both channels and local energy/correlation rather than just container metadata.
    for start in range(0,len(aa),24000):
        ax=aa[start:start+24000:16]; bx=bb[start:start+24000:16]
        p=sum(x*x for x in ax); q=sum(x*x for x in bx)
        ratio=q/max(1,p); corr=sum(x*y for x,y in zip(ax,bx))/(max(1,p*q)**.5)
        if (p>len(ax)*100 and (not .6<ratio<1.5 or corr<.90)) or (p<=len(ax)*100 and q>len(ax)*500):
            raise ValueError('Audition audio differs from its pinned WAV')
    return {'video_packet_sha256':v.split('=')[1],'video_pts_frames':reel.TOTAL,'audio_pts_samples':cursor,'subtitle_timing_verified':True,'audio_streams':1,'audio_matches_wav':True,'pcm_sample_count':len(raw)//4}

def register(db,story,refs,formal,out,safe,digest,origin,root,artifact_id,media_sha,cue,settings,now):
    p,paths,pcm,srt,source=details(db,story,refs,formal,out,safe,digest,origin,root,artifact_id,media_sha,cue)
    identity=json.dumps([PROFILE,"exact-stream-timing-v1",artifact_id,media_sha,p['preview_sha256'],p['audition']['sha256'],hashlib.sha256(srt).hexdigest()],separators=(',',':'))
    key=uuid.uuid5(uuid.NAMESPACE_URL,identity).hex
    old=story.lookup(db,key)
    if old:
        a=story.get(db,old,out,safe,origin)
        if a.get('audition')!=p['audition'] or a.get('sha256')!=p['preview_sha256'] or (a.get('captions') or {}).get('sha256')!=hashlib.sha256(srt).hexdigest():
            raise ValueError('Existing audition differs; will not overwrite')
        return {**a,'reused':True}
    ff=safe(reel.FFMPEG,reel.FFMPEG.parent,True)
    if digest(ff)!=reel.FFMPEG_SHA:raise ValueError('Pinned FFmpeg changed')
    output=out(settings['output'])
    target=safe(output/f'nano-audition-{key}'/'temporary-audition.mp4',output if output.exists() else output.parent)
    output.mkdir(exist_ok=True); target.parent.mkdir(exist_ok=False)
    side=target.parent/'temporary-dialogue.srt'; mf=target.parent/'manifest.json'
    try:
        import shutil
        with paths['video'].open('rb') as src,target.open('xb') as dst:shutil.copyfileobj(src,dst)
        if digest(target)!=p['preview_sha256']:raise ValueError('Audition video changed before registration')
        tech=verify_packet_audio(ff,source,target,pcm,srt)
        with side.open('xb') as f:f.write(srt)
        caption=dict(id=uuid.uuid5(uuid.NAMESPACE_URL,key+':srt').hex,sha256=digest(side),
                     relative_path=side.relative_to(output).as_posix(),file_name=side.name,cue=cue,mime='application/x-subrip')
        item={**p,'id':key,'category':'edit','purpose':'production','title':'22秒临配试听 · 尚未听审',
              'scene':'act01/reel01','workflow':0,'revision':1,'official_source':formal['id'],'source_sha256':formal['sha256'],
              'predecessor':p['parent'],'upstream':None,'prompt':'','mime':'video/mp4','size':target.stat().st_size,
              'sha256':p['preview_sha256'],'relative_path':target.relative_to(output).as_posix(),'dimensions':[608,256],
              'created_at':now(),'output_config_revision':settings['revision'],'formal_asset_written':False,
              'captions':caption,'technical_audition':tech}
        with mf.open('x',encoding='utf8') as f:json.dump(item,f,ensure_ascii=False,indent=2)
        with db:
            db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(key,json.dumps(item,ensure_ascii=False),str(output)))
            for id,title,rel,sha,size,mime in ((key,item['title'],item['relative_path'],item['sha256'],item['size'],item['mime']),
                (caption['id'],'临配试听字幕',caption['relative_path'],caption['sha256'],side.stat().st_size,caption['mime'])):
                db.execute('INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)',(id,title,'edit',rel,str(output),sha,size,mime,'Preview-only unreviewed audio'))
            return story.get(db,story.lookup(db,key),out,safe,origin)
    except BaseException:
        for file in (target,side,mf):
            if file.is_file() and not file.is_symlink() and safe(file,output,True)==file:file.unlink()
        try:target.parent.rmdir()
        except OSError:pass
        raise
