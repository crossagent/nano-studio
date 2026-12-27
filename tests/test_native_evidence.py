"""Synthetic rejection probes only. Never launch a runtime or issue a native signature."""
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from validation.evidence import check_capture, check_log, check_round


class NativeEvidence(unittest.TestCase):
    def setUp(self):
        self.stage = SimpleNamespace(level="/Example/Map", stage="example", players=1)
        self.binding = {"instance": "a" * 32}
        rid = "b" * 32
        self.facts = dict(binding=self.binding, round=rid, players=["actor"], runtime="autonomous",
                          fixture=False, technicalErrors=[], naturalTerminal=True, released=True)
        row = dict(round=rid, player="actor")
        self.audit = dict(instance=self.binding["instance"], round=rid, players={"actor": dict(
            session="first", closed=True, decision=dict(row, command="move", modelTrace="trace"),
            receipt=dict(row, command="move", terminal=True))})
        self.results = dict(instance=self.binding["instance"], round=rid, endCause="goal", sealed=True,
                            players={"actor": dict(row, score=0, outcome="complete")}, mechanismTimeline=[1])

    def test_round(self):
        check_round(self.stage, self.binding, self.facts, self.audit, self.results)
        for change in (dict(runtime="controlled"), dict(fixture=True), dict(naturalTerminal=False),
                       dict(binding={}), dict(technicalErrors=["fault"]), dict(round="0" * 32)):
            with self.assertRaises(ValueError):
                check_round(self.stage, self.binding, dict(self.facts, **change), self.audit, self.results)
        for change in (dict(command="foreign"), dict(round="c" * 32), dict(terminal=False)):
            audit = deepcopy(self.audit)
            audit["players"]["actor"]["receipt"].update(change)
            with self.assertRaises(ValueError):
                check_round(self.stage, self.binding, self.facts, audit, self.results)
        with self.assertRaises(ValueError):
            check_round(self.stage, self.binding, self.facts, self.audit, dict(self.results, sealed=False))

    def test_log(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ue.log"
            data = "\n".join(["LogInit: Command Line: -game -ValidationRun=" + self.binding["instance"],
                              "LogLoad: LoadMap: /Example/Map",
                              "LogWorld: Bringing World /Example/Map.Map up for play",
                              "STAGE_STARTED stage=example round=" + self.facts["round"] + " cast=1",
                              "LogExit: Exiting."])
            path.write_text(data)
            check_log(self.stage, self.facts, path)
            for bad in (data + "\nSTAGE_STARTED", data.replace("/Example", "/Other", 1),
                        data.replace("-game", "-game -ExecCmds=QUIT"), data.replace("cast=1", "cast=2")):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    check_log(self.stage, self.facts, path)

    def test_physical_capture(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "delivered-video.csv").write_text("source_qpc100\n100\n200100\n")
            pcm = root / "audio.pcm"
            pcm.write_bytes(b"\x00\x01" * 1920)
            index = root / "packets.csv"
            valid = "qpc100,frames,offset,device_frame,flags\n100,480,0,0,0\n100100,480,1920,480,0\n"
            index.write_text(valid)
            capture = dict(frames=2, windowQpc100=[100, 200100])
            self.assertEqual(check_capture(root, capture), [100, 200100])
            for bad in (valid.replace("100100", "120100"), valid.replace("1920,480", "1920,481"),
                        valid.replace("1920,480,0", "1920,480,1")):
                index.write_text(bad)
                with self.assertRaises(ValueError):
                    check_capture(root, capture)
            index.write_text(valid)
            pcm.write_bytes(bytes(3840))
            with self.assertRaises(ValueError):
                check_capture(root, capture)
