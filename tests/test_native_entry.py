"""Only disposable Git, synthetic UBT receipts and a local CPU process. Never launch UE."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch

import test_provider_stdio as stdio
from validation import evidence
from validation.artifact_provider import observe as stdio_observe

KIT = Path(os.environ.get("STUDIO_TEST_R5", stdio.ROOT / "ops/providers/ue/r5")).resolve()
sys.path.insert(0, str(KIT))
import native_entry as entry
import scoped_capture as capture
import win_owner
sys.path.insert(0, str(KIT.parent))
from bind import bind

GAMEPLAY = "world/Plugins/Gameplay/"
SHOW = GAMEPLAY + "ShowSelection/"
VOTING = GAMEPLAY + "Voting/"
STOCK = GAMEPLAY + "StockContest/Source/CausalStageStockContest/"
STANDALONE = SHOW + "Tests/VotingWindowTopNTest.cpp"
LOBBY = [
    SHOW + "CausalStageShowSelection.uplugin",
    *(SHOW + "Source/CausalStageShowSelection/" + name for name in (
        "CausalStageShowSelection.Build.cs", "Private/LobbyAudienceVote.cpp", "Private/LobbyCastElection.h",
        "Private/LobbyGameMode.cpp", "Private/LobbyHUD.cpp", "Private/LobbyLounge.cpp", "Private/LobbyOpening.cpp",
        "Private/LobbyVoteAdapter.cpp", "Private/Tests/LobbyAudienceVoteTests.cpp", "Public/LobbyAudienceVote.h",
        "Public/LobbyGameMode.h", "Public/LobbySelectionSnapshot.h", "Public/LobbyShow.h", "Public/LobbyTrip.h")),
    STANDALONE, VOTING + "CausalStageVoting.uplugin",
    *(VOTING + "Source/CausalStageVoting/" + name for name in (
        "CausalStageVoting.Build.cs", "Private/CausalStageVotingModule.cpp", "Public/VotingWindow.h")),
]
GOLD = [STOCK + name for name in ("Private/StockDiscussion.cpp", "Private/StockOperations.cpp", "Public/StockDirector.h")]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
    return dict(path=str(path), sha256=entry.sha(path))


class Ordinary(unittest.TestCase):
    def setUp(self):
        t = self.t = stdio.Providers()
        t.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        c = self.c = t.stage_files(KIT)
        self.root = root = t.base
        pins = c["pins"]
        recorder = os.environ.get("STUDIO_TEST_R5_RECORDER")
        if recorder:
            pins["recorder"] = dict(path=recorder, sha256=entry.sha(Path(recorder)))
        else:
            real = evidence.audit
            def audit(stage, name):
                module = real(stage, name)
                if name == "scoped_capture":
                    module.EXPECTED = pins["recorder"]["sha256"]
                return module
            self.enterContext(patch("validation.native.audit", audit))
        world = t.repo / "world"
        level = world / "Plugins/Shows/Space/Content/Maps/A.umap"
        pins["map"] = write(level, b"test map")
        write(level.parents[2] / "Room.uplugin", {})
        pins["project"] = write(world / "Example.uproject", {})
        src = "world/Source/Play/Play.cpp"
        write(t.repo / src, b"int count = 7;\n")
        write(t.repo / "world/Tests/RuleTest.cpp", b"int main() {}\n")
        stdio.git(t.repo, "add", ".")
        stdio.git(t.repo, "commit", "-qm", "test candidate")
        head = stdio.git(t.repo, "rev-parse", "HEAD")
        c["repositories"][0]["commit"] = head
        t.request.update(outputs=[dict(t.ref, file=src, version=head)],
                         references=[dict(t.ref, file=level.relative_to(t.repo).as_posix(), version=head)])
        pins["editor"] = write(root / "UE/UnrealEditor.exe", b"fake editor")
        pins["engineModuleManifest"] = write(root / "UE/UnrealEditor.modules", dict(BuildId="same"))
        for k in ("ca", "serverCertificate", "runtimePython"):
            pins[k] = write(root / k, b"test only")
        c.update(verifiedCaptureDurations=[60], entry=dict(kind="native", map="/Room/Maps/A", scope="window",
                 seconds=60, minSeconds=30, modules=["Play"], runtime="fixture", gamePort=27777,
                 audience=dict(port=27103, room="test", session="window1")))
        target = ["ExampleEditor", "Win64", "Development"]
        out = world / "Binaries/Win64"
        self.dlls = [out / ("UnrealEditor-" + n + ".dll") for n in ("Example", "Play")]
        for p in self.dlls:
            write(p, b"new " + p.name.encode())
        write(out / "UnrealEditor.modules", dict(BuildId="same", Modules=dict(
              Example=self.dlls[0].name, Play=self.dlls[1].name)))
        self.receipt = out / "ExampleEditor.target"
        write(self.receipt, dict(TargetName=target[0], Platform=target[1], Configuration=target[2],
              Version=dict(BuildId="same"), BuildProducts=[
                  dict(Path="$(ProjectDir)/Binaries/Win64/" + p.name) for p in self.dlls]))
        self.manifest = dict(format=1, base_commit=head, target=target, modules=["Example", "Play"],
            engine=dict(build_id="same", files={p.name: entry.sha(p) for p in (root / "UE").iterdir()}),
            sha256={p.relative_to(t.repo).as_posix(): entry.sha(p) for p in out.iterdir()})
        pins["buildManifest"] = write(root / "manifest.json", self.manifest)
        t.config["stage"]["buildManifest"] = pins["buildManifest"]["sha256"]
        t.freeze(c)

    def linked_outputs(self, files, modules):
        # A detached candidate, one immutable commit per delivery, and a different frozen HEAD.
        t, c, git = self.t, self.c, stdio.git
        main, tree = self.root / "main", self.root / "candidate"
        main.mkdir()
        git(main, "init", "-q", "-b", "main")
        git(main, "commit", "--allow-empty", "-qm", "base")
        base = git(main, "rev-parse", "HEAD")
        git(main, "worktree", "add", "--detach", "-q", str(tree))
        outputs = []
        for name, data in files.items():
            write(tree / name, data)
            git(tree, "add", "--", name)
            git(tree, "commit", "-qm", "deliver")
            outputs.append(dict(repository="code", file=name, version=git(tree, "rev-parse", "HEAD")))
        git(tree, "update-ref", "refs/heads/studio-deliveries", "HEAD")
        git(tree, "commit", "--allow-empty", "-qm", "freeze")
        head = git(tree, "rev-parse", "HEAD")
        t.config["repositories"]["code"] = str(tree)
        c["repositories"].append(dict(path=str(tree), commit=head))
        t.request.update(outputs=outputs)
        c["entry"]["modules"] = modules
        out = self.receipt.parent
        names = ["Example", "Play", *modules]
        index = {n: "UnrealEditor-" + n + ".dll" for n in names}
        for n in modules:
            write(out / index[n], ("cpu " + n).encode())
        write(out / "UnrealEditor.modules", dict(BuildId="same", Modules=index))
        write(self.receipt, dict(entry.read(self.receipt), BuildProducts=[
            dict(Path="$(ProjectDir)/Binaries/Win64/" + v) for v in index.values()]))
        self.manifest.update(base_commit=head, modules=names,
            sha256={p.relative_to(t.repo).as_posix(): entry.sha(p) for p in out.iterdir()})
        c["pins"]["buildManifest"] = write(self.root / "manifest.json", self.manifest)
        t.config["stage"]["buildManifest"] = c["pins"]["buildManifest"]["sha256"]
        t.freeze(c)
        review = t.review()
        rows = list(stdio_observe(review.inputs, review.request))
        ready = review.native.preflight(rows)
        self.assertEqual(ready["mountedHeads"], {"code": head, t.alias: c["repositories"][0]["commit"]})
        self.assertEqual(ready["map"], t.request["references"][0])
        self.assertEqual([row["ref"] for row in rows], outputs + t.request["references"])
        self.assertEqual([r["sha256"] for r in rows[:-1]], [sha256(data).hexdigest() for data in files.values()])
        self.assertEqual(git(main, "rev-parse", "HEAD"), base)
        return review, rows, ready

    def test_same_repository_frozen_reference_and_delivered_script(self):
        t, c, git = self.t, self.c, stdio.git
        level, = t.request["references"]
        # Store a literal LFS pointer in Git and mount the hydrated bytes; no filter or remote.
        path = t.repo / level["file"]
        hydrated = path.read_bytes()
        oid = sha256(hydrated).hexdigest()
        media = t.repo / ".git/lfs/objects" / oid[:2] / oid[2:4] / oid
        write(media, hydrated)
        path.write_bytes(f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(hydrated)}\n".encode())
        git(t.repo, "add", "--", level["file"])
        git(t.repo, "commit", "-qm", "publish map pointer")
        level["version"] = git(t.repo, "rev-parse", "HEAD")
        path.write_bytes(hydrated)
        repo = stdio.GitRepository(t.repo)
        script, data = "world/Scripts/round.py", b"# authored candidate\n"
        published = repo.write(script, data, None)
        output = dict(t.ref, file=script, version=published)
        write(t.repo / script, data)
        git(t.repo, "add", "--", script)
        git(t.repo, "commit", "-qm", "integration freeze")
        head = git(t.repo, "rev-parse", "HEAD")
        self.assertEqual(len({level["version"], published, head}), 3)
        t.request.update(outputs=[output])
        c["repositories"][0]["commit"] = self.manifest["base_commit"] = head
        pin = c["pins"]["buildManifest"] = write(self.root / "manifest.json", self.manifest)
        t.config["stage"]["buildManifest"] = pin["sha256"]
        t.freeze(c)
        review = t.review()
        ready = review.preflight()
        self.assertEqual(ready["mountedHeads"], {t.alias: head})
        self.assertEqual(ready["map"], level)
        self.assertIsNone(ready["gameplayVerdict"])
        media.unlink()
        with self.assertRaisesRegex(ValueError, "local Git LFS object"):
            review.preflight()
        write(media, hydrated)

        # A historical reference is not a path-changing delivery and cannot be relabelled as an output.
        with patch.dict(t.request, outputs=[output, level], references=[]), self.assertRaisesRegex(ValueError, "outside frozen"):
            t.review().preflight()
        with patch.dict(t.request, references=[level, t.other]), self.assertRaisesRegex(ValueError, "outside frozen"):
            t.review().preflight()
        with patch.dict(level, file="level.umap"), self.assertRaisesRegex(ValueError, "wrong R5 map"):
            t.review().preflight()
        # Neither a dirty checkout nor a moved HEAD can be authorized by the old matching tree entries.
        rows = list(stdio_observe(review.inputs, review.request))
        path.write_bytes(b"bad data")
        with self.assertRaisesRegex(ValueError, "mounted bytes"):
            review.native.mounted(rows)
        path.write_bytes(hydrated)
        git(t.repo, "commit", "--allow-empty", "-qm", "HEAD moved")
        with self.assertRaisesRegex(ValueError, "outside frozen"):
            t.review().preflight()

    def test_sparse_delivered_map_in_full_native_freeze(self):
        t, c, git = self.t, self.c, stdio.git
        level, = t.request["references"]
        path = t.repo / level["file"]
        raw = b"new synthetic level"
        oid = sha256(raw).hexdigest()
        media = t.repo / ".git/lfs/objects" / oid[:2] / oid[2:4] / oid
        # Sparse path-changing publication, not a full build tree.
        # The historical map is a pointer; the real repository writer must publish a new LFS object.
        old = path.read_bytes()
        old_oid = sha256(old).hexdigest()
        write(path, f"version https://git-lfs.github.com/spec/v1\noid sha256:{old_oid}\nsize {len(old)}\n".encode())
        git(t.repo, "add", "--", level["file"])
        git(t.repo, "commit", "-qm", "historical project with LFS map")
        base = git(t.repo, "rev-parse", "HEAD")
        repo = stdio.GitRepository(t.repo)
        delivered = repo.write(level["file"], raw, base)
        self.assertEqual(git(t.repo, "ls-tree", "-r", "--name-only", delivered), level["file"])
        git(t.repo, "checkout", delivered, "--", level["file"])
        git(t.repo, "commit", "-qm", "freeze full project")
        head = git(t.repo, "rev-parse", "HEAD")
        c["repositories"][0]["commit"] = self.manifest["base_commit"] = head
        c["pins"]["map"] = write(path, raw)
        pin = c["pins"]["buildManifest"] = write(self.root / "manifest.json", self.manifest)
        t.config["stage"]["buildManifest"] = pin["sha256"]
        t.freeze(c)
        level["version"] = delivered
        t.request.update(outputs=[level], references=[])
        ready = t.review().preflight()
        self.assertEqual((ready["map"], ready["mountedHeads"]), (level, {t.alias: head}))
        # A published but unchanged version has the identical pointer; it is not a delivery of this path.
        legacy = git(t.repo, "commit-tree", delivered+"^{tree}", "-p", delivered, "-m", "no map change")
        git(t.repo, "update-ref", "refs/heads/studio-deliveries", legacy)
        with patch.dict(level, version=legacy), self.assertRaisesRegex(ValueError, "outside frozen"):
            t.review().preflight()
        self.assertIsNone(ready["gameplayVerdict"])
        media.unlink()
        with self.assertRaisesRegex(ValueError, "local Git LFS object"):
            t.review().preflight()

    def test_lobby_twenty_linked_outputs_and_frozen_map(self):
        review, rows, status = self.linked_outputs({p: p.encode() for p in LOBBY},
            ["CausalStageShowSelection", "CausalStageVoting"])
        self.assertEqual(len(rows), 21)
        self.assertEqual(status["nonRuntimeTests"], [rows[LOBBY.index(STANDALONE)]])
        self.assertEqual(status["requiredModules"], ["CausalStageShowSelection", "CausalStageVoting", "Example"])
        tree = review.inputs["code"].root
        (tree / STANDALONE).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "mounted bytes"):
            review.native.mounted(rows)
        (tree / STANDALONE).write_bytes(STANDALONE.encode())
        stdio.git(tree, "commit", "--allow-empty", "-qm", "different HEAD, same bytes")
        with self.assertRaisesRegex(ValueError, "changed R5 repository HEAD"):
            review.native.mounted(rows)

    def test_lobby_redelivery_reuses_nineteen_paths_and_publishes_only_hud(self):
        from exchange import WorkRequest
        from working.provider import Provider
        files = {p: p.encode() for p in LOBBY}
        hud = next(p for p in LOBBY if p.endswith("/LobbyHUD.cpp"))
        review, rows, _ = self.linked_outputs(files, ["CausalStageShowSelection", "CausalStageVoting"])
        repo = review.inputs["code"]
        tree, git = repo.root, stdio.git
        original = [r["ref"] for r in rows[:-1]]
        head = git(tree, "rev-parse", "HEAD")
        # Reproduce legacy publications with matching entries but no change to their named paths.
        tip = git(tree, "rev-parse", "studio-deliveries")
        snapshot = git(tree, "rev-parse", tip + "^{tree}")
        legacy = deepcopy(original)
        for ref in legacy:
            if ref["file"] != hud:
                tip = ref["version"] = git(tree, "commit-tree", snapshot, "-p", tip, "-m", "Studio delivery")
        git(tree, "update-ref", "refs/heads/studio-deliveries", tip)
        for ref, old in zip(legacy, original, strict=True):
            path, version = ref["file"], ref["version"]
            self.assertEqual(repo.read(path, version), (tree / path).read_bytes())
            self.assertEqual(repo.delivered_at(path, version, head), path == hud)
            self.assertEqual(repo.write(path, files[path], version), old["version"])
        self.assertEqual(git(tree, "rev-parse", "studio-deliveries"), tip)
        with patch.dict(self.t.request, outputs=legacy), self.assertRaisesRegex(ValueError, "outside frozen"):
            self.t.review().preflight()
        with patch.dict(self.t.config["validationGrant"], proofs=[]), self.assertRaises(ValueError):
            self.t.review()

        # A new work grant, including an unchanged direct Edit and 19 exports, one actually edited.
        req = WorkRequest.model_validate(dict(self.t.work["workGrant"], task="retry", attempt="retry",
                                              source=legacy[0], inputs=[], outputs=legacy))
        key = stdio.Ed25519PrivateKey.generate()
        maker = Provider("test", self.root / "edit", {"code": repo}, None, key, {"local_git": 1}, git_grant=req)
        self.addCleanup(maker.close)
        init = maker.init(req)
        stdio.Admission.model_validate(init["admission"]).verify(key.public_key(), req)
        files[hud] = b"changed HUD"
        for i, path in enumerate(LOBBY[1:], 1):
            write(maker.root / init["workspace"] / ".outputs" / str(i), files[path])
        saved = maker.save(init["instance"], 0)
        self.assertEqual(saved["saved"], original[0])
        done = maker.deliver(req, init["instance"], saved["revision"])
        published = []
        for old, proof in zip(original, done["proofs"], strict=True):
            fact = stdio.DeliveryProof.model_validate(proof)
            fact.verify(key.public_key(), req)
            ref = fact.output.ref.model_dump()
            self.assertEqual(fact.source.model_dump(), original[0])
            self.assertEqual(ref["file"], old["file"])
            self.assertEqual(ref == old, old["file"] != hud)
            self.assertEqual(fact.output.sha256, sha256(files[old["file"]]).hexdigest())
            published.append(ref)
        self.assertEqual(git(tree, "rev-list", "--count", tip + "..studio-deliveries"), "1")
        self.assertEqual(git(tree, "diff", "--name-only", tip, "studio-deliveries"), hud)
        self.assertEqual(git(tree, "rev-parse", "HEAD"), head)
        self.t.request.update(source=saved["saved"], outputs=published)
        with self.assertRaisesRegex(ValueError, "outside frozen"):
            self.t.review().native._pins()
        write(tree / hud, files[hud])
        git(tree, "commit", "-qam", "updated candidate")
        head = git(tree, "rev-parse", "HEAD")
        self.c["repositories"][-1]["commit"] = self.manifest["base_commit"] = head
        pin = self.c["pins"]["buildManifest"] = write(self.root / "manifest.json", self.manifest)
        self.t.config["stage"]["buildManifest"] = pin["sha256"]
        self.t.freeze(self.c)
        ready = self.t.review().preflight()
        self.assertEqual(ready["mountedHeads"]["code"], head)
        self.assertEqual(ready["map"], self.t.request["references"][0])

    def test_gold_three_linked_outputs(self):
        self.c["entry"].pop("audience")
        self.c["entry"].update(scope="round", runtime="live")
        self.t.config["stage"]["controlledFixture"] = False
        review, rows, ready = self.linked_outputs({p: p.encode() for p in GOLD}, ["CausalStageStockContest"])
        self.assertEqual(len(rows), 4)
        self.assertEqual(ready["nonRuntimeTests"], [])
        self.assertEqual(ready["autonomousRound"], "agent_review_required")
        with patch.dict(self.t.request["outputs"][0], version=rows[1]["ref"]["version"]):
            with self.assertRaisesRegex(ValueError, "outside frozen"):
                self.t.review().preflight()
        self.assertNotEqual(review.native.heads["code"], rows[2]["ref"]["version"])

    def test_standalone_does_not_exempt_ubt_or_substitute_for_compiled_patch(self):
        src = self.t.request["outputs"][0]
        for name in ("world/Source/Missing/Private/Tests/OtherTests.cpp", "world/Tests/Game.cpp",
                     "world/Other/Tests/SoloTest.cpp", "world/source/Missing/Tests/FakeTest.cpp"):
            self.t.request.update(outputs=[src, dict(src, file=name)])
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "source module|UBT module|sibling"):
                self.t.review().native._pins()
        self.t.request.update(outputs=[dict(src, file="world/Tests/OnlyTest.cpp"), dict(src, file="fix.patch")])
        with self.assertRaises(ValueError):
            self.t.review().native._pins()

    def test_linked_evidence_is_not_independent_of_its_common_repository(self):
        linked = self.root / "reports-linked"
        stdio.git(self.t.repo, "worktree", "add", "-q", "--detach", str(linked))
        with patch.dict(self.t.config["repositories"], reports=str(linked)), self.assertRaisesRegex(ValueError, "separate"):
            self.t.review()
        with patch.dict(self.t.config["repositories"], {self.t.alias: str(linked)}):
            self.c["repositories"][0]["path"] = str(linked)
            self.c["runs"] = str(self.t.repo / "world")
            self.t.freeze(self.c)
            with self.assertRaisesRegex(ValueError, "separate R5 evidence"):
                self.t.review().preflight()

    def test_ordinary_grant_and_shared_binder(self):
        r = self.t.review()
        ready = r.preflight()
        self.assertEqual(ready["map"], self.t.request["references"][0])
        self.assertEqual(ready["autonomousRound"], "refused")
        self.assertEqual(r.native.build["sourceCommit"], self.manifest["base_commit"])
        self.assertEqual(set(entry.loaded(self.c, r.native.build, self.dlls)), {"Example", "Play"})
        station, request, out = [self.root / x for x in ("station.json", "request.json", "grant.json")]
        config = deepcopy(self.t.config)
        write(request, config.pop("validationGrant")["request"])
        write(station, config)
        self.assertEqual(bind(station, request, out)["requestDigest"], r.request.digest())
        self.assertEqual(entry.read(out), self.t.config)
        visual = self.root / "window-grant.json"
        with patch.dict(self.t.request, audioPolicy="visual_only"):
            write(request, self.t.request)
            bound = bind(station, request, visual)
            self.assertEqual(bound["audioPolicy"], "visual_only")
            self.assertEqual(bound["requestDigest"], self.t.review().request.digest())
            self.assertNotEqual(bound["requestDigest"], r.request.digest())
            self.assertEqual(entry.read(visual), self.t.config)
        self.t.config["stage"]["buildManifest"] = "1" * 64
        with self.assertRaisesRegex(ValueError, "build or grant"):
            self.t.review().preflight()

    def test_stale_same_build_id_or_wrong_loaded_location(self):
        b = entry.validate(self.c)
        alternate = self.root / self.dlls[1].name
        write(alternate, self.dlls[1].read_bytes())
        for paths in (self.dlls[:1], [self.dlls[0], alternate], [*self.dlls, self.dlls[1]]):
            with self.assertRaises(ValueError):
                entry.loaded(self.c, b, paths)
        write(self.dlls[1], b"old DLL, unchanged UBT build ID")
        with self.assertRaisesRegex(ValueError, "product hash"):
            self.t.review().preflight()
        with self.assertRaisesRegex(ValueError, "differs from build"):
            entry.loaded(self.c, b, self.dlls)

    def test_wrong_revision_receipt_map_or_source_module(self):
        c, e = self.c, self.c["entry"]
        with patch.dict(e, modules=["Example"]):
            self.t.freeze(c)
            with self.assertRaisesRegex(ValueError, "source module"):
                self.t.review().preflight()
        with patch.dict(e, map="/Room/Wrong/A"), self.assertRaisesRegex(ValueError, "map mount"):
            entry.validate(c)
        with patch.dict(c["repositories"][0], commit="7"*40), self.assertRaisesRegex(ValueError, "source commit"):
            entry.validate(c)
        write(self.receipt, dict(entry.read(self.receipt), Platform="Linux"))
        with self.assertRaisesRegex(ValueError, "product hash"):
            entry.validate(c)

    def test_round_requires_live_without_controls(self):
        c, e = self.c, self.c["entry"]
        e["scope"] = "round"
        for change in ({}, dict(runtime="live")):
            with patch.dict(e, **change), self.assertRaisesRegex(ValueError, "live runtime"):
                entry.validate(c)
        e.pop("audience")
        e["runtime"] = "live"
        self.t.config["stage"]["controlledFixture"] = False
        self.t.freeze(c)
        self.assertEqual(self.t.review().preflight()["autonomousRound"], "agent_review_required")
        for flag in ("-LobbyTestTrip", "-LobbyReview", "-ExecCmds=StockContest.Review", "-CausalStageIntegration"):
            with patch.dict(e, extra=[flag]), self.assertRaisesRegex(ValueError, "launch options"):
                entry.validate(c)

    def sample(self, scope="window", preroll=False):
        c, sid = self.c, "a"*32
        run = Path(c["runs"]) / ("Trip-" + sid)
        ports, = c["portPairs"]
        service = dict(runtimePID=181, runtimeBirth=182, bridgePID=183, bridgeBirth=184)
        if scope=="round":
            c["entry"].pop("audience")
            c["entry"].update(scope=scope, runtime="live")
            self.t.config["stage"]["controlledFixture"] = False
            self.t.freeze(c)
            service = dict(runtimePID=181, runtimeBirth=182)
        args = entry.argv(c, sid, run, ports)
        self.assertEqual(args[2:5], ["/Room/Maps/A", "-game", "-d3d12"])
        self.assertEqual("-AudienceInput" in args, scope=="window")
        start = dict(instance=sid, processPID=220, processBirth=310, argv=args, freeze=c["freeze"], ports=ports,
                     map=c["pins"]["map"]["path"], services=service)
        build = entry.validate(c)
        # 2026-01-01 UTC. Two calibration anchors plus one real-time module sample.
        epoch = 1767225600
        write(run / "av/qpc-utc.csv", ("qpc_hns,utc_epoch_s,qpc_measurement_span_hns\n"
              f"10000000,{epoch},20\n610000000,{epoch+60},20\n").encode())
        loaded = dict(instance=sid, pid=220, birth=310, modules=entry.loaded(c, build, self.dlls), utc=epoch+(15 if preroll else 9))
        write(run / "loaded.json", loaded)
        release = dict(loaded=loaded, services=deepcopy(service))
        pic = dict(requestedSeconds=60, reportedDuration=60, qpcOrigin100=10000000, qpcEnd100=610000000,
                   pid=220, hwnd=191)
        mapped = 148810000 if preroll else 75000000
        pts = [15000000, *range(235210000 if preroll else 16000000, 600000001, 1000000)]
        self.ledger(run, pic, pts)
        anchor = lambda q: [q, epoch-1+q/1e7, 20]
        gate = dict(instance=sid, pid=220, hwnd=191, map=c["entry"]["map"])
        write(run / "capture-armed.json", dict(gate, qpcAnchor=anchor(5000000)))
        ready = dict(gate, originalLoadComplete=True, qpcAnchor=anchor(mapped))
        write(run / "map-ready.json", ready)
        first = next(i for i, t in enumerate(pts) if t >= mapped)
        with patch.object(capture, "clock_anchor", return_value=anchor(pts[first+10]+20000001)):
            self.assertFalse(capture.signal_ready(run, ready, pts[:first+11], [1]*(first+11)))
        with patch.object(capture, "clock_anchor", return_value=anchor(pts[first+10]+10000)):
            self.assertFalse(capture.signal_ready(run, ready, pts[:first+11], [0]*(first+11)))
            self.assertFalse(capture.signal_ready(run, ready, pts[:first+10], [1]*(first+10)))
            self.assertTrue(capture.signal_ready(run, ready, pts[:first+11], [1]*(first+11)))
        release["evidence"] = dict(cadence=capture.native_window(run, pic, c["entry"]))
        lines = ["LogInit: Command Line: " + " ".join(args[2:]), "Chosen D3D12 Adapter Id = 0",
                 "[2026.01.01-00.00.02:100][  0]LogLoad: LoadMap: /Room/Maps/A?Name=Player",
                 "[2026.01.01-00.00.03:100][  0]LogWorld: Bringing World /Room/Maps/A.A up for play",
                 "[2026.01.01-00.00.06:100][  0]LogGlobalStatus: UEngine::LoadMap Load map complete /Room/Maps/A",
                 "[2026.01.01-00.01.00:200][400]LogExit: Exiting."]
        return self.t.review().native.stage, c, run, start, release, build, lines, pic

    @staticmethod
    def ledger(run, pic, pts):
        write(run / "av/source-video.csv", ("hns,observed_qpc100,emitted,reason\n" +
              "".join(f"{q},{q+100},1,frame\n" for q in pts)).encode())
        if pic is None:
            return
        pic.update(firstVideoQpc100=pts[0], lastVideoQpc100=pts[-1], frames=len(pts), nonBlackFrames=len(pts))
        write(run / "av/delivered-video.csv", ("source_qpc100,byte_offset,length,non_black\n" +
              "".join(f"{q},{i*4},4,1\n" for i,q in enumerate(pts))).encode())

    def test_laptop_load_gap_preserves_raw_frames_and_waits_for_stable_input(self):
        from ue_workspace import Provider
        values = self.sample(preroll=True)
        _, c, run, start, _, _, lines, pic = values
        raw = {p: entry.sha(p) for p in run.rglob("*") if p.is_file()}
        timeline, window, _ = evidence.native_evidence(*values)
        timing = timeline["cadence"]
        self.assertEqual(timing["firstQpc100"] - pic["firstVideoQpc100"], 220210000)
        self.assertEqual(timing["mapReadyQpc100"] - pic["firstVideoQpc100"], 133810000)
        self.assertEqual(timing["prerollFrames"], 1)
        self.assertEqual(timing["maxGapQpc100"], 1000000)
        self.assertEqual(window, [245220000, pic["lastVideoQpc100"]])
        self.assertGreaterEqual(timing["availableSeconds"], 30)
        self.assertEqual(raw, {p: entry.sha(p) for p in raw})
        lines.insert(-1, "[2026.01.01-00.00.56:000][300]LogTemp: Display: LOBBY_CAST_SEALED window=sample")
        self.assertEqual(evidence.native_evidence(*values)[1], [270000000, 570000000])
        for timestamp in ("52:000", "59:500"):
            lines[-2] = f"[2026.01.01-00.00.{timestamp}][300]LogTemp: Display: LOBBY_CAST_SEALED window=sample"
            with self.assertRaisesRegex(ValueError, "window boundary"):
                evidence.native_evidence(*values)
        provider = object.__new__(Provider)
        provider.c = c
        state = dict(run=run, uepid=220, phase="running", id=start["instance"])
        write(run / "av/native-clock.txt", b"220 191 1280 720 10000000 610000000")
        self.assertEqual(provider._snapshot(state)["captureStage"], "recording")
        (run / "capture-ready.json").unlink()
        self.assertTrue(provider._snapshot(state)["mapReady"])
        self.assertNotEqual(provider._snapshot(state)["captureStage"], "recording")
        with self.assertRaises(ValueError):
            capture.native_window(run, pic, c["entry"])

    def test_scoped_reader_keeps_preroll_and_legacy_still_checks_all_frames(self):
        # Simulate only the pipe and codec. Exercise the live gate, raw index and origin writer.
        from struct import pack
        from unittest.mock import MagicMock, Mock
        pts = [15000000, *range(235210000, 600000001, 1000000)]
        binary = self.root / "cpu"
        binary.write_bytes(b"cpu")
        ready = dict(instance="a"*32, pid=220, hwnd=191, map="/Room/Maps/A", qpcAnchor=[148810000,0,0])
        codec, np = Mock(), MagicMock()
        codec.imencode.return_value = (True, memoryview(b"CPU"))
        sig = np.frombuffer.return_value.reshape.return_value.__getitem__.return_value
        sig.std.return_value, sig.max.return_value = 20, 80
        def record(root, native):
            av = root / "av"
            write(root / "map-ready.json", ready)
            def pipe(*args, **kwargs):
                write(av / "native-clock.txt", b"220 191 1280 720 10000000 610000000")
                write(av / "audio-packets.csv", b"CPU recorder ledger")
                self.ledger(root, None, pts)
                return Mock(pid=221, **{"poll.return_value": 0, "wait.return_value": 0})
            data = [pack("<4q",1280,720,10000000,60)]
            for q in pts:
                data.extend([pack("<q",q), b"raw"])
            data.append(pack("<q",-610000000))
            with (patch.dict(sys.modules, cv2=codec, numpy=np), patch.object(capture, "EXPECTED", entry.sha(binary)),
                  patch.object(capture, "window_for", return_value=191), patch.object(capture, "exact", side_effect=data),
                  patch.object(capture, "clock_anchor", side_effect=[(9000000,1,1),(245220000,24.622,1),
                               (610300000,61.13,1),(610400000,61.14,1)]),
                  patch.object(subprocess, "Popen", pipe), patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True)):
                capture.run(binary, 220, 60, av, native)
        root = self.root / "ordinary"
        record(root, dict(mapReady=ready))
        pic = entry.read(root / "av/origin.json")
        self.assertEqual((pic["encoderPID"], pic["recorderExitQpc100"]), (221,610300000))
        self.assertEqual(pic["audioPacketsSHA256"], entry.sha(root / "av/audio-packets.csv"))
        evidence.clock_offsets(root / "av", pic)
        self.assertEqual((root / "av/samples.mjpg").read_bytes(), b"CPU"*len(pts))
        self.assertEqual(pic["frames"], len(pts))
        self.assertEqual(capture.native_window(root, pic, self.c["entry"])["firstQpc100"], pts[1])
        with self.assertRaisesRegex(ValueError, "8 fps|gap"):
            record(self.root / "legacy", None)

    def test_post_map_stalls_short_tail_and_slow_frames_fail(self):
        _, c, run, _, _, _, _, pic = self.sample()
        pts = list(range(15000000, 600000001, 1000000))
        # No later good sequence may hide a post-map gap, even before the first stable prefix.
        for bad, reason in (([q for q in pts if not 75000000 < q < 96000000], "gap"),
                            ([q for q in pts if not 95000000 < q < 116000000], "gap"),
                            (pts[:85]+pts[85::2], "8 fps"), (pts[:-11], "final")):
            self.ledger(run, pic, bad)
            with self.assertRaisesRegex(ValueError, reason):
                capture.native_window(run, pic, c["entry"])
        # 5 fps inside play, 10 fps elsewhere. The entire post-map average still exceeds 8 fps.
        self.ledger(run, pic, [q for q in pts if not 120000000 < q < 220000000 or q % 2000000 == 0])
        self.assertGreater(capture.native_window(run, pic, c["entry"])["fps"], 8)
        with self.assertRaisesRegex(ValueError, "8 fps"):
            capture.native_window(run, pic, c["entry"], [120000000,220000000])
        self.ledger(run, pic, pts)
        with self.assertRaisesRegex(ValueError, "span"):
            capture.native_window(run, pic, dict(c["entry"], minSeconds=52))
        pic["qpcEnd100"] = 380000000
        self.ledger(run, pic, pts[:366])
        with self.assertRaisesRegex(ValueError, "span"):
            capture.native_window(run, pic, dict(c["entry"], minSeconds=1))

    def test_natural_round_first_action_to_settlement_must_be_in_stable_capture(self):
        values = self.sample("round", preroll=True)
        _, _, _, _, _, _, lines, pic = values
        rid = "8"*32
        def event(stamp, msg):
            return f"[2026.01.01-00.00.{stamp}:000][  1]LogTemp: Display: {msg}"
        lines[4:4] = [event("04", f"STOCK_START round={rid} agents=4 bars=24"),
                      event("05", f"STAGE_STARTED stage=example round={rid} cast=4")]
        lines[-1:-1] = [event("26", "STOCK_OPENING remaining=60.000"), event("28", "STOCK_READY remaining=59.000"),
                        event("55", f"STOCK_FINAL round={rid} scores=1,2,3,4")]
        timeline, period, _ = evidence.native_evidence(*values)
        self.assertEqual(period, [270000000, 560000000])
        self.assertEqual(timeline["roundId"], rid)
        self.assertGreater(period[0], pic["firstVideoQpc100"])
        original = lines.copy()
        for i, change in ((-4,event("18","STOCK_OPENING remaining=60")),  # in the loading stall
                          (-4,event("23","STOCK_OPENING remaining=60")),  # before stability
                          (-4,event("26","STOCK_READY remaining=60")),
                          (-2,event("59",f"STOCK_FINAL round={rid}")),
                          (-2,event("55","STOCK_REVIEW complete=1")),
                          (-2,event("55","STOCK_FINAL round="+"7"*32)), (-2,"")):
            lines[:] = original
            lines[i] = change
            with self.subTest(change=change), self.assertRaises(ValueError):
                evidence.native_evidence(*values)
        lines[:] = [s for s in original if "STOCK_" not in s]
        with self.assertRaises(ValueError):
            evidence.native_evidence(*values)
        policy = "CAUSAL_STAGE_AGENT_AUTONOMY_POLICY phase=round."
        lines[-1:-1] = [event("26", policy+"running enabled=1 agents=4 owner=ue"),
                        event("55", policy+"completed enabled=0 agents=4 owner=ue")]
        self.assertEqual(evidence.native_evidence(*values)[1], period)
        lines[-2] = event("55", policy+"failed enabled=0 agents=4 owner=ue")
        with self.assertRaises(ValueError):
            evidence.native_evidence(*values)

    def test_gate_identity_calibration_and_source_ledger_are_required(self):
        values = self.sample()
        run = values[2]
        clock = run / "av/qpc-utc.csv"
        original = clock.read_bytes()
        header, first, last = original.splitlines()
        for a, b in ((first, first), (last, first), (first.replace(b"10000000,", b"10000001,"), last),
                     (first, last.replace(b"610000000,", b"609999999,"))):
            write(clock, b"\n".join([header,a,b])+b"\n")
            with self.assertRaisesRegex(ValueError, "calibration"):
                evidence.native_evidence(*values)
        write(clock, original)
        for name in ("capture-armed", "capture-ready", "map-ready"):
            path = run / (name + ".json")
            row = entry.read(path)
            for change in (dict(pid=42), dict(hwnd=55), dict(qpcAnchor=[12000000,1767225609,5])):
                write(path, dict(row, **change))
                with self.assertRaises(ValueError):
                    evidence.native_evidence(*values)
            write(path, row)
        with (run / "av/source-video.csv").open("a") as f:
            f.write("600000001,600000002,1,frame\n")
        with self.assertRaisesRegex(ValueError, "frame clocks"):
            evidence.native_evidence(*values)

    def silent_window(self, drain=False):
        from mux_scoped import SPEC
        from ue_workspace import Provider
        values = self.sample(preroll=True)
        _, c, run, start, _, _, _, pic = values
        av = run / "av"
        pic.update(source="HWND-only WGC + target-process tree WASAPI loopback", recorderSHA256=capture.EXPECTED,
                   width=160, height=96)
        write(av / "native-clock.txt", b"220 191 160 96 10000000 610000000")
        packets = ["qpc100,device_frame,frames,flags,byte_offset,observed_qpc100"]
        count = 5942 if drain else 5900
        for i in range(count):
            t = 10000000 + i*100000 + (5950000 if i>=100 else 0)
            stamp = t+100001 if i<5940 else pic["qpcEnd100"]+(165003,248735)[i-5940]
            packets.append(f"{t},0,480,0,{i*1920},{stamp}")
        write(av / SPEC["index"], ("\n".join(packets)+"\n").encode())
        write(av / SPEC["pcm"], b"\x01\x00"*(960*count))
        if drain:
            pic.update(encoderPID=221, recorderExitQpc100=610270000, audioPacketsSHA256=entry.sha(av/SPEC["index"]))
            write(av / "qpc-utc.csv", b"qpc_hns,utc_epoch_s,qpc_measurement_span_hns\n"
                  b"10000000,1767225600,20\n610400000,1767225660.04,20\n")
        write(av / "origin.json", pic)
        provider = object.__new__(Provider)
        provider.c = c
        state = dict(run=run, uepid=220, phase="finished", id=start["instance"], returncode=0)
        return values, provider, state

    def test_silent_native_capture_cannot_be_waived_by_text_or_extra_grant_fields(self):
        from mux_scoped import SPEC
        self.c["audio"] = SPEC
        self.t.freeze(self.c)
        values, provider, state = self.silent_window()
        _, c, run, start, _, _, _, _ = values
        for target in (self.t.config, self.t.config["validationGrant"], self.t.config["stage"]):
            with patch.dict(target, audioPolicy="visual_only"), self.assertRaises(ValueError):
                stdio.ReportValidator.model_validate(self.t.config)
        reviewer = self.t.review()
        with self.assertRaisesRegex(ValueError, "grant"):
            reviewer.invoke(stdio.WorkRequest(**self.t.request, audioPolicy="visual_only"), "init")
        for scope, criterion in (("window","visual-only"), ("window","audible events"), ("round","visual-only")):
            with self.subTest(scope=scope, criterion=criterion), patch.dict(c["entry"], scope=scope):
                with self.assertRaisesRegex(ValueError, "grant"):
                    reviewer.check(reviewer.request.model_copy(update=dict(criteria=[criterion])))
                snapshot = provider._snapshot(state)
                self.assertEqual(snapshot["state"], "silent_window" if scope == "window" else "evidence_error")
                observed = snapshot["evidence"]["audio"]
                self.assertTrue(observed["physicalIntegrity"])
                self.assertFalse(observed["nonSilent"])
                self.assertEqual(observed["preRollDefects"][0]["deltaQpc100"], 5950000)
                with patch.dict(self.t.request, criteria=[criterion]):
                    native = self.t.review().native
                    native.started, native.instance, native.lease = start, start["instance"], {}
                    native.workspace = unittest.mock.Mock()
                    native.workspace.call.return_value = snapshot
                    with self.assertRaisesRegex(ValueError, "peakS16=1"):
                        native.poll()
        self.assertEqual(provider._snapshot(dict(state, mediaError="failed"))["state"], "evidence_error")
        index = run / "av" / SPEC["index"]
        index.write_bytes(index.read_bytes().replace(b"315950000,", b"315950001,"))
        self.assertEqual(provider._snapshot(state)["state"], "evidence_error")
        (run / "av" / SPEC["pcm"]).unlink()
        self.assertEqual(provider._snapshot(state)["state"], "evidence_error")

    def test_visual_only_requires_native_window_on_grant_and_release(self):
        self.t.request["audioPolicy"] = "visual_only"
        review = self.t.review()
        self.assertEqual(review.preflight()["audioPolicy"], "visual_only")
        strict = stdio.WorkRequest(**dict(self.t.request, audioPolicy="required"))
        for op in ("init", "validate", "deliver", "cancel"):
            with self.assertRaisesRegex(ValueError, "grant"):
                review.invoke(strict, op)
        for kind, scope in (("native", "round"), ("preview", "window"), ("gold", "window"), ("glass", "window")):
            with self.subTest(kind=kind, scope=scope), patch.dict(self.c["entry"], kind=kind, scope=scope):
                self.t.freeze(self.c)
                with self.assertRaisesRegex(ValueError, "native validation window"):
                    self.t.review().preflight()
                with self.assertRaisesRegex(ValueError, "native validation window"):
                    evidence.verify(None, self.c, None, None, None, None, request=review.request)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for decoded QPC audit")
    def test_visual_only_silent_window_verified_through_signed_git_report(self):
        from io import BytesIO
        from PIL import Image
        from mux_scoped import SPEC
        c, sid = self.c, "a"*32
        if not os.environ.get("STUDIO_TEST_R5_RECORDER"):
            recorder = c["pins"]["recorder"]
            recorder["sha256"] = capture.EXPECTED
            self.enterContext(patch("validation.native.digest", side_effect=lambda p:
                              capture.EXPECTED if p == Path(recorder["path"]) else evidence.digest(p)))
        ffmpeg = Path(os.environ["STUDIO_TEST_FFMPEG"]).resolve()
        c["pins"]["ffmpeg"] = dict(path=str(ffmpeg), sha256=entry.sha(ffmpeg))
        c["audio"] = SPEC
        self.t.freeze(c)
        self.t.request["audioPolicy"] = "visual_only"
        review = self.t.review()
        self.addCleanup(review.close)
        req = review.request
        # Stand in only for the UE job and services. Exercise the release, PCM audit, mux and decode.
        with patch("validation.native.Workspace") as workspace:
            client = workspace.return_value
            ready = dict(mode="Validate", id=sid, access="test", freeze=c["freeze"], profile=c["profile"],
                         ports=c["portPairs"][0])
            client.call.return_value = dict(state="ready", instance=sid, workspace=ready)
            admission = stdio.Admission.model_validate(review.invoke(req, "init")["admission"])
        admission.verify(review.key.public_key(), req)
        values, provider, state = self.silent_window(drain=True)
        stage, _, run, start, original, build, lines, pic = values
        av, receipt = run / "av", Path(c["receipts"]) / sid
        start.update(state="started", nativeMediaDir=str(av), log=str(run / "Trip.log"))
        client.call.side_effect = [dict(state="ready", instance=sid), start]
        self.assertEqual(review.invoke(req, "validate")["state"], "running")
        write(receipt / "started.json", start)
        lines.insert(-1, "[2026.01.01-00.00.56:000][300]LogTemp: Display: LOBBY_CAST_SEALED window=sample")
        write(run / "Trip.log", "\n".join(lines).encode())
        buf = BytesIO()
        Image.new("RGB", (160, 96), "blue").save(buf, "JPEG")
        frame = buf.getvalue()
        write(av / "samples.mjpg", frame*pic["frames"])
        index = av / "delivered-video.csv"
        header, *rows = index.read_text().splitlines()
        write(index, (header+"\n"+"".join(f"{row.split(',')[0]},{i*len(frame)},{len(frame)},1\n"
              for i, row in enumerate(rows))).encode())
        raw = {p: entry.sha(p) for p in av.iterdir()}
        state.update(job=None, st=unittest.mock.Mock(), receipt=receipt, token="test", p=None,
                     services=original["services"], loaded=original["loaded"])
        provider.closed = {}
        snapshot = provider._snapshot(state)
        with patch("ue_workspace.services", return_value=state["services"]):
            release = provider._release(state, "agent_release")
        self.assertEqual(release["state"], "silent_window")
        for change in (dict(state="evidence_error"), dict(evidenceError="other failure"), dict(nativePID=9),
                       dict(state="finished"), dict(returnCode=1), dict(released=False)):
            with patch.dict(release, **change), self.assertRaises(ValueError):
                write(receipt / "release.json", release)
                evidence.verify(stage, c, run, start, release, None, build, request=req)
        for change in (dict(physicalIntegrity=False), dict(observed=True), dict(peakS16=81), dict(readyQpc100=1),
                       dict(drainPackets=[])):
            with patch.dict(release["evidence"]["audio"], **change), self.assertRaises(ValueError):
                write(receipt / "release.json", release)
                evidence.verify(stage, c, run, start, release, None, build, request=req)
        write(receipt / "release.json", release)
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            evidence.verify(stage, c, run, start, release, None, build)
        # Even a newly hashed receipt cannot make a missing native packet or wrong clock valid.
        for path, old, bad in ((av / SPEC["index"], b"315950000,", b"315950001,"),
                               (av / "native-clock.txt", b"220 191", b"220 192")):
            data = path.read_bytes()
            row = release["files"]["av/" + path.name]
            write(path, data.replace(old, bad))
            with patch.dict(row, sha256=entry.sha(path)), self.assertRaises(ValueError):
                write(receipt / "release.json", release)
                evidence.verify(stage, c, run, start, release, None, build, request=req)
            write(path, data)
        write(receipt / "release.json", release)
        client.call.side_effect = [snapshot, release]
        result = review.invoke(req, "validate")
        self.assertEqual(result["audioPolicy"], "visual_only")
        self.assertIsNone(result["productVerdict"])
        self.assertEqual(result["decisions"], [])
        audio = result["programAudio"]
        self.assertTrue(audio["physicalIntegrity"])
        self.assertFalse(audio["nonSilent"])
        self.assertFalse(audio["observed"])
        self.assertEqual(audio["windowQpc100"], [270000000, 570000000])
        self.assertEqual([r["afterStopQpc100"] for r in audio["drainPackets"]], [165003,248735])
        self.assertEqual((audio["peakS16"], audio["aboveThresholdWindowFrames"]), (1, 0))
        self.assertEqual(audio["preRollDefects"][0]["deltaQpc100"], 5950000)
        self.assertEqual(raw, {p: entry.sha(p) for p in raw})
        with self.assertRaisesRegex(ValueError, "each criterion"):
            review.invoke(req, "deliver", [])
        decision = stdio.Decision(criterion=req.criteria[0], passed=False, reason="CPU fixture only")
        signed = stdio.Inspection.model_validate(review.invoke(req, "deliver", [decision])["receipt"])
        signed.verify(review.key.public_key(), req)
        ref = signed.artifacts[0].ref
        body = review.repo.read(ref.file, ref.version)
        self.assertEqual(sha256(body).hexdigest(), signed.artifacts[0].sha256)
        report = json.loads(body)
        self.assertEqual(report["requestDigest"], admission.requestDigest)
        self.assertEqual(report["observations"]["audioPolicy"], "visual_only")
        self.assertEqual(report["observations"]["programAudio"], audio)
        self.assertTrue(report["observations"]["decodedMovie"]["fullyDecoded"])
        self.assertEqual(report["observations"]["decodedMovie"]["insertedGapFrames"], 0)
        self.assertEqual(report["observations"]["decodedMovie"]["excludedTailFrames"], 720)
        retained = (av / SPEC["pcm"]).read_bytes()[24000*4:-720*4]
        self.assertEqual(report["observations"]["decodedMovie"]["decodedPCMSHA256"], sha256(retained).hexdigest())

    def test_pid_build_and_raw_timeline_cannot_be_relabelled(self):
        values = self.sample()
        _, _, run, start, release, _, lines, pic = values
        timeline, window, facts = evidence.native_evidence(*values)
        self.assertEqual(window, [85010000, 600000000])
        self.assertEqual(timeline["spanSeconds"], 58.5)
        self.assertEqual(facts["loadedModules"]["Play"], entry.sha(self.dlls[1]))
        self.assertNotIn("terminalUtc", timeline)
        for flag in ("-LobbyReview", "-LobbyTestTrip", "-ExecCmds=StockContest.Review", "-CausalStageIntegration"):
            lines[0] += " " + flag
            with self.assertRaisesRegex(ValueError, "command differs"):
                evidence.native_evidence(*values)
            lines[0] = lines[0].removesuffix(" " + flag)
        for changes in (dict(processBirth=5), dict(processPID=4), dict(argv=start["argv"]+["-NoSound"]),
                        dict(services=dict(start["services"], bridgePID=7))):
            with patch.dict(start, **changes), self.assertRaises(ValueError):
                evidence.native_evidence(*values)
        with patch.dict(pic, lastVideoQpc100=290000000), self.assertRaisesRegex(ValueError, "frame clocks"):
            evidence.native_evidence(*values)
        for change in (dict(pid=321), dict(birth=321), dict(modules={}), dict(utc=1),
                       dict(modules=dict(facts["loadedModules"], Play="0"*64))):
            with patch.dict(release["loaded"], **change), self.assertRaises(ValueError):
                write(run / "loaded.json", release["loaded"])
                evidence.native_evidence(*values)

    def test_native_report_uses_original_receipts_and_agent_decision(self):
        # The only mocked boundaries are the GPU workspace and the final media decoders.
        outputs = self.t.request["outputs"]
        outputs.append(dict(outputs[0], file="world/Tests/RuleTest.cpp"))
        stage, c, run, start, release, build, lines, pic = self.sample()
        pid, sid = start["processPID"], start["instance"]
        start.update(state="started", nativeMediaDir=str(run / "av"), log=str(run / "Trip.log"))
        av = run / "av"
        pic.update(pid=pid, hwnd=191, width=1280, height=720,
                   recorderSHA256=c["pins"]["recorder"]["sha256"])
        write(av / "origin.json", pic)
        write(av / "native-clock.txt", b"220 191 1280 720 10000000 610000000")
        for name in ("samples.mjpg", "process-pcm.s16", "audio-packets.csv"):
            write(av / name, b"CPU placeholder, never accepted by a real decoder")
        write(run / "Trip.log", chr(10).join(lines).encode())
        files = {p.relative_to(run).as_posix(): dict(path=str(p), sha256=entry.sha(p), bytes=p.stat().st_size)
                 for p in run.rglob("*") if p.is_file()}
        audio = dict(physicalIntegrity=True, observed=True, nonSilent=True, peakS16=500, preRollDefects=[], drainPackets=[],
                     readyQpc100=release["evidence"]["cadence"]["readyQpc100"],
                     windowQpc100=[release["evidence"]["cadence"]["readyQpc100"], pic["lastVideoQpc100"]])
        release.update(state="finished", released=True, returnCode=0, instance=sid, nativePID=pid,
                       evidence=dict(release["evidence"], picture=pic, audio=audio), files=files)
        records = Path(c["receipts"]) / sid
        write(records / "started.json", start)
        write(records / "release.json", release)
        with self.assertRaisesRegex(ValueError, "build evidence"):
            evidence.verify(stage, c, run, start, release, None)
        with self.assertRaisesRegex(ValueError, "process audio"):
            evidence.verify(stage, c, run, start, release, None, build)
        with patch.dict(release, loaded=dict(release["loaded"], pid=1)):
            with self.assertRaisesRegex(ValueError, "unconfirmed R5 release"):
                evidence.verify(stage, c, run, start, release, None, build)
        review = self.t.review()
        req = review.request
        self.addCleanup(review.close)
        review.native.preflight(stdio_observe(review.inputs, req))
        review.native.instance, review.native.run = sid, run
        review.instance = sid
        review.init_result = dict(files=list(stdio_observe(review.inputs, req)))
        review.native.started = start
        client = unittest.mock.Mock()
        review.native.workspace, review.native.lease = client, dict(instance=sid)
        client.call.return_value = release
        real = evidence.audit
        def audit(stage, name):
            if name == "scoped_audio":
                return unittest.mock.Mock(verify_audio=lambda *args: audio)
            if name == "movie_audit":
                return unittest.mock.Mock(validate_movie=lambda *args: dict(fullyDecoded=True))
            return real(stage, name)
        def mux(*args):
            write(av / "review.mp4", b"CPU only")
            write(av / "mux.json", dict(audio=audio))
        def wrong_mux(*args):
            write(av / "mux.json", dict(audio=dict(audio, readyQpc100=1)))
        with patch("validation.evidence.audit", audit), self.assertRaisesRegex(ValueError, "mux changed"):
            evidence.verify(stage, c, run, start, release, wrong_mux, build)
        pcm = av / "process-pcm.s16"
        original = pcm.read_bytes()
        def swapped_pcm(*args):
            mux(*args)
            write(pcm, bytes(len(original)))
        with patch("validation.evidence.audit", audit), self.assertRaisesRegex(ValueError, "changed during movie audit"):
            evidence.verify(stage, c, run, start, release, swapped_pcm, build)
        write(pcm, original)
        with patch("validation.evidence.audit", audit), patch("validation.native.mux", mux):
            result = review.invoke(req, "validate")
        self.assertEqual(result["mode"], "native-window")
        self.assertEqual(result["decisions"], [])
        self.assertIsNone(result["productVerdict"])
        self.assertEqual(result["autonomousRound"], "refused")
        self.assertTrue(result["controlledFixture"])
        self.assertEqual(result["loadedModules"], release["loaded"]["modules"])
        write(records / "release.json", dict(release, nativePID=3))
        with self.assertRaisesRegex(ValueError, "receipts changed"):
            review.current()
        write(records / "release.json", release)
        write(run / "Trip.log", b"other recording")
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            review.current()
        write(run / "Trip.log", chr(10).join(lines).encode())
        decision = stdio.Decision(criterion=req.criteria[0], passed=False, reason="CPU test only")
        receipt = review.invoke(req, "deliver", [decision])["receipt"]
        inspection = stdio.Inspection.model_validate(receipt)
        inspection.verify(review.key.public_key(), req)
        self.assertEqual([r.ref.model_dump() for r in inspection.files], outputs + self.t.request["references"])
        ref = inspection.artifacts[0].ref
        report = json.loads(review.repo.read(ref.file, ref.version))
        self.assertEqual(report["observations"]["nonRuntimeTests"], [report["files"][1]])
        self.assertEqual(report["files"][1]["sha256"], sha256(b"int main() {}\n").hexdigest())

    @unittest.skipUnless(os.name == "nt", "Windows process ownership")
    def test_cpu_job_reads_actual_pid_module_table(self):
        from ue_workspace import base_env
        exe = Path(sys._base_executable).resolve()
        job = win_owner.Job([exe, "-I", "-B", "-c", "import time; time.sleep(25)"], self.root, base_env())
        self.addCleanup(job.close)
        with win_owner.resident_process(job.pid) as (born, _):
            self.assertGreater(born, 0)
            self.assertTrue(job.owns(job.pid))
            paths = win_owner.process_info(job.pid)
            self.assertEqual(Path(paths[0]).resolve(), exe)
            self.assertTrue(any(p.lower().endswith(".dll") for p in paths))
            with self.assertRaises(subprocess.CalledProcessError):
                win_owner.process_info(job.pid, live=True)
        job.close()
        with self.assertRaises(ValueError):
            with win_owner.resident_process(job.pid):
                self.fail("job still running")
