"""One machine's private UE reservations. OS byte-locks are the liveness authority, not a global task scheduler."""
from contextlib import contextmanager
from pathlib import Path
import json,msvcrt,os,re,time
NAMES=('ramMiB','vramMiB','diskMiB')
@contextmanager
def guard(root):
    p=root/'budget-transaction.lock'
    with p.open('a+b') as f:
        if f.seek(0,2)==0:f.write(b'\0');f.flush()
        end=time.monotonic()+5
        while True:
            try:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1);break
            except OSError:
                if time.monotonic()>=end:raise ValueError('local budget ledger busy')
                time.sleep(.025)
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def active(root,skip=None):
    result=[]
    for p in root.glob('claim-*.json'):
        if skip is not None and p==skip:continue
        if not re.fullmatch(r'claim-[0-9a-f]{32}\.json',p.name) or p.resolve()!=p:raise ValueError('unexpected budget evidence')
        with p.open('r+b',buffering=0) as fp:
            try:fp.seek(0);msvcrt.locking(fp.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                fp.seek(1);result.append(json.loads(fp.read()));continue
            fp.seek(0);msvcrt.locking(fp.fileno(),msvcrt.LK_UNLCK,1)
        # No live OS lock: a previous local process exited. The transaction lock excludes a concurrent creator.
        p.unlink()
    return result
def same(a,b,k):
    return k=='ramMiB' or k=='vramMiB' and a['gpu']==b['gpu'] or k=='diskMiB' and a['volume']==b['volume']
def owned_mib(row):
    # Credit only presently attributable occupied capacity, never a drop in machine-wide free.
    # Missing PID/counter or WDDM "N/A": credit zero for that resource, not the entire reservation.
    out={k:0 for k in NAMES}
    if row.get('phase')!='running' or not row.get('pid') or not row.get('birth'):return out
    from win_owner import resident_process
    try:
        with resident_process(row['pid']) as (birth,private_ws):
            if birth!=row['birth']:return out
            out['ramMiB']=private_ws
            import shutil,subprocess
            smi=shutil.which('nvidia-smi')
            if smi:
                try:
                    data=subprocess.check_output([smi,'--query-compute-apps=gpu_uuid,pid,used_gpu_memory','--format=csv,noheader,nounits'],
                        text=True,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
                    cells=[v.split(',') for v in data.splitlines()]
                    amounts=[int(c[2].strip()) for c in cells if len(c)==3 and c[0].strip()==row['gpu'] and c[1].strip()==str(row['pid']) and c[2].strip().isdigit()]
                    if len(amounts)==1:out['vramMiB']=amounts[0]
                except (OSError,subprocess.SubprocessError):pass
    except (ValueError,OSError):return out
    # The files below are uniquely owned by this per-Trip directory. Logical/sparse size is not evidence.
    if row.get('run'):
        import ctypes
        from ctypes import wintypes as W
        run=Path(row['run']);size=0
        if run.is_absolute() and run.name=='Trip-'+row['instance'] and run==run.resolve():
            fn=ctypes.WinDLL('kernel32',use_last_error=True).GetCompressedFileSizeW
            fn.restype=W.DWORD;fn.argtypes=[W.LPCWSTR,ctypes.POINTER(W.DWORD)]
            for n in ('Trip.log','av/samples.mjpg','av/process-pcm.s16'):
                f=run/n
                try:
                    stat=f.stat()
                    if str(stat.st_dev)!=row['volume'] or stat.st_nlink!=1 or f.resolve()!=f:continue
                    hi=W.DWORD();ctypes.set_last_error(0);lo=fn(str(f),ctypes.byref(hi))
                    if lo!=0xffffffff or not ctypes.get_last_error():size+=min(stat.st_size,(hi.value<<32)|lo)
                except OSError:continue
        out['diskMiB']=size//1048576
    return out
def measure(other,own,read_free):
    credits=[owned_mib(row) for row in other]
    free=read_free()
    for k in NAMES:
        # RAM is shared machine-wide; GPUs and storage volumes stay separated. Count each
        # unspent claim once, and never count the part already in the free-space measurement twice.
        pending=sum(max(0,r['reserve'][k]-max(0,c[k])) for r,c in zip(other,credits) if same(r,own,k))
        if own['reserve'][k]+pending>free[k]:
            raise ValueError(f"insufficient shared {k}: free={free[k]}, pending={pending}, new={own['reserve'][k]}")
class Reservation:
    def __init__(self,root,instance,gpu,volume,amount,read_free):
        self.root=Path(root).resolve(strict=True);self.path=self.root/('claim-'+instance+'.json');self.fp=None
        self.row=dict(instance=instance,gpu=gpu,volume=volume,reserve=amount,phase='ready');self.peek=read_free
        if not re.fullmatch('[0-9a-f]{32}',instance) or any(type(amount.get(k))!=int or amount[k]<=0 for k in NAMES):raise ValueError('invalid budget claim')
        with guard(self.root):
            other=active(self.root);measure(other,self.row,self.peek)
            self.fp=self.path.open('x+b',buffering=0)
            try:
                self.fp.write(b'\0');self.fp.seek(0);msvcrt.locking(self.fp.fileno(),msvcrt.LK_NBLCK,1);self._save()
            except BaseException:
                self.fp.close();self.fp=None;self.path.unlink(missing_ok=True);raise
    def _save(self):
        self.fp.seek(1);self.fp.truncate();self.fp.write(json.dumps(self.row,sort_keys=True).encode());self.fp.flush()
    def start(self):
        with guard(self.root):
            if not self.fp or self.row['phase']!='ready':raise ValueError('budget not reserved for startup')
            measure(active(self.root,self.path),self.row,self.peek)
            self.row['phase']='starting';self._save()
    def launch(self,spawn,run):
        # Re-read after fixture setup. Check+spawn and PID/birth registration are one local transaction.
        with guard(self.root):
            if self.row['phase']!='starting':raise ValueError('no starting reservation')
            measure(active(self.root,self.path),self.row,self.peek)
            job=spawn()
            try:
                from win_owner import resident_process
                with resident_process(job.pid) as (birth,_):
                    self.row.update(phase='running',pid=job.pid,birth=birth,run=str(run))
                self._save();return job
            except BaseException:
                job.close();raise
    def launched(self):
        # Used by CPU budget tests with no real process. Such a row earns NO occupancy credit.
        with guard(self.root):
            if self.row['phase']!='starting':raise ValueError('no starting reservation')
            self.row['phase']='running';self._save()
    def close(self):
        if self.fp is None:return
        try:
            with guard(self.root):
                self.fp.close();self.fp=None;self.path.unlink(missing_ok=True)
        finally:
            if self.fp:self.fp.close();self.fp=None
