"""R5 evidence binding probes. No UE, process recording or real decisions."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from validation.evidence import clock_matches, programme, verify


class NativeEvidence(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.picture = dict(pid=32, hwnd=400, width=1280, height=720, qpcOrigin100=5, qpcEnd100=12000000,
                            firstVideoQpc100=100, lastVideoQpc100=10001000)

    def test_clock(self):
        path = self.root / "native-clock.txt"
        text = "pid hwnd width height zero end\n32 0x190 1280 720 5 12000000\n"
        path.write_text(text)
        clock_matches(self.root, self.picture)
        native = "32 400 1280 720 5 12000000\n"
        path.write_text(native)
        clock_matches(self.root, self.picture)
        for bad in (text.replace("32", "33"), text.replace("0x190", "0x191"), text + text,
                    native.replace("400", "401"), native.replace("32", "33"), native + native,
                    native.replace("12000000", "12000001"), native.replace(" 720", "")):
            path.write_text(bad)
            with self.assertRaises(ValueError):
                clock_matches(self.root, self.picture)

    def test_programme(self):
        index = self.root / "qpc-utc.csv"
        data = "qpc_measurement_span_hns,utc_epoch_s,qpc_hns\n50,10,0\n100,11,10000000\n"
        index.write_text(data)
        event = dict(firstUtc=10.01, programmeEndUtc=11)
        self.assertEqual(programme(self.root, event, self.picture)[1], 10000000)
        for change in (dict(firstUtc=9.8), dict(programmeEndUtc=11.5)):
            with self.assertRaisesRegex(ValueError, "span"):
                programme(self.root, dict(event, **change), self.picture)
        for bad in (data.replace("100,11", "100,12"), data.replace("100,11", "250001,11"), data + data):
            index.write_text(bad)
            with self.assertRaises(ValueError):
                programme(self.root, event, self.picture)

    def test_release(self):
        start = dict(instance="a" * 32, processPID=32)
        release = dict(state="finished", instance=start["instance"], released=True, nativePID=32, returnCode=0)
        for change in (dict(state="failed"), dict(released=False), dict(nativePID=33),
                       dict(instance="b" * 32), dict(returnCode=1)):
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                verify(None, dict(receipts=str(self.root)), self.root, start, dict(release, **change), None)
