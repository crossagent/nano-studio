"""One visible UE instance. Wait for the actual map and record the owned window."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import ctypes, json, re, sys, time
from ctypes import wintypes as W
from scoped_capture import run, window_for, clock_anchor


def wait_map(run_dir, pid, until, target):
    log = run_dir / 'Trip.log'
    position = 0
    carry = ''
    seen_map = False
    hw = None
    stable = None
    saw_load_start = False
    while time.monotonic() < until:
        try:
            with log.open('rb') as f:
                f.seek(position)
                b = f.read(2 * 1024 * 1024)
                position = f.tell()
            if b:
                whole = carry + b.decode('utf-8', errors='replace')
                arr = whole.split('\n')
                carry = arr.pop()
                for line in arr:
                    if 'Fatal error:' in line or 'LogExit: Exiting.' in line:
                        raise RuntimeError('UE exited before map readiness')
                    if 'LogLoad: LoadMap:' in line:
                        path = line.split('LogLoad: LoadMap:', 1)[1].strip().split('?', 1)[0].split()[0]
                        if path != target and (saw_load_start or seen_map):
                            raise RuntimeError('target scene changed before capture readiness')
                        if path == target:
                            if saw_load_start or seen_map:
                                raise RuntimeError('second load before capture readiness')
                            saw_load_start = True
                    if (saw_load_start or seen_map) and 'LogWorld: Bringing World ' in line and not re.search(
                            r'LogWorld: Bringing World ' + re.escape(target) + r'\.', line):
                        raise RuntimeError('foreign world before capture readiness')
                    if (re.search(r'UEngine::LoadMap Load map complete ' + re.escape(target) + r'(?:\s|$)', line)
                            or re.search(r'Took [0-9.]+ seconds to LoadMap\(' + re.escape(target) + r'\)', line)):
                        seen_map = True
        except (FileNotFoundError, PermissionError):
            pass
        now = time.monotonic()
        current = window_for(pid)
        if not current:
            hw = stable = None
        elif hw != current:
            hw = current
            stable = now
        if seen_map and hw and stable is not None and now - stable >= .75:
            return dict(pid=pid, hwnd=hw, map=target, originalLoadComplete=True,
                        observedLoadBegin=saw_load_start, qpcAnchor=clock_anchor())
        time.sleep(.12)
    raise RuntimeError('map/owned-window readiness timed out')


def close_owned(hwnd, pid):
    usr = ctypes.WinDLL('user32', use_last_error=True)
    usr.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
    owner = W.DWORD()
    if not usr.GetWindowThreadProcessId(hwnd, ctypes.byref(owner)) or owner.value != pid:
        raise RuntimeError('no longer the authorized UE HWND')
    usr.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    usr.PostMessageW.restype = W.BOOL
    if not usr.PostMessageW(hwnd, 0x0010, 0, 0):
        raise RuntimeError('normal close of owned window was refused')


def main(binary, pid, secs, root, target, limit):
    if not target:
        raise ValueError('missing target map')
    if not 15 <= limit <= 250:
        raise ValueError('invalid readiness limit')
    until = time.monotonic() + limit
    instance = root.name.removeprefix('Trip-')
    with ThreadPoolExecutor(max_workers=1) as worker:
        while not (hw := window_for(pid)):
            if time.monotonic() >= until:
                raise RuntimeError('no visible native viewport')
            time.sleep(.12)
        armed = dict(instance=instance, pid=pid, hwnd=hw, map=target, qpcAnchor=clock_anchor())
        (root / 'capture-armed.json').write_text(json.dumps(armed, indent=2), 'utf8')
        native = {}
        recording = worker.submit(run, binary, pid, secs, root / 'av', native=native)
        ready = wait_map(root, pid, until, target)
        if hw != ready['hwnd']:
            raise RuntimeError('native viewport changed during load')
        ready['instance'] = instance
        (root / 'map-ready.json').write_text(json.dumps(ready, indent=2), 'utf8')
        native['mapReady'] = ready
        recording.result()
    probe = json.loads((root / 'av/origin.json').read_bytes())
    if probe['hwnd'] != hw or probe['pid'] != pid:
        raise RuntimeError('foreign native capture')
    if probe['qpcEnd100'] == probe['qpcOrigin100'] + secs * 10000000:
        close_owned(hw, pid)


if __name__ == '__main__':
    binary, pid, secs, root, target, limit = sys.argv[1:7]
    p = Path(root)
    try:
        main(Path(binary), int(pid), int(secs), p, target, int(limit))
    except Exception as exc:
        (p / 'capture-gate-error.txt').write_text(type(exc).__name__ + ': ' + str(exc)[:300], 'utf8')
        sys.exit(2)
