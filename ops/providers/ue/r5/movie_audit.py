"""Decode both actual final streams with the registered FFmpeg; compare decoded timestamps to raw QPC and PCM evidence."""
from bisect import bisect_left,bisect_right
from fractions import Fraction
import csv,json,subprocess,re,struct
from pathlib import Path
import av

def check(x,m):
    if not x:raise ValueError(m)

def fragment_index(movie,v,keys):
    # A scan can hide a broken footer. Check the video tfra written by this FFmpeg mux
    # against demuxed key packets. Each moof precedes the mdat header and its first IDR.
    with movie.open('rb') as f:
        f.seek(-16,2);footer=f.read(16);size=int.from_bytes(footer[-4:],'big')
        check(footer[:8]==b'\0\0\0\x10mfro' and 48+19*len(keys)<=size<=f.tell(),'missing MP4 fragment index')
        f.seek(-size,2)
        header=struct.pack('>I4sIIII',24+19*len(keys),b'tfra',1<<24,v.id,0,len(keys))
        check(f.read(32)==footer[-4:]+b'mfra'+header,'invalid MP4 fragment index')
        entries=struct.iter_unpack('>QQ3s',f.read(19*len(keys)))
        index=v.index_entries
        for i,(dts,offset,loc) in zip(keys,entries):
            item=index[i]
            check(dts==item.timestamp and offset<item.pos and loc==b'\1\1\1','invalid MP4 keyframe index')
            f.seek(offset);box=f.read(8)
            check(box[4:]==b'moof' and offset+int.from_bytes(box[:4],'big')+8==item.pos,'wrong MP4 fragment offset')

def playback(movie,frames,cover,lo,hi):
    """Check the advertised timeline and actually seek before any sequential read in this player."""
    times=[round(t*av.time_base) for t in frames]
    keys=[];seeks=[]
    with av.open(str(movie),format='mp4',options={'enable_drefs':'0','use_absolute_path':'0'}) as player:
        check(len(player.streams.video)==len(player.streams.audio)==1,'unexpected MP4 tracks')
        v,a=player.streams.video[0],player.streams.audio[0]
        check(v.name=='h264' and a.name=='pcm_s16le' and player.start_time==v.start_time==0
              and a.start_time is not None and v.duration and a.duration and player.duration,'missing MP4 timeline')
        vd=float(v.duration*v.time_base);ad=float(a.duration*a.time_base)
        # The final JPEG has one tick of the 1 kHz video input clock. Audio can have a leading hole.
        check(round(vd*av.time_base)==times[-1]+1000 and round(a.start_time*a.time_base*48000)==round(cover[0]*48000)
              and round(ad*48000)==round((cover[1]-cover[0])*48000)
              and abs(player.duration-round(max(vd,cover[1])*av.time_base))<=1,'wrong MP4 stream or container duration')
        index=v.index_entries
        check(len(index)==len(times) and index[0].timestamp==0,'missing MP4 index or nonzero first DTS')
        for i,t in enumerate(times):
            item=index[i]
            check(not item.is_discard and round(item.timestamp*v.time_base*av.time_base)==t,'MP4 DTS differs from picture')
            if item.is_keyframe:keys.append(i)
            check(keys and t-times[keys[-1]]<=500000,'MP4 keyframe too far from visible frame')
        fragment_index(movie,v,keys)
        v.codec_context.thread_count=1
        for target in (lo,(lo+hi)/2,hi):
            us=min(times[-1],round(target*av.time_base))
            start=keys[bisect_right(keys,us,key=times.__getitem__)-1]
            end=bisect_left(times,us)
            # Seek down on the encoded ms grid so rescaling cannot choose a future IDR.
            player.seek(us//1000*1000,backward=True,any_frame=False)
            decoded=player.decode(video=0)
            for i in range(start,end+1):
                frame=next(decoded,None)
                check(frame is not None and frame.pts is not None and (i!=start or frame.key_frame)
                      and round(frame.pts*frame.time_base*av.time_base)==times[i],'MP4 seek missed indexed picture')
            seeks.append(dict(targetSeconds=us/av.time_base,keyframeSeconds=frames[start],
                              firstAtOrAfterSeconds=frames[end],decodedFrames=end-start+1))
        return dict(containerDurationSeconds=player.duration/av.time_base,videoDurationSeconds=vd,
                    audioDurationSeconds=ad,firstVideoDTS=float(index[0].timestamp*v.time_base),keyframes=len(keys),seeks=seeks)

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
    worst=max(abs(t-(q-pts[0])/1e7) for t,q in zip(frames,pts))
    check(all(round(t*1000000)==(q-pts[0]+5000)//10000*1000 for t,q in zip(frames,pts)),'decoded picture timing differs from original QPC')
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
    try:seek=playback(actual,frames,cover,lo,hi)
    except (av.FFmpegError,OSError,OverflowError) as exc:raise ValueError('MP4 playback or seek failed') from exc
    return dict(fullyDecoded=True,playback=seek,videoFrames=len(frames),firstVideoPTS=frames[0],lastVideoPTS=frames[-1],maxFramePTSErrorSeconds=worst,
        audioDecodedFrames=count,encoderPrimingFrames=0,conformedAudioFrames=expect,audioPTS=cover,maxAudioJoinErrorSeconds=maxerr/48000,encoderPaddingFrames=count-expect,
        inputPhysicalFrames=audit['inputPhysicalFrames'],insertedGapFrames=audit['conformInsertedGapFrames'],skippedOrPrerollFrames=skipped,excludedTailFrames=tail)
