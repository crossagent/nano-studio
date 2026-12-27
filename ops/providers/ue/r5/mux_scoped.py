"""Optional post-release review copy. Original WGC bytes and WASAPI packets stay untouched."""
import argparse,csv,json,subprocess,tempfile,shutil,wave
from contextlib import ExitStack
from pathlib import Path
from scoped_audio import RATE,TICKS,verify_audio
SPEC=dict(pcm='process-pcm.s16',index='audio-packets.csv',format='s16le',channels=2,rate=48000,sampleBits=16,qpcColumn='qpc100',countColumn='frames',offsetColumn='byte_offset',offsetUnit='bytes')
def mux(root,ffmpeg,native=False):
    root=root.resolve(strict=True);pic=json.loads((root/'origin.json').read_text())
    window=None
    if native:
        gate=json.loads((root.parent/'capture-ready.json').read_bytes())
        if gate['pid']!=pic['pid'] or gate['hwnd']!=pic['hwnd']:raise ValueError('foreign audio gate')
        window=[gate['qpcAnchor'][0],pic['lastVideoQpc100']]
    audio=verify_audio(root,SPEC,pic,window)
    # Conversion preserves measured native silence. The verifier gates the request before mux.
    if not audio['physicalIntegrity'] or (not native and not audio['observed']):raise RuntimeError(audio['reason'])
    output=root/'review.mp4'
    if output.exists():raise FileExistsError('review already exists')
    with (root/'delivered-video.csv').open() as f:rows=list(csv.DictReader(f))
    pts=[int(r['source_qpc100']) for r in rows]
    if len(pts)!=pic['frames'] or len(pts)<2 or any(a>=b for a,b in zip(pts,pts[1:])):raise ValueError('invalid delivered-video timestamps')
    # Round once from the original epoch. Rounding each VFR interval accumulates drift.
    ms=[(q-pts[0]+5000)//10000 for q in pts]
    # Physical copies of game/engine/derived-data are never made. Temporary JPEG slices only for this mux.
    media=(root/'samples.mjpg').stat().st_size;span=(pts[-1]-pts[0])/1e7
    if shutil.disk_usage(root).free < media+span*RATE*8+96*1024**2:raise RuntimeError('not enough evidence disk for conform')
    with tempfile.TemporaryDirectory(prefix='mux-',dir=root) as tmp:
        tmp=Path(tmp);index='ffconcat version 1.0\n';offset=0
        with (root/'samples.mjpg').open('rb') as src:
            for k,row in enumerate(rows):
                if int(row['byte_offset'])!=offset:raise ValueError('invalid JPEG offsets')
                n=int(row['length']);b=src.read(n)
                if len(b)!=n or not b.startswith(b'\xff\xd8') or not b.endswith(b'\xff\xd9'):raise ValueError('invalid framed JPEG')
                name=f'f{k:06}.jpg';(tmp/name).write_bytes(b);offset+=n
                index+='file '+name+'\noption framerate 1000\n'
                if k+1<len(rows):index+=f'duration {ms[k+1]-ms[k]}ms\n'
            if src.read(1):raise ValueError('trailing source JPEGs')
        (tmp/'visual.ffconcat').write_text(index,'ascii');end=(pic['qpcEnd100']-pts[0])*RATE//TICKS
        if end<=0 or end>RATE*605:raise ValueError('invalid native end clock')
        # End a PCM stream exactly at each hole. Never carry samples across the jump
        # in a fixed-size codec block. Round absolute concat anchors, not successive durations.
        gaps=[];missing=skipped=at=lead_us=start_us=0;w=None
        audio_list='ffconcat version 1.0\n'
        with (root/SPEC['pcm']).open('rb') as src,(root/SPEC['index']).open(encoding='utf-8-sig') as ix,ExitStack() as files:
            for row in csv.DictReader(ix):
                count=int(row['frames']);b=src.read(count*4);q=int(row['qpc100'])
                if int(row['flags'])&4:raise ValueError('bad native timestamp flag: raw retained; do not substitute a false sync')
                where=(q-pts[0])*RATE//TICKS
                if where>=end:continue
                if where>at:
                    if not window or q>window[0]:raise ValueError('audio hole outside pre-roll')
                    us=round(where*1000000/RATE)
                    if w:
                        files.close();w=None
                        audio_list+=f'duration {us-start_us}us\n'
                    else:lead_us=us
                    start_us=us
                    gaps.append((at-missing,where-at));missing+=where-at;at=where
                trim=max(0,at-where);skipped+=min(trim,count)
                kept=b[4*trim:4*(trim+min(max(0,count-trim),max(0,end-at)))]
                if not kept:continue
                if not w:
                    name=f'a{len(gaps)}.wav'
                    w=files.enter_context(wave.open(str(tmp/name),'wb'))
                    w.setparams((2,2,RATE,0,'NONE',''))
                    audio_list+='file '+name+'\n'
                w.writeframesraw(kept);at+=len(kept)//4
        if at<=missing:raise ValueError('empty aligned audio')
        (tmp/'audio.ffconcat').write_text(audio_list,'ascii')
        tmpout=tmp/'review.mp4'
        # Reordering would turn a long loading interval into a negative first DTS.
        # Start an indexed fragment on the next actual frame every half second.
        args=[str(ffmpeg),'-nostdin','-hide_banner','-loglevel','error','-f','concat','-safe','0','-i',str(tmp/'visual.ffconcat'),
              '-itsoffset',f'{lead_us}us','-f','concat','-i',str(tmp/'audio.ffconcat'),'-map','0:v:0','-map','1:a:0',
              '-c:v','libx264','-preset','veryfast','-threads','2','-pix_fmt','yuv420p','-fps_mode','vfr','-enc_time_base:v','1:1000',
              '-bf','0','-forced-idr','1','-force_key_frames','expr:if(isnan(prev_forced_t),1,gte(t,prev_forced_t+0.5))',
              '-c:a','copy','-movie_timescale',str(RATE),'-movflags','+frag_keyframe+delay_moov',str(tmpout)]
        subprocess.run(args,check=True,timeout=360,cwd=tmp)
        tmpout.rename(output)
        (root/'mux.json').write_text(json.dumps({'method':'QPC video and contiguous PCM runs in fragmented MP4','frames':len(pts),'spanSeconds':span,'audio':audio,'inputPhysicalFrames':audio['sampleFrames'],'conformedAudioFrames':at-missing,'preRollAudioGaps':gaps,'conformInsertedGapFrames':0,'conformSkippedPreRollOrOverlappingFrames':skipped,'excludedTailFrames':audio['sampleFrames']-skipped-(at-missing),'authoritativeSources':['samples.mjpg','delivered-video.csv','audio-packets.csv','process-pcm.s16','native-clock.txt','source-video.csv']},indent=2),'utf8')
    return output
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--av',type=Path,required=True);p.add_argument('--ffmpeg',type=Path,required=True);p.add_argument('--native',action='store_true');a=p.parse_args();print(mux(a.av,a.ffmpeg,a.native))
