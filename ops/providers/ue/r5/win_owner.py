"""Windows-only resource ownership. A child cannot execute before membership in its lease's job."""
import contextlib,ctypes,os,subprocess,sys
from pathlib import Path
from ctypes import wintypes as W

def process_info(pid, live=False):
    # Query only the selected PID. Never export a service command line or environment.
    ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    script="$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; $p=Get-Process -Id "+str(int(pid))+";"
    if live:
        script+=r"""$cmd=(Get-CimInstance Win32_Process -Filter ("ProcessId="+$p.Id)).CommandLine
        if ($cmd -notmatch '^\s*(?:"[^"]*python\.exe"|\S*python\.exe)\s+(?:-[BuEs]\s+)*-m\s+causal_stage_runtime\.application\.main\s') {exit 2}
        $p.Path"""
    else:
        script+="$p.Modules | ForEach-Object { $_.FileName }"
    data=subprocess.check_output([str(ps),'-NoProfile','-NonInteractive','-Command',script],
             stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=12,creationflags=subprocess.CREATE_NO_WINDOW)
    return data.decode('utf-8-sig').splitlines()

def _win():
    if os.name!='nt':raise RuntimeError('Windows UE workspace required')
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    for n,r,a in [('CreateMutexW',W.HANDLE,[W.LPVOID,W.BOOL,W.LPCWSTR]),('CloseHandle',W.BOOL,[W.HANDLE]),
                  ('CreateJobObjectW',W.HANDLE,[W.LPVOID,W.LPCWSTR]),('SetInformationJobObject',W.BOOL,[W.HANDLE,ctypes.c_int,W.LPVOID,W.DWORD]),
                  ('AssignProcessToJobObject',W.BOOL,[W.HANDLE,W.HANDLE]),('ResumeThread',W.DWORD,[W.HANDLE]),('TerminateJobObject',W.BOOL,[W.HANDLE,W.UINT]),
                  ('GlobalMemoryStatusEx',W.BOOL,[W.LPVOID])]:
        f=getattr(k,n);f.restype=r;f.argtypes=a
    return k

def ram_mib():
    class M(ctypes.Structure):
        _fields_=[('length',W.DWORD),('load',W.DWORD)]+[(a,ctypes.c_ulonglong) for a in ('total','avail','tp','ap','tv','av','ext')]
    a=M();a.length=ctypes.sizeof(a)
    if not _win().GlobalMemoryStatusEx(ctypes.byref(a)):raise OSError('RAM telemetry unavailable')
    return a.avail//1048576

@contextlib.contextmanager
def lease(name):
    k=_win();ctypes.set_last_error(0);h=k.CreateMutexW(None,False,'Local\\NanoUEValidation-'+name);err=ctypes.get_last_error()
    if not h:raise OSError('OS lease unavailable')
    try:
        if err==183:raise RuntimeError('resource already leased: '+name)
        yield
    finally:k.CloseHandle(h)

class Job:
    def __init__(self,argv,cwd,env):
        import _winapi as w
        self.w=w;self.k=k=_win();self.proc=None;self.job=k.CreateJobObjectW(None,None)
        if not self.job:raise OSError('could not create process job')
        class Basic(ctypes.Structure):
            _fields_=[('perProcess',ctypes.c_longlong),('perJob',ctypes.c_longlong),('flags',W.DWORD),('minWS',ctypes.c_size_t),('maxWS',ctypes.c_size_t),('active',W.DWORD),('affinity',ctypes.c_size_t),('priority',W.DWORD),('sched',W.DWORD)]
        class IO(ctypes.Structure):_fields_=[(v,ctypes.c_ulonglong) for v in ('reads','writes','other','rb','wb','ob')]
        class Ex(ctypes.Structure):_fields_=[('base',Basic),('io',IO)]+[(x,ctypes.c_size_t) for x in ('pl','jl','peakp','peakj')]
        b=Ex();b.base.flags=0x2000  # KILL_ON_JOB_CLOSE
        try:
            if not k.SetInformationJobObject(self.job,9,ctypes.byref(b),ctypes.sizeof(b)):raise OSError('cannot protect process tree')
            p,t,self.pid,_=w.CreateProcess(str(argv[0]),subprocess.list2cmdline(list(map(str,argv))),None,None,False,0x00000004|subprocess.CREATE_NO_WINDOW|0x00000400,env,str(cwd),subprocess.STARTUPINFO())
            self.proc=p
            try:
                if not k.AssignProcessToJobObject(self.job,p):raise OSError('job containment refused')
                if k.ResumeThread(t)==0xffffffff:raise OSError('could not resume protected process')
            except BaseException:
                w.TerminateProcess(p,1);w.WaitForSingleObject(p,5000);raise
            finally:w.CloseHandle(t)
        except BaseException:
            self.close();raise
    def poll(self):
        if self.w.WaitForSingleObject(self.proc,0)==258:return None
        return self.w.GetExitCodeProcess(self.proc)
    def active(self):
        class Accounting(ctypes.Structure):
            _fields_=[(n,ctypes.c_longlong) for n in ('u','k','pu','pk')]+[(n,W.DWORD) for n in ('page','total','active','ended')]
        f=self.k.QueryInformationJobObject;f.argtypes=[W.HANDLE,ctypes.c_int,W.LPVOID,W.DWORD,W.LPVOID];f.restype=W.BOOL
        a=Accounting()
        if not f(self.job,1,ctypes.byref(a),ctypes.sizeof(a),None):raise OSError('cannot account child job')
        return a.active
    def owns(self,pid):
        k=self.k;k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];k.OpenProcess.restype=W.HANDLE
        h=k.OpenProcess(0x1000,False,pid)
        if not h:return False
        try:
            v=W.BOOL();f=k.IsProcessInJob;f.argtypes=[W.HANDLE,W.HANDLE,ctypes.POINTER(W.BOOL)];f.restype=W.BOOL
            return bool(f(h,self.job,ctypes.byref(v)) and v.value)
        finally:k.CloseHandle(h)
    def close(self):
        if getattr(self,'job',None):
            self.k.CloseHandle(self.job);self.job=None
        if self.proc is not None:
            self.w.WaitForSingleObject(self.proc,5000);self.w.CloseHandle(self.proc);self.proc=None


@contextlib.contextmanager
def resident_process(pid):
    # Windows process statistics, not process memory contents. Keep the handle for the
    # whole measurement so that a recycled PID cannot earn another instance's credit.
    k=_win();k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];k.OpenProcess.restype=W.HANDLE
    k.GetProcessTimes.argtypes=[W.HANDLE,*([ctypes.POINTER(W.FILETIME)]*4)]
    k.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD];k.WaitForSingleObject.restype=W.DWORD
    h=k.OpenProcess(0x100000|0x1000,False,int(pid)) # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not h:raise ValueError('cannot identify local UE PID')
    try:
        ts=[W.FILETIME() for _ in range(4)]
        if k.WaitForSingleObject(h,0)!=258 or not k.GetProcessTimes(h,*[ctypes.byref(x) for x in ts]):
            raise ValueError('local UE PID is not live')
        # PROCESS_MEMORY_COUNTERS_EX2. Do not use commit/private bytes, peak use or shared working set.
        class Mem(ctypes.Structure):
            _fields_=[('cb',W.DWORD),('faults',W.DWORD)]+[(n,ctypes.c_size_t) for n in
                ('peakWS','ws','peakPaged','paged','peakNonPaged','nonPaged','pagefile','peakPagefile','privateCommit','privateWS','sharedCommit')]
        m=Mem();m.cb=ctypes.sizeof(m);used=0
        f=k.K32GetProcessMemoryInfo;f.argtypes=[W.HANDLE,ctypes.c_void_p,W.DWORD];f.restype=W.BOOL
        if f(h,ctypes.byref(m),m.cb):used=m.privateWS//1048576
        yield ((ts[0].dwHighDateTime<<32)|ts[0].dwLowDateTime),used
    finally:k.CloseHandle(h)
