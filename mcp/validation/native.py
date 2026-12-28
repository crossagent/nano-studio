"""Bind a single exact review grant to the operator's frozen R5 workspace."""
from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path
import re
import time

from delivery import local
from spatial.repository import validate_file_id
from validation.evidence import audio_policy, audit, digest, read, require, verify
from validation.owned import Workspace, kit_digest, mux


class NativeRun:
    def __init__(self, stage, request, repositories, evidence):
        self.stage, self.request, self.inputs = stage, request, repositories
        self.evidence = evidence
        self.non_runtime = []
        self.workspace = self.lease = self.started = self.proof = None

    def preflight(self, files):
        if not self.stage:
            require(self.request.audioPolicy == "required", "visual_only requires a native validation window")
            return dict(kind="cpu_static_only", configured=False, autonomousRound="refused", gameplayVerdict=None)
        try:
            self._pins()
            self.mounted(files)
        except (OSError, TypeError, KeyError, AttributeError, IndexError):
            raise ValueError("missing or malformed R5 kit, profile or mounted file") from None
        entry = self.profile["entry"]
        return dict(kind="cpu_static_only", configured=True, freeze=self.profile["freeze"],
                    entry=entry["kind"], map=self.map.model_dump(), mountedHeads=self.heads,
                    controlledFixture=self.stage.controlledFixture, gameplayVerdict=None,
                    autonomousRound="agent_review_required" if self.build and entry["scope"] == "round" else "refused",
                    buildManifest=self.stage.buildManifest, audioPolicy=self.request.audioPolicy,
                    scope=entry.get("scope"), requiredModules=self.build["required"] if self.build else [],
                    nonRuntimeTests=self.non_runtime,
                    sourceCommit=self.build["sourceCommit"] if self.build else None)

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
        require(len(repos) == len(c["repositories"]) and all(Path(r["path"]) in repos for r in c["repositories"]),
                "ambiguous or redirected R5 repository")
        protected = [*repos, *(p for r in self.inputs.values() for p in r.storage_roots)]
        require(all(not (a.is_relative_to(b) or b.is_relative_to(a))
                    for a in self.evidence.storage_roots for b in protected), "need separate R5 evidence and content roots")
        protected.extend(self.evidence.storage_roots)
        for root in (local(c["runs"]), local(c["receipts"]), local(c["machineBudgetDirectory"])):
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
        audio_policy(self.request, c["entry"])
        targets = audit(s, "round_timeline").TARGETS if kind not in ("native", "preview") else {}
        require(kind in ("native", "preview") or kind in targets,
                "no controlled R5 round driver for this level. Autonomous round refused")
        require(pins["recorder"]["sha256"] == audit(s, "scoped_capture").EXPECTED,
                "wrong R5 scoped recorder")
        self.build = None
        if kind == "native":
            require(s.buildManifest and s.buildManifest == pins["buildManifest"]["sha256"]
                    and s.controlledFixture == (c["entry"]["runtime"] == "fixture"), "wrong native build or grant")
            self.build = audit(s, "native_entry").validate(c)
        elif s.buildManifest or not s.controlledFixture:
            raise ValueError("native grant cannot run a controlled or preview entry")
        elif kind != "preview":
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
                if kind == "native" and ref == self.map and ref in self.request.references:
                    require(repo.same_entry_at_head(ref.file, ref.version, head), "map outside frozen R5 version")
                else:
                    require((ref != self.map or kind == "native") and ref in self.request.outputs
                            and repo.delivered_at(ref.file, ref.version, head), "request outside frozen R5 version")
        if self.build:
            self._build_inputs()
        self.profile, self.paths = c, paths

    def _build_inputs(self):
        # A patch alone does not identify any compiled translation unit.
        sources, standalone = set(), set()
        for ref in self.request.observed:
            path = Path(ref.file)
            if path.suffix.lower() in (".cpp", ".h", ".hpp", ".inl", ".cc", ".c", ".cs"):
                require(self.heads[ref.repository] == self.build["sourceCommit"], "wrong build input version")
                # A sibling Tests/ executable is not part of UBT. Source/.../Tests stays in its module.
                if (path.parent.name == "Tests" and path.name.endswith(("Test.cpp", "Tests.cpp"))
                        and not any(part.casefold() == "source" for part in path.parts)):
                    standalone.add((ref.repository, path))
                    continue
                require("Source" in path.parts, "compiled source must identify a UBT module")
                index = path.parts.index("Source")
                module = path.parts[index + 1]
                require(module in self.build["required"], "source module missing from required loaded set")
                sources.add((ref.repository, Path(*path.parts[:index])))
        require(all((repo, path.parent.parent) in sources for repo, path in standalone),
                "standalone test requires a bound sibling Source module")
        self.standalone = standalone
        require(sources or not any(r.file.lower().endswith((".patch", ".diff")) for r in self.request.outputs),
                "patch requires the compiled source as a frozen output or reference")

    def mounted(self, files):
        self.non_runtime = []
        for row, ref in zip(files, self.request.observed, strict=True):
            repo = self.inputs[ref.repository]
            path = repo.root / validate_file_id(ref.file)
            require(row["ref"] == ref.model_dump() and row["sha256"] == digest(path)
                    and (path not in self.paths or self.paths[path] == row["sha256"])
                    and path.stat().st_size == row["bytes"], "mounted bytes differ from R5 request")
            if self.build and (ref.repository, Path(ref.file)) in self.standalone:
                self.non_runtime.append(row)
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
            if self.build:
                receipt = local(self.profile["receipts"]) / self.instance
                require(read(receipt / "started.json") == self.started and read(receipt / "release.json") == self.release,
                        "native process receipts changed before delivery")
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
            self.capture = state.get("captureStage")
            self.map_ready = state.get("mapReady", False)
            return None
        release = self.workspace.call("release", **self.lease)
        self.lease = None
        self.close()
        require(state["state"] in ("finished", "silent_window") and state["state"] == release["state"]
                and not state.get("evidenceError"), state.get("evidenceError") or "R5 capture or game did not complete")
        if state["state"] == "silent_window":
            require(self.request.audioPolicy == "visual_only", state["evidence"]["audio"]["reason"])
        self.release = release
        self.proof = verify(self.stage, self.profile, self.run, self.started, release, mux, self.build,
                            request=self.request)
        return self.proof

    def close(self):
        if self.workspace:
            if self.lease:
                with suppress(Exception):
                    self.workspace.call("release", **self.lease)
                self.lease = None
            self.workspace.close()
            self.workspace = None
