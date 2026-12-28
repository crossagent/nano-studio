"""Physical per-packet process PCM accounting, no inference of audible speech from elapsed span."""
import array,csv,hashlib,math,re,wave
# At 48 kHz QPC100 quantization and one stereo-frame rounding are harmless; not a permission to fill missing packets.
RATE=48000;TICKS=10_000_000;FRAME_TICKS=TICKS/RATE;PACKET_TOL=2*FRAME_TICKS
PERIOD=480*TICKS//RATE
def verify_audio(root,c,pic,window=None,ready=None):
    defects=[];drain=[]
    out={'observed':False,'physicalIntegrity':False,'preRollDefects':defects,'drainPackets':drain,'reason':'missing native audio'}
    try:
        pcm=root/c['pcm'];ix=root/c['index']
        if not pcm.is_file() or not ix.is_file():return out
        if c['format']!='s16le' or any(type(c[k]) is not int or c[k]!=v for k,v in (('channels',2),('rate',RATE),('sampleBits',16))):
            raise ValueError('not the admitted ClockScoped PCM format')
        allrows=[];samples=0;lastt=None;received=[]
        with ix.open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f,delimiter=c.get('delimiter',',')):
                t=int(row[c['qpcColumn']]);n=int(row[c['countColumn']]);flags=int(row['flags']);dev=int(row['device_frame']);offset=int(row[c['offsetColumn']])
                if n<=0 or t<=0 or dev<0 or flags&~7 or (lastt is not None and t<=lastt) or offset!=samples*4:raise ValueError('invalid physical packet index')
                received.append(row.get('observed_qpc100'))
                allrows.append((t,n,flags,dev,offset));samples+=n;lastt=t
        if len(allrows)<2 or pcm.stat().st_size!=samples*4:raise ValueError('missing packets or sample count differs from raw file')
        first=allrows[0][0];last=int(round(allrows[-1][0]+allrows[-1][1]*FRAME_TICKS))
        # Keep the original process, receipt clocks and byte offsets binding even during load.
        rec_sha=pic.get('recorderSHA256')
        if (pic.get('source')!='HWND-only WGC + target-process tree WASAPI loopback'
            or not isinstance(rec_sha,str) or not re.fullmatch(r'[0-9a-f]{64}',rec_sha)):
            raise ValueError('unrecognized process loopback recorder')
        native=(root/'native-clock.txt').read_text('utf-8-sig').split()
        fields=('pid','hwnd','width','height','qpcOrigin100','qpcLimit100' if 'qpcLimit100' in pic else 'qpcEnd100')
        if native!=[str(pic[k]) for k in fields] or not all(type(pic[k]) is int and pic[k]>0 for k in fields):
            raise ValueError('native clock or process mismatch')
        start,stop=pic['qpcOrigin100'],pic['qpcEnd100']
        exited=pic.get('recorderExitQpc100')
        if exited is not None or 'audioPacketsSHA256' in pic:
            if (type(exited) is not int or exited<stop or type(pic.get('encoderPID')) is not int
                or pic['encoderPID']<=0 or pic['encoderPID']==pic['pid']
                or pic.get('audioPacketsSHA256')!=hashlib.sha256(ix.read_bytes()).hexdigest()):
                raise ValueError('unconfirmed ClockScoped process exit or changed packet receipts')
            out.update(recorderPID=pic['encoderPID'],recorderExitQpc100=exited)
        begin,end=pic['firstVideoQpc100'],pic['lastVideoQpc100']
        lo,hi=window if window is not None else (begin,end)
        # The programme can start later than the live gate. Never move the gate to hide a stall.
        if ready is None:ready=lo if window is not None else 0
        if (not all(type(t) is int for t in (lo,hi,ready,begin,end,stop))
            or not start<=begin<=lo<hi<=end<=stop<=pic[fields[-1]]
            or (ready and not begin<=ready<=lo) or first>begin or last<end):
            raise ValueError('missing physical audio at video boundaries or invalid programme clock')
        out.update(windowQpc100=[lo,hi],readyQpc100=ready or None,firstQpc100=first,endQpc100=last,
                   videoStopQpc100=stop,lastVideoQpc100=end,sampleFrames=samples)
        # Only this measured process-loopback recorder can report zero on every packet.
        qpc_only=all(r[3]==0 for r in allrows)
        previous=0;expected=None;lastdev=None
        for (t,n,flags,dev,offset),stamp in zip(allrows,received):
            if (qpc_only and n!=480) or flags&4:raise ValueError('invalid packet format or native timestamp')
            if not stamp or not stamp.isdecimal():
                raise ValueError('missing native packet receipt')
            stamp=int(stamp)
            if (stamp<=max(t,previous) or (exited is not None and stamp>exited)
                or (stamp>stop and stamp-t>3*PERIOD)):
                raise ValueError('missing or inconsistent native packet receipt')
            delta=t-expected if expected is not None else 0
            device=dev-lastdev if lastdev is not None and not qpc_only else 0
            packet_end=t+round(n*FRAME_TICKS)
            if packet_end>stop or stamp>stop+PERIOD:
                # Keep the normal one-period receipt limit for all video content. Only a
                # contiguous suffix after the last frame may drain while the recorder exits.
                # Bound both the queue and latency to one in-flight and two queued packets.
                if (not exited or n!=480 or t<end or expected!=t or len(drain)>=3
                    or not packet_end<=stamp<=stop+3*PERIOD):
                    raise ValueError(f'unverified audio drain at byte {offset}: sample={t-stop}, receipt={stamp-stop} ticks from stop')
                drain.append(dict(qpc100=t,endQpc100=packet_end,observedQpc100=stamp,
                                  afterStopQpc100=stamp-stop,frames=n,byteOffset=offset))
            previous=stamp
            if delta or device or flags&1:
                # Both sides of a timing defect must precede the gate. A flagged packet
                # overlapping the live interval is never a clean first programme packet.
                if max(t,expected or t)>ready or ((device or flags&1) and packet_end>ready):
                    raise ValueError('process loopback gap, overlap or discontinuity outside pre-roll')
                defects.append(dict(qpc100=t,deltaQpc100=delta,deviceDeltaFrames=device,flags=flags,byteOffset=offset))
            expected=packet_end;lastdev=dev+n
        covered=0.;peak=nused=silent=flagsil=0;cursor=float(lo);gap_total=overlap_total=gap_max=overlap_max=0.
        with pcm.open('rb') as f:
            for t,n,flags,dev,offset in allrows:
                end=t+n*FRAME_TICKS
                if flags&2:
                    f.seek(offset)
                    if any(f.read(n*4)):raise ValueError('nonzero bytes in native silent packet')
                if end<=lo or t>=hi:continue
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
                flagsil+=(j-i) if flags&2 else 0
                silent+=sum(1 for k in range(0,len(a),2) if max(abs(a[k]),abs(a[k+1]))<=80)
                peak=max(peak,q);nused+=j-i
        tail=max(0.,hi-cursor);gap_total+=tail;gap_max=max(gap_max,tail)
        if not nused or gap_max>PACKET_TOL+1 or overlap_max>PACKET_TOL+1:raise ValueError('programme endpoints not physically covered')
        if (gap_total+overlap_total)>(hi-lo)*.0005+PACKET_TOL:raise ValueError('aggregate packet timing uncertainty outside tolerance')
        out.update({'observed':peak>80,'physicalIntegrity':True,'devicePositionVerified':not qpc_only,
                'continuity':'native QPC + observed QPC + exact PCM offsets' if qpc_only else 'device frames + native QPC',
                'scope':'programme' if window else 'video-capture intersection','channels':2,'hz':RATE,'windowSampleFrames':nused,
                'overlapSeconds':covered/TICKS,'physicalWindowSeconds':nused/RATE,'windowSeconds':(hi-lo)/TICKS,'maxGapQpc100':gap_max,'maxOverlapQpc100':overlap_max,'sumGapQpc100':gap_total,'sumOverlapQpc100':overlap_total,
                'silentFlagWindowFrames':flagsil,'belowThresholdWindowFrames':silent,'aboveThresholdWindowFrames':nused-silent,
                'peakS16':peak,'nonSilent':peak>80,'discontinuitiesInWindow':0,'source':'HWND-owner process-tree WASAPI; threshold crossings do not prove audible events'})
        if peak<=80:out['reason']=f'continuous PCM below signal threshold (peakS16={peak}, required >80)'
        else:out.pop('reason')
        return out
    except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError,wave.Error) as e:return dict(out,reason='unconfirmed scoped PCM: '+str(e)[:130])
