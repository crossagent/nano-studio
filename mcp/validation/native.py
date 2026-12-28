"""In-process UE5 validation capability module. No nested MCP transport."""
from contextlib import suppress
import os
import re
import subprocess
import sys
import time

from delivery import local
from spatial.repository import validate_file_id
from validation.evidence import audio_policy, audit, digest, read, require, ue_runtime_dir, verify


def _clean_env():
    return {k: os.environ[k] for k in (
        "SystemRoot", "WINDIR", "SystemDrive", "COMSPEC", "PATH", "PATHEXT", "LOCALAPPDATA",
        "APPDATA", "PROGRAMFILES", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "HOMEDRIVE",
        "HOMEPATH", "COMPUTERNAME", "USERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
        "PUBLIC", "TEMP", "TMP") if k in os.environ}


def _mux(capability, av, ffmpeg):
    subprocess.run([sys.executable, "-E", "-s", "-B", str(ue_runtime_dir(capability) / "mux_scoped.py"),
                    "--av", str(av), "--ffmpeg", str(ffmpeg), "--native"],
                   env=_clean_env(), cwd=av,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=480)


class NativeRun:
    def __init__(self, capability, request, repositories, evidence):
        self.capability = capability
        self.request = request
        self.inputs = repositories
        self.evidence = evidence
        self.workspace = self.lease = self.started = self.proof = None
        self.heads = {}
        self.profile = None
        self.map = None

    def preflight(self, files):
        try:
            self._load_profile()
            self.mounted(files)
        except (OSError, TypeError, KeyError, AttributeError, IndexError):
            raise ValueError("missing or malformed UE profile or mounted file") from None
        entry = self.profile["entry"]
        return dict(kind="ue_static_preflight", configured=True, entry="native",
                    scope=entry["scope"], map=self.map.model_dump(), mountedHeads=self.heads,
                    audioPolicy=self.request.audioPolicy, gameplayVerdict=None)

    def _load_profile(self):
        c = read(local(self.capability.profile))
        require(c.get("version", 1) == 1, "unsupported UE profile version")
        repo_commits = {}
        for r in c.get("repositories", []):
            root = local(r["path"])
            require(root not in repo_commits, "ambiguous UE repository entry")
            repo_commits[root] = r.get("commit")
        protected = [*repo_commits, *(p for r in self.inputs.values() for p in r.storage_roots)]
        require(all(not (a.is_relative_to(b) or b.is_relative_to(a))
                    for a in self.evidence.storage_roots for b in protected),
                "need separate evidence and content roots")
        protected.extend(self.evidence.storage_roots)
        for key in ("runs", "receipts", "machineBudgetDirectory"):
            root = local(c[key])
            require(root.is_dir() and all(not (root.is_relative_to(p) or p.is_relative_to(root))
                                          for p in protected), "need separate evidence and content roots")
            protected.append(root)
        files_map = c["files"]
        require({"map", "editor", "project", "recorder", "capturePython", "ffmpeg"} <= files_map.keys(),
                "incomplete UE profile files")
        for key in ("map", "editor", "project", "recorder", "capturePython", "ffmpeg"):
            require(local(files_map[key]).is_file(), f"missing UE profile file: {key}")
        maps = [ref for ref in self.request.observed if ref.file.lower().endswith(".umap")]
        require(len(maps) == 1, "expected exactly one .umap output or reference")
        self.map, = maps
        require(self.inputs[self.map.repository].root / validate_file_id(self.map.file)
                == local(files_map["map"]), "wrong UE map")
        audio_policy(self.request, c["entry"])
        audit(self.capability, "native_entry").validate(c)
        self.heads = {}
        for ref in self.request.observed:
            repo = self.inputs[ref.repository]
            if repo.root in repo_commits and repo_commits[repo.root] is not None:
                head = repo_commits[repo.root]
                self.heads[ref.repository] = head
                if ref.version != head:
                    if ref == self.map and ref in self.request.references:
                        require(repo.same_entry_at_head(ref.file, ref.version, head), "map outside pinned UE version")
                    else:
                        require(ref in self.request.outputs
                                and repo.delivered_at(ref.file, ref.version, head), "request outside pinned UE version")
            else:
                self.heads[ref.repository] = repo._identity("HEAD")
        self.profile = c

    def mounted(self, files):
        for row, ref in zip(files, self.request.observed, strict=True):
            repo = self.inputs[ref.repository]
            path = repo.root / validate_file_id(ref.file)
            require(row["ref"] == ref.model_dump() and path.is_file()
                    and path.stat().st_size == row["bytes"]
                    and digest(path) == row["sha256"], "mounted bytes differ from request")
        for name, head in self.heads.items():
            require(self.inputs[name].at_head(head), "changed repository HEAD")

    def prepare(self):
        ue_workspace = audit(self.capability, "ue_workspace")
        self.workspace = ue_workspace.Provider(str(local(self.capability.profile)))
        before = time.monotonic()
        ready = self.workspace.init()
        w = ready["workspace"]
        require(ready["state"] == "ready" and w["mode"] == "Validate"
                and w["profile"] == self.profile["profile"] and w["ports"] in self.profile["portPairs"]
                and re.fullmatch("[0-9a-f]{32}", w["id"]) and w["access"], "UE lease not ready")
        self.lease = dict(i=w["id"], t=w["access"])
        self.instance = w["id"]
        self.deadline = before + self.profile.get("readyLeaseSeconds", 120)
        self.run = local(self.profile["runs"]) / ("Trip-" + self.instance)
        require(not self.run.exists() and not self.run.is_symlink(), "UE instance already used")

    def check(self, files):
        self.preflight(files)
        if self.proof:
            for name, row in self.proof["contents"].items():
                require(digest(self.run / name) == row["sha256"], "evidence changed before delivery")
            receipt = local(self.profile["receipts"]) / self.instance
            require(read(receipt / "started.json") == self.started and read(receipt / "release.json") == self.release,
                    "native process receipts changed before delivery")
        elif not self.started:
            state = self.workspace.observe(**self.lease)
            require(state["instance"] == self.instance and state["state"] == "ready"
                    and time.monotonic() < self.deadline, "ready lease expired")

    def poll(self):
        if not self.started:
            start = self.workspace.start(**self.lease)
            require(start["state"] == "started" and start["instance"] == self.instance
                    and start["processPID"] > 0
                    and local(start["nativeMediaDir"]) == self.run / "av"
                    and local(start["log"]) == self.run / "Trip.log"
                    and local(start["map"]) == local(self.profile["files"]["map"]),
                    "wrong UE launch")
            self.started = start
            return None
        state = self.workspace.observe(**self.lease)
        require(state["instance"] == self.instance and state["nativePID"] == self.started["processPID"],
                "foreign UE observation")
        if state["state"] == "running":
            self.capture = state.get("captureStage")
            self.map_ready = state.get("mapReady", False)
            return None
        release = self.workspace.release(**self.lease)
        self.lease = None
        self.close()
        require(state["state"] in ("finished", "silent_window") and state["state"] == release["state"]
                and not state.get("evidenceError"), state.get("evidenceError") or "capture or game did not complete")
        if state["state"] == "silent_window":
            require(self.request.audioPolicy == "visual_only", state["evidence"]["audio"]["reason"])
        self.release = release
        self.proof = verify(self.capability, self.profile, self.run, self.started, release, _mux, request=self.request)
        return self.proof

    def close(self):
        if self.workspace:
            if self.lease:
                with suppress(Exception):
                    self.workspace.release(**self.lease)
                self.lease = None
            with suppress(Exception):
                self.workspace.shutdown()
            self.workspace = None
