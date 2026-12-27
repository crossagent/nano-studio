"""Decode both actual final streams with the registered FFmpeg; compare decoded timestamps to raw QPC and PCM evidence."""
from fractions import Fraction
import csv,json,math,subprocess,re
from pathlib import Path
def check(x,m):
    if not x:raise ValueError(m)
def validate_movie(root,movie,ffmpeg,window):
    root=Path(root);raw=json.loads((root/'origin.json').read_bytes());audit=json.loads((root/'mux.json').read_bytes())
    with (root/'delivered-video.csv').open() as f:pts=[int(r['source_qpc100']) for r in csv.DictReader(f)]
    check(len(pts)>=2 and audit['frames']==len(pts)==raw['frames'],'raw and conformed visual counts differ')
    actual=Path(movie);cmd=[str(ffmpeg),'-hide_banner','-nostdin','-loglevel','error','-xerror','-i',str(actual),'-map','0:v:0','-c:v','rawvideo','-pix_fmt','yuv420p','-fps_mode:v','passthrough','-enc_time_base:v','1:1000000','-threads:v','1','-map','0:a:0','-c:a','pcm_s16le','-f','framehash','-hash','SHA256','pipe:1']
    r=subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=450,check=False)
    check(r.returncode==0,'review MP4 cannot fully decode')
    text=r.stdout.decode('ascii');tb={int(i):float(Fraction(v.strip())) for i,v in re.findall(r'(?m)^#tb (\d+):\s*(\d+/\d+)',text)}
    check(re.search(r'(?m)^#media_type 0: video',text) and re.search(r'(?m)^#media_type 1: audio',text) and re.search(r'(?m)^#sample_rate 1: 48000',text),'wrong final stream contract')
    check(tb[1]==1/48000,'unexpected decoded audio time base')
    frames=[];audio=[]
    for line in text.splitlines():
        if not line or line[0]=='#':continue
        fields=line.split(',');check(len(fields)>=6,'unknown decode ledger')
        sid,_,ts,dur,size=(int(fields[j].strip()) for j in range(5));check(dur>0 and size>0 and sid in (0,1),'empty or extra decoded stream')
        if sid==0:frames.append(ts*tb[0])
        else:
            check(sid==1 and size==dur*4,'partial decoded stereo PCM')
            audio.append((ts,dur))
    check(len(frames)==len(pts) and audio,'incomplete decoded review')
    # Exact source frames are not CFR. Mux time base is one millisecond, not a 30-Hz grid.
    worst=max(abs(t-(q-pts[0])/1e7) for t,q in zip(frames,pts));check(worst<=.0021,'decoded picture timing differs from original QPC')
    check(all(a<b for a,b in zip(frames,frames[1:])),'duplicate decoded timestamp')
    # Check every decoded PCM boundary in integer samples, including a hole across video zero.
    gaps=audit['preRollAudioGaps'];count=shift=index=maxerr=0
    for t,n in audio:
        if index<len(gaps) and gaps[index][0]==count:
            ready=audit['audio']['readyQpc100']
            check(ready and t*10000000<=(ready-pts[0])*48000 and ready<=window[0],'audio hole inside stable capture')
            check(gaps[index][1]>0,'invalid decoded audio gap')
            shift+=gaps[index][1];index+=1
        maxerr=max(maxerr,abs(t-(count+shift)))
        count+=n
    expect=audit['conformedAudioFrames']
    check(index==len(gaps) and count==expect and maxerr==0,'decoded audio jump, trim or padding')
    cover=(audio[0][0]/48000,(count+shift)/48000)
    lo=(window[0]-pts[0])/1e7;hi=(window[1]-pts[0])/1e7
    check(audio[0][0]<=(window[0]-pts[0])*48000//10000000 and count+shift>=(window[1]-pts[0])*48000//10000000
          and frames[0]<=lo+.0021 and frames[-1]>=hi-.0021,'decoded output does not span actual programme')
    skipped=audit['conformSkippedPreRollOrOverlappingFrames'];tail=audit['excludedTailFrames']
    check(audit['inputPhysicalFrames']==count+skipped+tail and audit['conformInsertedGapFrames']==0
          and min(skipped,tail)>=0,'invalid conform accounting')
    return dict(fullyDecoded=True,videoFrames=len(frames),firstVideoPTS=frames[0],lastVideoPTS=frames[-1],maxFramePTSErrorSeconds=worst,
        audioDecodedFrames=count,encoderPrimingFrames=0,conformedAudioFrames=expect,audioPTS=cover,maxAudioJoinErrorSeconds=maxerr/48000,encoderPaddingFrames=count-expect,
        inputPhysicalFrames=audit['inputPhysicalFrames'],insertedGapFrames=audit['conformInsertedGapFrames'],skippedOrPrerollFrames=skipped,excludedTailFrames=tail)
