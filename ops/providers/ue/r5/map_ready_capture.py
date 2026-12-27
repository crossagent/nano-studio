"""One visible UE instance. Wait for the actual map and receive a genuine scoped render before the preview take."""
from pathlib import Path
import ctypes,json,re,sys,time
from ctypes import wintypes as W
from scoped_capture import run,window_for,clock_anchor
TARGET={'preview':'/CausalStageLobby/Environment/L_Lobby','gold':'/CausalStageGoldHeist/L_GoldHeist','glass':'/CausalStageGlassBridge/Environment/L_GlassBridge'}
def wait_map(run_dir,kind,pid,until,target=None):
    log=run_dir/'Trip.log';wanted=target or TARGET[kind];position=0;carry='';seen_map=seen_bound=False;hw=None;stable=None;saw_load_start=False
    while time.monotonic()<until:
        try:
            with log.open('rb') as f:f.seek(position);b=f.read(2*1024*1024);position=f.tell()
            if b:
                whole=carry+b.decode('utf-8',errors='replace');arr=whole.split('\n');carry=arr.pop()
                for line in arr:
                    if 'Fatal error:' in line or 'LogExit: Exiting.' in line:raise RuntimeError('original game exited before native map readiness')
                    if 'LogLoad: LoadMap:' in line:
                        path=line.split('LogLoad: LoadMap:',1)[1].strip().split('?',1)[0].split()[0]
                        if path!=wanted and (saw_load_start or seen_map):raise RuntimeError('target scene changed before capture readiness')
                        if path==wanted:
                            if saw_load_start or seen_map:raise RuntimeError('second load before capture readiness')
                            saw_load_start=True
                    if (saw_load_start or seen_map) and 'LogWorld: Bringing World ' in line and not re.search(r'LogWorld: Bringing World '+re.escape(wanted)+r'\.',line):raise RuntimeError('foreign world before capture readiness')
                    if re.search(r'UEngine::LoadMap Load map complete '+re.escape(wanted)+r'(?:\s|$)',line) or re.search(r'Took [0-9.]+ seconds to LoadMap\('+re.escape(wanted)+r'\)',line):seen_map=True
                    if 'LOBBY_LOUNGE_READY' in line and re.search(r'\bbodies=[1-9]\d*',line):seen_bound=True
        except (FileNotFoundError,PermissionError):pass
        now=time.monotonic()
        current=window_for(pid)
        if not current:hw=stable=None
        elif hw!=current:hw=current;stable=now
        if seen_map and hw and stable is not None and now-stable>=.75 and (kind!='preview' or seen_bound):
            return dict(pid=pid,hwnd=hw,map=wanted,originalLoadComplete=True,observedLoadBegin=saw_load_start,registeredBodiesSeen=seen_bound,qpcAnchor=clock_anchor())
        time.sleep(.12)
    raise RuntimeError('map/registered-body/owned-window readiness timed out (not a ready capture)')
def close_owned(hwnd,pid):
    usr=ctypes.WinDLL('user32',use_last_error=True)
    usr.GetWindowThreadProcessId.argtypes=[W.HWND,ctypes.POINTER(W.DWORD)]
    owner=W.DWORD()
    if not usr.GetWindowThreadProcessId(hwnd,ctypes.byref(owner)) or owner.value!=pid:raise RuntimeError('no longer the authorized UE HWND')
    usr.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];usr.PostMessageW.restype=W.BOOL
    if not usr.PostMessageW(hwnd,0x0010,0,0):raise RuntimeError('normal close of owned preview was refused')
def main(binary,pid,secs,root,kind,limit,target=None,scope=None):
    if kind=='native':
        if not target or scope not in ('window','round'):raise ValueError('missing ordinary entry')
    elif kind not in TARGET or target:raise ValueError('invalid native readiness registration')
    if not 15<=limit<=250:raise ValueError('invalid readiness limit')
    until=time.monotonic()+limit
    instance=root.name.removeprefix('Trip-')
    if kind=='native':
        # Keep the first visible frames, even if play starts during map initialization.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as worker:
            while not (hw:=window_for(pid)):
                if time.monotonic()>=until:raise RuntimeError('no visible native viewport')
                time.sleep(.12)
            armed=dict(instance=instance,pid=pid,hwnd=hw,map=target,qpcAnchor=clock_anchor())
            (root/'capture-armed.json').write_text(json.dumps(armed,indent=2),'utf8')
            native={}
            recording=worker.submit(run,binary,pid,secs,root/'av',native=native)
            ready=wait_map(root,kind,pid,until,target)
            if hw!=ready['hwnd']:raise RuntimeError('native viewport changed during load')
            ready['instance']=instance
            (root/'map-ready.json').write_text(json.dumps(ready,indent=2),'utf8')
            native['mapReady']=ready
            recording.result()
        probe=json.loads((root/'av/origin.json').read_bytes())
        if probe['hwnd']!=hw or probe['pid']!=pid:raise RuntimeError('foreign native capture')
        if probe['qpcEnd100']==probe['qpcOrigin100']+secs*10000000:close_owned(hw,pid)
        return
    receipt=wait_map(root,kind,pid,until);receipt['instance']=instance
    (root/'map-ready.json').write_text(json.dumps(receipt,indent=2),'utf8')
    if kind=='preview':
        # A separate 5-second device-guaranteed WGC/WASAPI probe is retained; never conceal warm-up or call it the 20s take.
        warm=root/'native-preroll';run(binary,pid,5,warm)
        check=json.loads((warm/'origin.json').read_bytes())
        if check['pid']!=pid or check['hwnd']!=receipt['hwnd'] or check['nonBlackFrames']<2 or check['spanSeconds']<.5:raise RuntimeError('first original rendered viewport was not established')
        receipt['preroll']=dict(frames=check['frames'],nonBlackFrames=check['nonBlackFrames'],spanSeconds=check['spanSeconds'])
    if window_for(pid)!=receipt['hwnd']:raise RuntimeError('actual viewport changed before the take')
    (root/'capture-armed.json').write_text(json.dumps(receipt,indent=2),'utf8')
    run(binary,pid,secs,root/'av')
    if kind=='preview':
        probe=json.loads((root/'av/origin.json').read_bytes())
        if probe['hwnd']!=receipt['hwnd'] or probe['pid']!=pid:raise RuntimeError('foreign preview capture')
        close_owned(receipt['hwnd'],pid)
if __name__=='__main__':
    binary,pid,secs,root,kind,limit,*extra=sys.argv[1:];p=Path(root)
    try:main(Path(binary),int(pid),int(secs),p,kind,int(limit),*extra)
    except Exception as exc:
        (p/'capture-gate-error.txt').write_text(type(exc).__name__+': '+str(exc)[:300],'utf8');sys.exit(2)
