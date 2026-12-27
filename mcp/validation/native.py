"""Bind a single exact review grant to the operator's frozen R5 workspace."""
from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path
import re
import time

from delivery import local
from spatial.repository import validate_file_id
from validation.evidence import audit, digest, read, require, verify
from validation.owned import Workspace, kit_digest, mux


class NativeRun:
    def __init__(self, stage, request, repositories, evidence):
        self.stage, self.request, self.inputs = stage, request, repositories
        self.evidence = evidence
        self.workspace = self.lease = self.started = self.proof = None

    def preflight(self, files):
        if not self.stage:
            return dict(kind="cpu_static_only", configured=False, autonomousRound="refused", gameplayVerdict=None)
        try:
            self._pins()
            self.mounted(files)
        except (OSError, TypeError, KeyError, AttributeError, IndexError):
            raise ValueError("missing or malformed R5 kit, profile or mounted file") from None
        return dict(kind="cpu_static_only", configured=True, freeze=self.profile["freeze"],
                    entry=self.profile["entry"]["kind"], map=self.map.model_dump(), mountedHeads=self.heads,
                    controlledFixture=True, autonomousRound="refused", gameplayVerdict=None)

    def _pins(self):
        s = self.stage
        for pin in (s.python, s.r5, s.profile):
            path = local(pin.path)
            require(path == Path(pin.path) and
                    (kit_digest(path) if pin is s.r5 else digest(path)) == pin.sha256, "R5 pin drift")
        require(Path(s.python.path).name.lower() == "python.exe", "expected local Python")
        c = read(Path(s.profile.path))
        payload = {k: v for k, v in c.items() if k != "freeze"}
        data = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        require(c["version"] == 1 and sha256(data).hexdigest() == c["freeze"], "wrong R5 freeze")
        repos = {local(r["path"]): r["commit"] for r in c["repositories"]}
        require(len(repos) == len(c["repositories"]), "ambiguous R5 repository")
        protected = [*repos, *(r.root for r in self.inputs.values())]
        for root in (self.evidence, local(c["runs"]), local(c["receipts"]), local(c["machineBudgetDirectory"])):
            require(root.is_dir() and all(not (root.is_relative_to(p) or p.is_relative_to(root))
                                          for p in protected), "need separate R5 evidence and content roots")
            protected.append(root)
        for pin in (s.python, s.r5, s.profile):
            require(not any(Path(pin.path).is_relative_to(p) for p in protected), "unsafe R5 tool location")
        pins = c["pins"]
        require({"map", "editor", "project", "recorder", "capturePython", "ffmpeg"} <= pins.keys(),
                "incomplete R5 profile pins")
        paths = {}
        for pin in pins.values():
            path = local(pin["path"])
            require(paths.setdefault(path, pin["sha256"]) == pin["sha256"], "conflicting R5 file pins")
        maps = [ref for ref in self.request.observed if ref.file.lower().endswith(".umap")]
        require(len(maps) == 1, "expected exactly one frozen .umap output or reference")
        self.map, = maps
        require(self.inputs[self.map.repository].root / validate_file_id(self.map.file)
                == local(pins["map"]["path"]), "wrong R5 map")
        kind = c["entry"]["kind"]
        targets = audit(s, "round_timeline").TARGETS if kind != "preview" else {}
        require(kind == "preview" or kind in targets,
                "no controlled R5 round driver for this level. Autonomous round refused")
        require(pins["recorder"]["sha256"] == audit(s, "scoped_capture").EXPECTED,
                "wrong R5 scoped recorder")
        if kind != "preview":
            require(Path(self.map.file).stem == targets[kind][0].rsplit("/", 1)[-1], "wrong R5 map for entry")
        for name in ("recorder", "ffmpeg", "capturePython", "editor", "project"):
            pin = pins[name]
            require(digest(local(pin["path"])) == pin["sha256"], "R5 tool or project pin drift")
        self.heads = {}
        for ref in self.request.observed:
            repo = self.inputs[ref.repository]
            head = repos.get(repo.root)
            require(head, "missing R5 repository HEAD")
            self.heads[ref.repository] = head
            if ref.version != head:
                require(ref != self.map and ref in self.request.outputs
                        and repo.delivered_at(ref.file, ref.version, head), "request outside frozen R5 version")
        self.profile, self.paths = c, paths

    def mounted(self, files):
        for row, ref in zip(files, self.request.observed, strict=True):
            repo = self.inputs[ref.repository]
            path = repo.root / validate_file_id(ref.file)
            require(row["ref"] == ref.model_dump() and row["sha256"] == digest(path)
                    and (path not in self.paths or self.paths[path] == row["sha256"])
                    and path.stat().st_size == row["bytes"], "mounted bytes differ from R5 request")
        for name, head in self.heads.items():
            require(self.inputs[name].at_head(head), "changed R5 repository HEAD")

    def prepare(self):
        require(self.stage, "no approved R5 profile configured")
        self.workspace = Workspace(self.stage)
        freeze = self.profile["freeze"]
        before = time.monotonic()
        ready = self.workspace.call("init", freeze=freeze)
        w = ready["workspace"]
        require(ready["state"] == "ready" and w["mode"] == "Validate" and w["freeze"] == freeze
                and w["profile"] == self.profile["profile"] and w["ports"] in self.profile["portPairs"]
                and re.fullmatch("[0-9a-f]{32}", w["id"]) and w["access"], "R5 lease not ready")
        self.lease = dict(instance=w["id"], access=w["access"])
        self.instance = w["id"]
        self.deadline = before + self.profile.get("readyLeaseSeconds", 120)
        self.run = local(self.profile["runs"]) / ("Trip-" + self.instance)
        require(not self.run.exists() and not self.run.is_symlink(), "R5 instance already used")

    def check(self, files):
        self.preflight(files)
        if self.proof:
            for name, row in self.proof["contents"].items():
                require(digest(self.run / name) == row["sha256"], "R5 evidence changed before delivery")
        elif not self.started:
            state = self.workspace.call("observe", **self.lease)
            require(state["instance"] == self.instance and state["state"] == "ready"
                    and time.monotonic() < self.deadline, "R5 ready lease expired")

    def poll(self):
        if not self.started:
            start = self.workspace.call("start", **self.lease)
            require(start["state"] == "started" and start["instance"] == self.instance
                    and start["freeze"] == self.profile["freeze"] and start["processPID"] > 0
                    and Path(start["nativeMediaDir"]) == self.run / "av" and Path(start["log"]) == self.run / "Trip.log"
                    and Path(start["map"]) == local(self.profile["pins"]["map"]["path"]), "wrong R5 launch")
            self.started = start
            return None
        state = self.workspace.call("observe", **self.lease)
        require(state["instance"] == self.instance and state["nativePID"] == self.started["processPID"],
                "foreign R5 observation")
        if state["state"] == "running":
            return None
        release = self.workspace.call("release", **self.lease)
        self.lease = None
        self.close()
        require(state["state"] == "finished", "R5 capture or game did not complete")
        self.proof = verify(self.stage, self.profile, self.run, self.started, release, mux)
        return self.proof

    def close(self):
        if self.workspace:
            if self.lease:
                with suppress(Exception):
                    self.workspace.call("release", **self.lease)
                self.lease = None
            self.workspace.close()
            self.workspace = None
