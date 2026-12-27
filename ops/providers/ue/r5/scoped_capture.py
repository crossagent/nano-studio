"""Read only the signed local ClockScoped process/HWND protocol. No alternative capture API."""
import csv,ctypes,sys,struct,hashlib,json,time,subprocess
from bisect import bisect_left,bisect_right
from pathlib import Path
from ctypes import wintypes as W
EXPECTED='854bee724d76db48c61ded2c5b379f6c59661dbed560dabb7f970131f8835f00'

def valid_seconds(value,kind=None):
    return type(value)==int and 5<=value<=(45 if kind=='preview' else 600)
def clock_anchor():
    k=ctypes.WinDLL('kernel32',use_last_error=True);a=ctypes.c_longlong();b=ctypes.c_longlong();hz=ctypes.c_longlong()
    if not k.QueryPerformanceFrequency(ctypes.byref(hz)) or not k.QueryPerformanceCounter(ctypes.byref(a)):raise RuntimeError('missing performance clock')
    utc=time.time_ns()/1e9
    if not k.QueryPerformanceCounter(ctypes.byref(b)) or hz.value<1:raise RuntimeError('invalid performance clock')
    return round((a.value+b.value)*5e6/hz.value),utc,round((b.value-a.value)*1e7/hz.value)

def window_for(pid):
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.IsWindowVisible.argtypes=[W.HWND];user.IsWindowVisible.restype=W.BOOL
    user.GetWindowThreadProcessId.argtypes=[W.HWND,ctypes.POINTER(W.DWORD)]
    user.GetClientRect.argtypes=[W.HWND,ctypes.POINTER(W.RECT)]
    cbtype=ctypes.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM);rows=[]
    def cb(w,_):
        owner=W.DWORD();rect=W.RECT()
        user.GetWindowThreadProcessId(w,ctypes.byref(owner))
        if owner.value==pid and user.IsWindowVisible(w) and user.GetClientRect(w,ctypes.byref(rect)) and rect.right>=1200 and rect.bottom>=680:rows.append((rect.right*rect.bottom,int(w)))
        return True
    callback=cbtype(cb);user.EnumWindows.argtypes=[cbtype,W.LPARAM];user.EnumWindows(callback,0)
    return max(rows)[1] if rows else None

def exact(stream,n):
    data=bytearray()
    while len(data)<n:
        piece=stream.read(n-len(data))
        if not piece:raise ValueError('scoped recorder ended before expected bytes')
        data.extend(piece)
    return data

TICKS=10_000_000

def cadence(pts):
    if len(pts)<2 or pts[-1]<=pts[0] or (len(pts)-1)*TICKS < 8*(pts[-1]-pts[0]):
        raise ValueError('scoped capture below 8 fps')
    gap=max(b-a for a,b in zip(pts,pts[1:]))
    if gap>2*TICKS:raise ValueError('scoped capture gap exceeds 2 seconds')
    return gap

def signal_ready(root,ready,pts,visible):
    """Publish the first stable live prefix. Never restart the clock after a stall."""
    i=bisect_left(pts,ready['qpcAnchor'][0])
    if i==len(pts) or pts[-1]-pts[i]<TICKS or (len(pts)-1-i)*TICKS<8*(pts[-1]-pts[i]):return False
    if sum(visible[i:])<2:return False
    cadence(pts[i:])
    anchor=clock_anchor()
    if not 0<=anchor[0]-pts[-1]<=2*TICKS:return False
    gate={k:ready[k] for k in ('instance','pid','hwnd','map')}
    gate.update(firstQpc100=pts[i],confirmedQpc100=pts[-1],qpcAnchor=anchor)
    tmp=root/'capture-ready.tmp'
    tmp.write_text(json.dumps(gate,indent=2),'utf8')
    tmp.rename(root/'capture-ready.json')
    return True

def native_window(root,pic,entry,programme=None):
    """Recheck the whole native frame ledger and the fixed post-map interval, without editing either."""
    av=root/'av'
    with (av/'source-video.csv').open(encoding='utf-8-sig') as f:
        pts=[int(r['hns']) for r in csv.DictReader(f) if r['emitted'].lower() in ('1','true')]
    with (av/'delivered-video.csv').open(encoding='utf-8-sig') as f:
        delivered=list(csv.DictReader(f))
    if (len(pts)!=pic['frames'] or len(pts)<2 or pts!=[int(r['source_qpc100']) for r in delivered]
        or any(b<=a for a,b in zip(pts,pts[1:]))
        or (pts[0],pts[-1])!=(pic['firstVideoQpc100'],pic['lastVideoQpc100'])):
        raise ValueError('inconsistent native frame clocks')
    visible=[int(r['non_black']) for r in delivered]
    if sum(visible)!=pic['nonBlackFrames'] or not set(visible)<={0,1}:
        raise ValueError('inconsistent native frame visibility')
    ready=json.loads((root/'map-ready.json').read_bytes())
    i=bisect_left(pts,ready['qpcAnchor'][0])
    gap=cadence(pts[i:])
    if not 0<=pic['qpcEnd100']-pts[-1]<=2*TICKS:raise ValueError('missing final native frames')
    if not (root/'capture-ready.json').is_file():raise ValueError('no stable live capture before interaction')
    gate=json.loads((root/'capture-ready.json').read_bytes())
    start=gate['qpcAnchor'][0]
    j=bisect_left(pts,gate['confirmedQpc100'])
    if (any(gate[k]!=ready[k] for k in ('instance','pid','hwnd','map'))
        or gate['pid']!=pic['pid'] or gate['hwnd']!=pic['hwnd']
        or gate['firstQpc100']!=pts[i] or j>=len(pts) or pts[j]!=gate['confirmedQpc100']
        or not pts[i]+TICKS<=pts[j]<=start<pts[-1] or start-pts[j]>2*TICKS or sum(visible[i:j+1])<2):
        raise ValueError('invalid native capture readiness')
    cadence(pts[i:j+1])
    minimum=max(30 if entry['scope']=='window' else 1,entry['minSeconds'])
    if pts[-1]-start<minimum*TICKS:raise ValueError('insufficient stable native capture span')
    lo,hi=programme if programme is not None else (start,pts[-1])
    if not start<=lo<hi<=pts[-1]:raise ValueError('programme outside stable native capture')
    # Include the two frames bracketing the actual events. A fast intro cannot mask slow play.
    a,b=bisect_right(pts,lo)-1,bisect_left(pts,hi)+1
    cadence(pts[a:b])
    if sum(visible[a:b])<2:raise ValueError('no visible native programme')
    return dict(mapReadyQpc100=ready['qpcAnchor'][0],firstQpc100=pts[i],readyQpc100=start,
                lastQpc100=pts[-1],prerollFrames=i,frames=len(pts)-i,maxGapQpc100=gap,
                fps=(len(pts)-i-1)*TICKS/(pts[-1]-pts[i]),availableSeconds=(pts[-1]-start)/TICKS)

def run(binary,pid,secs,out,native=None):
    import cv2,numpy as np
    if not valid_seconds(secs):raise ValueError('invalid recording duration')
    if hashlib.sha256(binary.read_bytes()).hexdigest()!=EXPECTED:raise RuntimeError('unexpected ClockScoped build')
    out.mkdir(exist_ok=False)
    begin_clock=clock_anchor()
    until=time.monotonic()+95;hw=None
    while not hw and time.monotonic()<until:
        hw=window_for(pid)
        if not hw:time.sleep(.12)
    if not hw:raise RuntimeError('no visible scoped UE window')
    # Do not activate, manipulate or capture the desktop. Native recorder opens only this exact process and window.
    with (out/'recorder.stderr').open('xb') as err:
        p=subprocess.Popen([str(binary),str(pid),str(hw),str(secs),str(out),'0'],stdout=subprocess.PIPE,stderr=err,stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            w,h,origin,reported=struct.unpack('<4q',exact(p.stdout,32))
            if not (1250<=w<=1320 and 700<=h<=780 and origin>0 and reported==secs):raise RuntimeError('unexpected scoped header or window size')
            count=0;times=[];visible=[];off=0;watch_ready=native is not None
            with (out/'samples.mjpg').open('xb') as frames,(out/'delivered-video.csv').open('x',encoding='ascii') as ix:
                ix.write('source_qpc100,byte_offset,length'+(',non_black' if native is not None else '')+'\n')
                while True:
                    t,=struct.unpack('<q',exact(p.stdout,8))
                    if t<0:end=-t;break
                    if times and t<=times[-1]:raise ValueError('nonmonotonic scoped PTS')
                    raw=exact(p.stdout,w*h*4);a=np.frombuffer(raw,dtype=np.uint8).reshape((h,w,4))
                    sig=a[::24,::24,:3];visible.append(int(float(sig.std())>5 and int(sig.max())>24))
                    ok,jpg=cv2.imencode('.jpg',a,[cv2.IMWRITE_JPEG_QUALITY,93])
                    if not ok:raise RuntimeError('frame encode')
                    b=jpg.tobytes();frames.write(b)
                    flag=f',{visible[-1]}' if native is not None else ''
                    ix.write(f'{t},{off},{len(b)}{flag}\n');off+=len(b);count+=1;times.append(t)
                    if watch_ready and native:
                        ready=native['mapReady']
                        if ready['hwnd']!=hw or ready['pid']!=pid:raise RuntimeError('foreign native viewport')
                        try:watch_ready=not signal_ready(out.parent,ready,times,visible)
                        except ValueError:watch_ready=False  # permanent gap, keep recording for the failure report
            rc=p.wait(12)
            # ClockScoped emits its video trailer before joining the loopback thread.
            # A successful wait on this exact child gives a separate upper bound on receipts.
            exited=clock_anchor()[0]
            vis=sum(visible)
            if rc or count<2 or end<times[-1] or not vis:raise RuntimeError('invalid game capture or every frame black')
            clock_text=(out/'native-clock.txt').read_text('utf-8-sig')
            with (out/'source-video.csv').open(encoding='utf-8-sig') as f:source=list(csv.DictReader(f))
            if not clock_text.strip() or not source or not {'hns','observed_qpc100','emitted','reason'}<=set(source[0]):raise RuntimeError('native clock or video index absent')
            actual=[int(x['hns']) for x in source if str(x['emitted']).lower() in ('1','true')]
            if actual!=times:raise RuntimeError('clock-scoped native video index differs from delivered QPCs')
            span=(times[-1]-times[0])/1e7
            if native is None:cadence(times)
            item={'source':'HWND-only WGC + target-process tree WASAPI loopback','pid':pid,'hwnd':hw,'encoderPID':p.pid,'recorderSHA256':EXPECTED,'reportedDuration':reported,'requestedSeconds':secs,'qpcOrigin100':origin,'qpcEnd100':end,'firstVideoQpc100':times[0],'lastVideoQpc100':times[-1],'frames':count,'nonBlackFrames':vis,'width':w,'height':h,'spanSeconds':span}
            item.update(recorderExitQpc100=exited,audioPacketsSHA256=hashlib.sha256((out/'audio-packets.csv').read_bytes()).hexdigest())
            if native is not None and end<origin+secs*10000000:
                item['qpcLimit100']=origin+secs*10000000  # ClockScoped header is planned, stream trailer is actual.
            with (out/'qpc-utc.csv').open('x',encoding='ascii',newline='') as clock:
                writer=csv.writer(clock);writer.writerow(('qpc_hns','utc_epoch_s','qpc_measurement_span_hns'));writer.writerow(begin_clock);writer.writerow(clock_anchor())
            (out/'origin.json').write_text(json.dumps(item,indent=2),'utf8')
        finally:
            if p.poll() is None:p.terminate();p.wait(8)

if __name__=='__main__':
    try:run(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4]))
    except Exception as exc:
        p=Path(sys.argv[4]);p.mkdir(exist_ok=True)
        (p/'capture-error.txt').write_text(type(exc).__name__+': '+str(exc)[:400],'utf8')
        sys.exit(2)
