"""Read only the signed local ClockScoped process/HWND protocol. No alternative capture API."""
import ctypes,sys,struct,os,hashlib,json,time,subprocess,re,statistics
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

def run(binary,pid,secs,out,allow_exit=False):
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
            count=0;times=[];vis=0;off=0
            with (out/'samples.mjpg').open('xb') as frames,(out/'delivered-video.csv').open('x',encoding='ascii') as ix:
                ix.write('source_qpc100,byte_offset,length\n')
                while True:
                    t,=struct.unpack('<q',exact(p.stdout,8))
                    if t<0:end=-t;break
                    if times and t<=times[-1]:raise ValueError('nonmonotonic scoped PTS')
                    raw=exact(p.stdout,w*h*4);a=np.frombuffer(raw,dtype=np.uint8).reshape((h,w,4))
                    sig=a[::24,::24,:3];vis+=int(float(sig.std())>5 and int(sig.max())>24)
                    ok,jpg=cv2.imencode('.jpg',a,[cv2.IMWRITE_JPEG_QUALITY,93])
                    if not ok:raise RuntimeError('frame encode')
                    b=jpg.tobytes();frames.write(b);ix.write(f'{t},{off},{len(b)}\n');off+=len(b);count+=1;times.append(t)
            rc=p.wait(12)
            if rc or count<2 or end<times[-1] or not vis:raise RuntimeError('invalid game capture or every frame black')
            import csv
            native=(out/'native-clock.txt').read_text('utf-8-sig'); source=list(csv.DictReader((out/'source-video.csv').open(encoding='utf-8-sig')))
            if not native.strip() or not source or not {'hns','observed_qpc100','emitted','reason'}<=set(source[0]):raise RuntimeError('native clock or video index absent')
            actual=[int(x['hns']) for x in source if str(x['emitted']).lower() in ('1','true')]
            if actual!=times:raise RuntimeError('clock-scoped native video index differs from delivered QPCs')
            span=(times[-1]-times[0])/1e7
            if span<=0 or (count-1)/span<8 or max(b-a for a,b in zip(times,times[1:]))>2e7:raise RuntimeError('scoped capture cadence insufficient')
            item={'source':'HWND-only WGC + target-process tree WASAPI loopback','pid':pid,'hwnd':hw,'encoderPID':p.pid,'recorderSHA256':EXPECTED,'reportedDuration':reported,'requestedSeconds':secs,'qpcOrigin100':origin,'qpcEnd100':end,'firstVideoQpc100':times[0],'lastVideoQpc100':times[-1],'frames':count,'nonBlackFrames':vis,'width':w,'height':h,'spanSeconds':span}
            if allow_exit and end<origin+secs*10000000:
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
