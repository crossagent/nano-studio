"""Local one-shot UE validation. No shell, tool-selected executable or evidence import."""
import os
from pathlib import Path
import shutil
import socket
import threading
import time

from delivery import local
from spatial.repository import validate_file_id
from validation.evidence import canonical, digest, read, require, verify
from validation.owned import Job


class NativeRun:
    def __init__(self, stage, request, instance, repositories, evidence):
        self.stage, self.request, self.instance = stage, request, instance
        self.inputs = repositories
        self.work, self.root, self.recording = map(local, (stage.workRoot, stage.validationRoot,
                                                          stage.recordingRoot))
        spaces = [self.work, self.root, self.recording, evidence]
        self.protected = [*spaces, *(repo.root for repo in repositories.values())]
        for i, space in enumerate(spaces):
            for other in [*spaces[:i], *(r.root for r in repositories.values())]:
                require(not (space.is_relative_to(other) or other.is_relative_to(space)),
                        "Edit, validation, recording, evidence and content roots must be separate")
        self.root /= instance
        self.recording /= instance
        self.job = self.timer = self.proof = None
        self.guard = threading.Lock()
        self.expired = False
        self.started = False

    def preflight(self):
        try:
            return self._pins()
        except (TypeError, KeyError, AttributeError, OSError):
            raise ValueError("missing native tools or malformed release pin") from None

    def _pins(self):
        s = self.stage
        pins = [s.stageEntry, s.manifest, s.pin, s.engine, s.recorder]
        if s.runtime:
            rt = s.runtime
            require(Path(rt.python.path).name.lower() == "python.exe"
                    and Path(rt.script.path).suffix == ".py" and Path(rt.profile.path).suffix == ".json",
                    "expected pinned Python, driver and local profile")
            pins.extend((rt.python, rt.script, rt.profile))
        for pin in pins:
            path = local(pin.path)
            require(not any(path.is_relative_to(root) for root in self.protected),
                    "native tools must be outside workspaces and content repositories")
            require(path == Path(pin.path) and digest(path) == pin.sha256, "native tool or release pin drift")
        require(Path(s.stageEntry.path).name == "stage_entry.py"
                and Path(s.engine.path).name == "UnrealEditor.exe", "invalid stage or engine entry")
        pin = read(Path(s.pin.path))
        require(pin["entry"] == s.entry and pin["digest"] == s.manifest.sha256, "wrong entry or manifest")
        manifest = Path(s.manifest.path)
        modules = {k: v for k, v in read(manifest)["sha256"].items() if k.lower().endswith(".dll")}
        require(modules and all(digest(manifest.parent / "base" / validate_file_id(k)) == v
                                for k, v in modules.items()), "missing or changed published modules")
        ports = [pin[k] for k in ("game_port", "runtime_port", "mcp_port")]
        require(all(type(n) is int and 1024 <= n <= 65535 for n in ports) and len(set(ports)) == 3,
                "need independent game, runtime and MCP ports")
        ref = self.request.outputs[0]
        show = pin["shows"][s.entry]
        repo = self.inputs[ref.repository].root
        root = local(show["root"])
        require(ref.file.endswith(".umap") and ref.version == show["commit"]
                and root == Path(show["root"]) and root.is_relative_to(repo)
                and (repo / validate_file_id(ref.file)).is_relative_to(root), "wrong pinned map or checkout")
        return dict(kind="cpu_static_only", entry=s.entry, ports=ports, pin=s.pin.sha256,
                    purpose=s.runtime.purpose if s.runtime else None,
                    manifest=s.manifest.sha256, modules=len(modules), configured=bool(s.runtime), gameplayVerdict=None)

    def mounted(self, files):
        for row, ref in zip(files, self.request.observed, strict=True):
            repo = self.inputs[ref.repository]
            path = repo.root / validate_file_id(ref.file)
            require(repo.at_head(ref.version) and digest(path) == row["sha256"]
                    and path.stat().st_size == row["bytes"], "mounted bytes or HEAD differ from the request")
        require(files[0]["sha256"] == read(Path(self.stage.pin.path))["shows"][self.stage.entry]["map_sha256"],
                "mounted map differs from pin")

    def launch(self, files):
        s = self.stage
        require(s.runtime is not None, "no approved autonomous UE runtime configured")
        require(os.name == "nt", "native execution requires Windows Job containment")
        ports = self.preflight()["ports"]
        self.mounted(files)
        for path in (self.root, self.recording):
            require(shutil.disk_usage(path.parent).free >= s.minFreeMiB * 1024**2, "insufficient local space")
            path.mkdir()
        for port, kind in zip(ports, (socket.SOCK_DGRAM, socket.SOCK_STREAM, socket.SOCK_STREAM)):
            try:
                with socket.socket(socket.AF_INET, kind) as probe:
                    probe.bind(("127.0.0.1", port))
            except OSError:
                raise ValueError("configured native port unavailable") from None
        self.binding = dict(instance=self.instance, requestDigest=self.request.digest(), files=files,
                            pin=s.pin.sha256, manifest=s.manifest.sha256, entry=s.entry, level=s.level,
                            stage=s.stage, players=s.players,
                            runtime=dict(python=s.runtime.python.sha256, script=s.runtime.script.sha256,
                                         profile=s.runtime.profile.sha256, purpose=s.runtime.purpose),
                            stageEntry=s.stageEntry.sha256, engine=s.engine.sha256,
                            recorder=s.recorder.sha256, ports=ports)
        # Only operator paths go to the trusted runtime. No Edit, signer, evidence Git or planner access.
        launch = dict(binding=self.binding, criteria=self.request.criteria, recording=str(self.recording),
                      repositories={r.repository: str(self.inputs[r.repository].root) for r in self.request.observed},
                      stage=s.model_dump(exclude={"workRoot", "validationRoot", "recordingRoot"}))
        with (self.root / "launch.json").open("xb") as stream:
            stream.write(canonical(launch))
        self.job = Job(s.runtime, self.root)
        self.timer = threading.Timer(s.timeoutSeconds, self.expire)
        self.timer.daemon = True
        self.timer.start()

    def prepare(self, files):
        s = self.stage
        require(s.runtime and s.runtime.purpose == "validation", "no approved autonomous UE runtime configured")
        self.launch(files)
        deadline = time.monotonic() + min(60, s.timeoutSeconds)
        while not (self.root / "ready.json").exists():
            require(self.status() is None and time.monotonic() < deadline, "runtime failed to prepare")
            time.sleep(.1)

    def status(self):
        with self.guard:
            require(not self.expired, "native validation timed out")
            return self.job.poll()

    def check(self, files):
        self.preflight()
        self.mounted(files)
        if self.proof is not None:
            require(self.proof == self.verify(decode=False), "native evidence changed before delivery")
        elif not self.started:
            ready = read(self.root / "ready.json")
            with self.guard:
                require(not self.expired and self.job.poll() is None and not (self.root / "start").exists()
                        and self.job.bind_game(ready["uePid"], self.stage.engine.path)
                        and canonical(ready) == canonical(dict(binding=self.binding, pid=self.job.pid,
                            uePid=self.job.game_pid, mountsVerified=True, captureArmed=True,
                            autonomous=True, portsOwned=True)),
                        "runtime must own live UE, mounted inputs, ports and scoped capture")

    def verify(self, *, decode):
        try:
            proof = verify(self.stage, self.binding, self.root, self.recording, decode=decode)
            require(proof[0]["pid"] == self.job.game_pid, "evidence is from a different UE process")
            return proof
        except Exception as exc:
            if type(exc) is ValueError:
                raise
            raise ValueError("missing or malformed semantic, module, review or audiovisual evidence") from None

    def poll(self):
        start = self.root / "start"
        if not self.started:
            start.touch(exist_ok=False)
            self.started = True
            return None
        code = self.status()
        if code is None:
            return None
        self.finish(code)
        self.proof = self.verify(decode=True)
        return self.proof

    def finish(self, code):
        with self.guard:
            require(not self.expired and code == 0 and self.job.active() == 0 and self.job.game_succeeded(),
                    "runtime or child process did not finish cleanly")
            self.timer.cancel()
            self.job.close()

    def capture(self, files):
        """Collect a fresh recording for independent inspection. Never enter the signing path."""
        require(self.stage.runtime.purpose == "capture", "no capture grant")
        if self.job is None:
            self.launch(files)
        else:
            self.preflight()
            self.mounted(files)
            require(files == self.binding["files"], "inputs changed during recording")
        code = self.status()
        if code is None:
            marker = self.root / "process.json"
            if not self.job.game and marker.exists():
                child = read(marker)
                with self.guard:
                    require(not self.expired and child["instance"] == self.instance
                            and self.job.bind_game(child["pid"], self.stage.engine.path),
                            "capture requires a live owned UE process")
            return dict(state="running", instance=self.instance, gameplayVerdict=None)
        self.finish(code)
        record = read(self.root / "capture.json")
        require(record["binding"] == self.binding and record["pid"] == self.job.game_pid
                and record["sha256"] == digest(self.recording / "full.mp4")
                and record["log"] == digest(self.root / "ue.log"), "capture binding or digest mismatch")
        return dict(state="captured", instance=self.instance, sha256=record["sha256"],
                    log=record["log"], gameplayVerdict=None)

    def expire(self):
        with self.guard:
            self.expired = True
            self.job.close()

    def close(self):
        with self.guard:
            if self.timer:
                self.timer.cancel()
            if self.job:
                self.job.close()
