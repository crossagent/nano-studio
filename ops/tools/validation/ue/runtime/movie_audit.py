"""Decode both actual final streams with the registered FFmpeg; compare decoded timestamps to raw QPC and PCM evidence."""
from bisect import bisect_left,bisect_right
from fractions import Fraction
from hashlib import sha256
import csv,json,subprocess,re,struct
from pathlib import Path
import av

def check(x,m):
    if not x:raise ValueError(m)

def boxes(f,begin,end):
    while begin<end:
        f.seek(begin);raw=f.read(8)
        check(len(raw)==8,'truncated MP4 box')
        size,tag=struct.unpack('>I4s',raw)
        check(8<=size<=end-begin,'wrong MP4 box length')
        yield tag,begin+8,begin+size
        begin+=size

def movie_duration(f,end,ticks):
    def one(tag,parent):
        matches=[(a,b) for name,a,b in boxes(f,*parent) if name==tag]
        check(len(matches)==1,'missing or duplicate MP4 duration box')
        return matches[0]
    moov=one(b'moov',(0,end));mh,_=one(b'mvhd',moov);f.seek(mh)
    version=f.read(1);check(version in (b'\0',b'\1'),'wrong movie duration header')
    f.seek(mh+(20 if version==b'\1' else 12))
    check(f.read(4)==struct.pack('>I',48000),'wrong movie duration scale')
    a,b=one(b'mehd',one(b'mvex',moov));f.seek(a)
    check(b-a==8 and f.read(8)==struct.pack('>II',0,ticks),'wrong declared fragment duration')

def fragment_index(movie,v,a,keys,ticks):
    # A scan can hide a broken footer. This FFmpeg mux writes one video run then
    # zero or more PCM packets per mdat. Rebuild the audio tfra from their actual positions.
    with movie.open('rb') as f:
        f.seek(-16,2);footer=f.read(16);size=int.from_bytes(footer[-4:],'big')
        check(footer[:12]==b'\0\0\0\x10mfro\0\0\0\0' and 72+19*len(keys)<=size<=f.tell(),'missing MP4 fragment index')
        f.seek(-size,2)
        mfra=f.tell();movie_duration(f,mfra,ticks);f.seek(mfra)
        header=struct.pack('>I4sIIII',24+19*len(keys),b'tfra',1<<24,v.id,0,len(keys))
        check(f.read(32)==footer[-4:]+b'mfra'+header,'invalid MP4 fragment index')
        entries=struct.iter_unpack('>QQ3s',f.read(19*len(keys)))
        table=f.tell();index=v.index_entries;pcm=a.index_entries
        audio=bytearray();j=end=0
        for k,(dts,offset,loc) in enumerate(entries):
            i=keys[k]
            item=index[i]
            check(dts==item.timestamp and offset<item.pos and loc[1:]==b'\1\1','invalid MP4 keyframe index')
            f.seek(offset);box=f.read(8)
            check((not k or offset==end) and box[4:]==b'moof' and offset+int.from_bytes(box[:4],'big')+8==item.pos,'wrong MP4 fragment offset')
            ids=[]
            for tag,start,stop in boxes(f,offset+8,item.pos-8):
                if tag!=b'traf':continue
                headers=[a for name,a,_ in boxes(f,start,stop) if name==b'tfhd']
                check(len(headers)==1,'missing MP4 track header')
                f.seek(headers[0]+4);ids.append(int.from_bytes(f.read(4),'big'))
            check(len(ids)==len(set(ids)) and v.id in ids and loc[0]==ids.index(v.id)+1,'invalid video traf locator')
            f.seek(item.pos-8);box=f.read(8);end=item.pos-8+int.from_bytes(box[:4],'big')
            check(box[4:]==b'mdat' and item.pos<end<=mfra,'invalid MP4 media data')
            pos=item.pos
            for n in range(i,keys[k+1] if k+1<len(keys) else len(index)):
                packet=index[n]
                check(packet.pos==pos and packet.size>0,'invalid MP4 video sample offset')
                pos+=packet.size
            if pos<end:
                check(j<len(pcm) and pcm[j].timestamp>=0,'missing MP4 audio sample')
                check(a.id in ids,'missing MP4 audio track fragment')
                audio.extend(struct.pack('>QQ3B',pcm[j].timestamp,offset,ids.index(a.id)+1,1,1))
            while pos<end:
                check(j<len(pcm),'missing MP4 audio sample')
                packet=pcm[j];j+=1
                check(packet.pos==pos and packet.size>0 and packet.size%4==0,'invalid MP4 audio sample offset')
                pos+=packet.size
            check(pos==end,'MP4 samples outside fragment')
        check(end==mfra and j==len(pcm),'unindexed MP4 samples')
        header=struct.pack('>I4sIIII',24+len(audio),b'tfra',1<<24,a.id,0,len(audio)//19)
        f.seek(table)
        check(size==table-mfra+24+len(audio)+16 and f.read(24+len(audio))==header+audio,'invalid MP4 audio fragment index')

def playback(movie,frames,cover,lo,hi):
    """Check the advertised timeline and actually seek before any sequential read in this player."""
    times=[round(t*av.time_base) for t in frames]
    keys=[];seeks=[]
    with av.open(str(movie),format='mp4',options={'enable_drefs':'0','use_absolute_path':'0'}) as player:
        check(len(player.streams.video)==len(player.streams.audio)==1,'unexpected MP4 tracks')
        v,a=player.streams.video[0],player.streams.audio[0]
        check(v.name=='h264' and a.name=='pcm_s16le' and a.time_base==Fraction(1,48000) and player.start_time==v.start_time==0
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
        fragment_index(movie,v,a,keys,round(max(vd,cover[1])*48000))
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

def verify_pcm(root,raw,audit,audio,window):
    """Intersect each raw packet with the video clock. Compare the retained bytes
    in the decoder's block sizes, which need not match the recorder's packets."""
    zero=raw['firstVideoQpc100'];stop=(raw['qpcEnd100']-zero)*48000//10000000
    ledger=root/'audio-packets.csv'
    if 'audioPacketsSHA256' in raw:
        check(sha256(ledger.read_bytes()).hexdigest()==raw['audioPacketsSHA256'],'changed PCM packet ledger')
    pending=bytearray();digest=sha256();gaps=[];gate=None
    cursor=total=skipped=count=i=last=0
    with ledger.open(encoding='utf-8-sig',newline='') as ix,(root/'process-pcm.s16').open('rb') as pcm:
        for row in csv.DictReader(ix):
            q=int(row['qpc100']);n=int(row['frames'])
            check(q>last and n>0 and int(row['byte_offset'])==pcm.tell(),'invalid PCM packet offset or clock')
            last=q;total+=n
            data=pcm.read(n*4)
            check(len(data)==n*4,'short raw PCM packet')
            start=(q-zero)*48000//10000000
            if start>=stop:continue
            lo=max(cursor,start);hi=min(stop,start+n)
            skipped+=min(n,lo-start)
            if hi<=lo:continue
            if lo>cursor:
                if gate is None:gate=json.loads((root.parent/'capture-ready.json').read_bytes())
                ready=gate['qpcAnchor'][0]
                check(gate['pid']==raw['pid'] and gate['hwnd']==raw['hwnd'] and q<=ready<=window[0]
                      and ready==audit['audio']['readyQpc100'],'audio hole inside stable capture')
                check(not pending,'decoded audio block crosses PCM gap')
                gaps.append([count,lo-cursor])
            kept=data[4*(lo-start):4*(hi-start)]
            digest.update(kept);pending.extend(kept);cursor=hi
            while pending:
                check(i<len(audio),'decoded audio ends before retained PCM')
                t,frames,decoded=audio[i];size=frames*4
                check(t==cursor-len(pending)//4,'decoded audio differs from packet clock')
                if len(pending)<size:break
                check(sha256(pending[:size]).hexdigest()==decoded,f'decoded PCM differs from raw at block starting sample {t}')
                del pending[:size]
                count+=frames;i+=1
        check(not pcm.read(1),'unindexed raw PCM')
    check(i==len(audio) and not pending and gaps==audit['preRollAudioGaps']
          and count==audit['conformedAudioFrames'],'decoded audio jump, trim or padding')
    check(total==audit['inputPhysicalFrames'] and skipped==audit['conformSkippedPreRollOrOverlappingFrames']
          and total-skipped-count==audit['excludedTailFrames'] and audit['conformInsertedGapFrames']==0,'invalid conform accounting')
    return count,cursor,digest.hexdigest()

def validate_movie(root,movie,ffmpeg,window):
    root=Path(root);raw=json.loads((root/'origin.json').read_bytes());audit=json.loads((root/'mux.json').read_bytes())
    with (root/'delivered-video.csv').open() as f:pts=[int(r['source_qpc100']) for r in csv.DictReader(f)]
    check(len(pts)>=2 and audit['frames']==len(pts)==raw['frames'],'raw and conformed visual counts differ')
    check(pts[0]==raw['firstVideoQpc100'] and pts[-1]==raw['lastVideoQpc100']<=raw['qpcEnd100'],'wrong PCM video boundaries')
    actual=Path(movie);cmd=[str(ffmpeg),'-hide_banner','-nostdin','-loglevel','error','-xerror','-i',str(actual),'-map','0:v:0','-c:v','rawvideo','-pix_fmt','yuv420p','-fps_mode:v','passthrough','-enc_time_base:v','1:1000000','-threads:v','1','-map','0:a:0','-c:a','pcm_s16le','-f','framehash','-hash','SHA256','pipe:1']
    r=subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=450,check=False)
    check(r.returncode==0,'review MP4 cannot fully decode')
    text=r.stdout.decode('ascii');tb={int(i):float(Fraction(v.strip())) for i,v in re.findall(r'(?m)^#tb (\d+):\s*(\d+/\d+)',text)}
    check(re.search(r'(?m)^#media_type 0: video',text) and re.search(r'(?m)^#media_type 1: audio',text) and re.search(r'(?m)^#sample_rate 1: 48000',text),'wrong final stream contract')
    check(tb[1]==1/48000 and '#hash: SHA256' in text and '#codec_id 1: pcm_s16le' in text,'unexpected decoded PCM format')
    frames=[];audio=[]
    for line in text.splitlines():
        if not line or line[0]=='#':continue
        fields=line.split(',');check(len(fields)>=6,'unknown decode ledger')
        sid,_,ts,dur,size=(int(fields[j].strip()) for j in range(5));check(dur>0 and size>0 and sid in (0,1),'empty or extra decoded stream')
        if sid==0:frames.append(ts*tb[0])
        else:
            check(sid==1 and size==dur*4,'partial decoded stereo PCM')
            audio.append((ts,dur,fields[5].strip()))
    check(len(frames)==len(pts) and audio,'incomplete decoded review')
    # Exact source frames are not CFR. Mux time base is one millisecond, not a 30-Hz grid.
    worst=max(abs(t-(q-pts[0])/1e7) for t,q in zip(frames,pts))
    check(all(round(t*1000000)==(q-pts[0]+5000)//10000*1000 for t,q in zip(frames,pts)),'decoded picture timing differs from original QPC')
    check(all(a<b for a,b in zip(frames,frames[1:])),'duplicate decoded timestamp')
    count,end,pcm_sha=verify_pcm(root,raw,audit,audio,window)
    cover=(audio[0][0]/48000,end/48000)
    lo=(window[0]-pts[0])/1e7;hi=(window[1]-pts[0])/1e7
    check(audio[0][0]<=(window[0]-pts[0])*48000//10000000 and end>=(window[1]-pts[0])*48000//10000000
          and frames[0]<=lo+.0021 and frames[-1]>=hi-.0021,'decoded output does not span actual programme')
    skipped=audit['conformSkippedPreRollOrOverlappingFrames'];tail=audit['excludedTailFrames']
    try:seek=playback(actual,frames,cover,lo,hi)
    except (av.FFmpegError,OSError,OverflowError) as exc:raise ValueError('MP4 playback or seek failed') from exc
    return dict(fullyDecoded=True,playback=seek,videoFrames=len(frames),firstVideoPTS=frames[0],lastVideoPTS=frames[-1],maxFramePTSErrorSeconds=worst,
        audioDecodedFrames=count,decodedPCMSHA256=pcm_sha,encoderPrimingFrames=0,conformedAudioFrames=count,audioPTS=cover,maxAudioJoinErrorSeconds=0,encoderPaddingFrames=0,
        inputPhysicalFrames=audit['inputPhysicalFrames'],insertedGapFrames=audit['conformInsertedGapFrames'],skippedOrPrerollFrames=skipped,excludedTailFrames=tail)
