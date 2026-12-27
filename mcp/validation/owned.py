"""Windows Job containment adapted from the native validation process owner."""
import ctypes
from ctypes import wintypes as W
import os
import subprocess


class Limits(ctypes.Structure):
    _fields_ = [("processTime", ctypes.c_longlong), ("jobTime", ctypes.c_longlong),
                ("flags", W.DWORD), ("minWS", ctypes.c_size_t), ("maxWS", ctypes.c_size_t),
                ("active", W.DWORD), ("affinity", ctypes.c_size_t), ("priority", W.DWORD),
                ("scheduling", W.DWORD), ("io", ctypes.c_ulonglong * 6), ("memory", ctypes.c_size_t * 4)]


class Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_longlong * 4), ("page", W.DWORD), ("total", W.DWORD),
                ("active", W.DWORD), ("ended", W.DWORD)]


class Job:
    """The measured runtime must join our kill-on-close job before its first instruction."""

    def __init__(self, exe, cwd):
        import _winapi as win
        k = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = W.HANDLE
        k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, W.LPVOID, W.DWORD]
        k.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, W.LPVOID, W.DWORD, W.LPVOID]
        k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
        k.ResumeThread.argtypes = [W.HANDLE]
        self.win = win
        self.proc = None
        self.game = None
        self.job = k.CreateJobObjectW(None, None)
        if not self.job:
            raise OSError("job unavailable")
        try:
            limits = Limits(flags=0x2000)
            if not k.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise OSError("process containment unavailable")
            env = {n: os.environ[n] for n in ("SystemRoot", "SystemDrive", "WINDIR") if n in os.environ}
            env.update(TEMP=str(cwd), TMP=str(cwd))
            flags = 0x00000004 | subprocess.CREATE_NO_WINDOW | 0x00000400
            cmd = subprocess.list2cmdline([str(exe), "--nano-validation-v2"])
            self.proc, thread, self.pid, _ = win.CreateProcess(
                str(exe), cmd, None, None, False, flags, env, str(cwd), subprocess.STARTUPINFO())
            try:
                if not k.AssignProcessToJobObject(self.job, self.proc) or k.ResumeThread(thread) == -1:
                    raise OSError("runtime ownership failure")
            except BaseException:
                win.TerminateProcess(self.proc, 1)
                raise
            finally:
                win.CloseHandle(thread)
        except BaseException:
            self.close()
            raise

    def bind_game(self, pid, engine):
        """Retain the actual UE process handle across exit and PID reuse."""
        from pathlib import Path
        if self.game:
            return pid == self.game_pid and self.win.WaitForSingleObject(self.game, 0) == 258
        if type(pid) is not int or not 0 < pid < 2**32 or pid == self.pid:
            return False
        k = self.kernel
        k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        k.OpenProcess.restype = W.HANDLE
        k.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)]
        k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
        self.game = k.OpenProcess(0x101000, False, pid)
        self.game_pid = pid
        member, size = W.BOOL(), W.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        return (self.game and k.IsProcessInJob(self.game, self.job, ctypes.byref(member)) and member.value
                and k.QueryFullProcessImageNameW(self.game, 0, name, ctypes.byref(size))
                and Path(name.value) == Path(engine) and self.win.WaitForSingleObject(self.game, 0) == 258)

    def game_succeeded(self):
        return (self.game and self.win.WaitForSingleObject(self.game, 0) == 0
                and self.win.GetExitCodeProcess(self.game) == 0)

    def poll(self):
        if self.win.WaitForSingleObject(self.proc, 0) == 258:
            return None
        return self.win.GetExitCodeProcess(self.proc)

    def active(self):
        data = Accounting()
        if not self.kernel.QueryInformationJobObject(self.job, 1, ctypes.byref(data), ctypes.sizeof(data), None):
            raise OSError("process accounting unavailable")
        return data.active

    def close(self):
        if self.game:
            self.win.CloseHandle(self.game)
            self.game = None
        if self.job:
            self.win.CloseHandle(self.job)
            self.job = None
        if self.proc:
            self.win.WaitForSingleObject(self.proc, 5000)
            self.win.CloseHandle(self.proc)
            self.proc = None
