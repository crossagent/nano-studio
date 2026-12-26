"""Local resident editor. Requests flow over inherited pipes, not an HTTP script bridge."""
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading


class Blender:
    def __init__(self, executable: Path, root: Path):
        self.directory = tempfile.TemporaryDirectory(dir=root)
        self.root = Path(self.directory.name)
        self.replies = queue.Queue()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE",
                                           "COMSPEC", "PROGRAMFILES", "PROGRAMDATA") if k in os.environ}
        env.update({key: str(self.root) for key in (
            "TMP", "TEMP", "TMPDIR", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
            "BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_EXTENSIONS")})
        env.update(CUDA_VISIBLE_DEVICES="-1", OMP_NUM_THREADS="1")
        script = Path(__file__).resolve().with_name("blender_worker.py")
        try:
            self.process = subprocess.Popen(
                [str(executable), "--background", "--factory-startup", "--disable-autoexec",
                 "--offline-mode", "--threads", "1", "--python-exit-code", "1",
                 "--python", str(script), "--", str(self.root)],
                cwd=self.root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            self.directory.cleanup()
            raise ValueError("Blender unavailable") from None
        threading.Thread(target=self._consume, daemon=True).start()

    def _consume(self):
        try:
            for line in self.process.stdout:
                if line.startswith(b"STUDIO_REPLY "):
                    self.replies.put(json.loads(line.split(b" ", 1)[1]))
        finally:
            self.replies.put(None)

    def request(self, kind: str, **params):
        try:
            self.process.stdin.write((json.dumps(dict(kind=kind, **params)) + "\n").encode())
            self.process.stdin.flush()
            reply = self.replies.get(timeout=90)
        except (OSError, queue.Empty):
            reply = None
        if not reply:
            # A late reply may never be consumed as the next command's result.
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            raise ValueError("Blender connection lost; discard this lease and reopen a saved version")
        if reply.get("error"):
            raise ValueError(f"Blender {kind} failed; use an independent, self-contained scene")
        return reply

    def reset(self, source: bytes | None):
        for path in ("input.blend", "out.obj", "out.blend"):
            (self.root / path).unlink(missing_ok=True)
        if source is not None:
            (self.root / "input.blend").write_bytes(source)
        self.request("reset")

    def serialize(self, kind: str) -> bytes:
        path = self.root / ("out.obj" if kind == "export" else "out.blend")
        path.unlink(missing_ok=True)
        self.request(kind)
        return path.read_bytes()

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()
        self.directory.cleanup()
