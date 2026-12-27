"""Physical per-packet process PCM accounting, no inference of audible speech from elapsed span."""
import array,csv,math,wave
# At 48 kHz QPC100 quantization and one stereo-frame rounding are harmless; not a permission to fill missing packets.
RATE=48000;TICKS=10_000_000;FRAME_TICKS=TICKS/RATE;PACKET_TOL=2*FRAME_TICKS
def verify_audio(root,c,pic,window=None):
    out={'observed':False,'reason':'missing native audio'}
    try:
        pcm=root/c['pcm'];ix=root/c['index']
        if not pcm.is_file() or not ix.is_file():return out
        if int(c['channels'])!=2 or int(c['rate'])!=RATE or int(c['sampleBits'])!=16 or c['format']!='s16le':raise ValueError('not the admitted ClockScoped PCM format')
        allrows=[];samples=0;lastt=None;received=[]
        with ix.open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f,delimiter=c.get('delimiter',',')):
                t=int(row[c['qpcColumn']]);n=int(row[c['countColumn']]);flags=int(row['flags']);dev=int(row['device_frame']);offset=int(row[c['offsetColumn']])
                if n<=0 or t<=0 or dev<0 or flags&~7 or (lastt is not None and t<=lastt) or offset!=samples*4:raise ValueError('invalid physical packet index')
                received.append(row.get('observed_qpc100'))
                allrows.append((t,n,flags,dev,offset));samples+=n;lastt=t
        if not allrows or pcm.stat().st_size!=samples*4:raise ValueError('sample count differs from raw file')
        first=allrows[0][0];last=int(round(allrows[-1][0]+allrows[-1][1]*FRAME_TICKS))
        # Only this measured process-loopback recorder can report zero on every packet.
        # Never manufacture device positions. Validate the independent packet and receipt clocks.
        qpc_only=len(allrows)>1 and all(r[3]==0 for r in allrows)
        if qpc_only:
            if (pic.get('source')!='HWND-only WGC + target-process tree WASAPI loopback'
                or pic.get('recorderSHA256')!='854bee724d76db48c61ded2c5b379f6c59661dbed560dabb7f970131f8835f00'):
                raise ValueError('unrecognized process loopback recorder')
            native=(root/'native-clock.txt').read_text('utf-8-sig').split()
            fields=('pid','hwnd','width','height','qpcOrigin100','qpcLimit100' if 'qpcLimit100' in pic else 'qpcEnd100')
            if native!=[str(pic[k]) for k in fields] or not all(type(pic[k]) is int and pic[k]>0 for k in fields):
                raise ValueError('native clock or process mismatch')
            start,stop=pic['qpcOrigin100'],pic['qpcEnd100']
            if not (start<=pic['firstVideoQpc100']<pic['lastVideoQpc100']<=stop<=pic[fields[-1]]
                    and first<=pic['firstVideoQpc100'] and last>=pic['lastVideoQpc100']):
                raise ValueError('missing physical audio at video boundaries')
            previous=0
            for (t,n,flags,dev,offset),stamp in zip(allrows,received):
                if n!=480 or flags&5 or (t-first)*RATE!=(offset//4)*TICKS:
                    raise ValueError('process loopback gap, overlap, format or invalid timestamp')
                if not stamp or not stamp.isdecimal() or not max(t,previous)<int(stamp)<=stop+100000:
                    raise ValueError('missing or inconsistent native packet receipt')
                previous=int(stamp)
        # General observation means the intersection with actual rendered frames; a signed inspection supplies its exact game window.
        lo,hi=(int(window[0]),int(window[1])) if window else (max(first,int(pic['firstVideoQpc100'])),min(last,int(pic['lastVideoQpc100'])))
        if hi<=lo:raise ValueError('no positive audio/scene interval')
        covered=0.;peak=nused=silent=flagsil=0;cursor=float(lo);gap_total=overlap_total=gap_max=overlap_max=0.;prev=None;lastdev=None;disc=0
        with pcm.open('rb') as f:
            for t,n,flags,dev,offset in allrows:
                end=t+n*FRAME_TICKS
                if end<=lo or t>=hi:continue
                if flags&4:raise ValueError('invalid clock on programme packet')
                if flags&1 and lo+PACKET_TOL<t<hi:disc+=1;raise ValueError('device discontinuity inside programme')
                if not qpc_only and lastdev is not None and dev!=lastdev:raise ValueError('missing, repeated or foreign device frames inside programme')
                lastdev=dev+n
                l=max(float(lo),t);r=min(float(hi),end)
                gap=max(0.,l-cursor);over=max(0.,cursor-l);gap_total+=gap;overlap_total+=over;gap_max=max(gap_max,gap);overlap_max=max(overlap_max,over)
                covered+=max(0.,r-max(l,cursor));cursor=max(cursor,r)
                if max(gap,over)>PACKET_TOL+1:raise ValueError('uncovered or overlapping interval inside programme')
                # Include only samples whose actual centre falls within [lo,hi). Never credit pre/post-roll sound.
                i=max(0,math.ceil((lo-t)/FRAME_TICKS-.5));j=min(n,math.ceil((hi-t)/FRAME_TICKS-.5))
                if i>=j:continue
                f.seek(offset+4*i);b=f.read((j-i)*4)
                if len(b)!=(j-i)*4:raise ValueError('short scoped audio')
                a=array.array('h');a.frombytes(b);q=max(abs(min(a)),abs(max(a)))
                if flags&2 and q:raise ValueError('nonzero bytes in native silent packet')
                flagsil+=(j-i) if flags&2 else 0
                silent+=sum(1 for k in range(0,len(a),2) if max(abs(a[k]),abs(a[k+1]))<=80)
                peak=max(peak,q);nused+=j-i
        tail=max(0.,hi-cursor);gap_total+=tail;gap_max=max(gap_max,tail)
        if not nused or gap_max>PACKET_TOL+1 or overlap_max>PACKET_TOL+1:raise ValueError('programme endpoints not physically covered')
        if (gap_total+overlap_total)>(hi-lo)*.0005+PACKET_TOL:raise ValueError('aggregate packet timing uncertainty outside tolerance')
        if peak<=80:
            return dict(out,peakS16=peak,nonSilent=False,windowQpc100=[lo,hi],
                        reason=f'no audible-level samples (peakS16={peak}, required >80)')
        return {'observed':True,'devicePositionVerified':not qpc_only,
                'continuity':'native QPC + observed QPC + exact PCM offsets' if qpc_only else 'device frames + native QPC',
                'scope':'programme' if window else 'video-capture intersection','channels':2,'hz':RATE,'sampleFrames':samples,'windowSampleFrames':nused,'windowQpc100':[lo,hi],'firstQpc100':first,'endQpc100':last,
                'overlapSeconds':covered/TICKS,'physicalWindowSeconds':nused/RATE,'windowSeconds':(hi-lo)/TICKS,'maxGapQpc100':gap_max,'maxOverlapQpc100':overlap_max,'sumGapQpc100':gap_total,'sumOverlapQpc100':overlap_total,
                'silentFlagWindowFrames':flagsil,'belowThresholdWindowFrames':silent,'peakS16':peak,'nonSilent':peak>80,'discontinuitiesInWindow':disc,'source':'HWND-owner process-tree WASAPI; audible-level samples are not proof of speech'}
    except (OSError,ValueError,KeyError,IndexError,OverflowError,wave.Error) as e:return dict(out,reason='unconfirmed scoped PCM: '+str(e)[:130])
