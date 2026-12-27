"""R5 evidence binding probes. No UE, process recording or real decisions."""
import array
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = Path(os.environ.get("STUDIO_TEST_R5", ROOT / "ops/providers/ue/r5"))
sys.path[:0] = [str(Path(os.environ.get("STUDIO_TEST_PACKAGED_APP", ROOT)) / "mcp"), str(KIT)]
from validation.evidence import clock_matches, clock_offsets, programme, verify
from mux_scoped import SPEC
from scoped_audio import verify_audio
from scoped_capture import EXPECTED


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

    def test_zero_position_requires_native_packet_evidence(self):
        pic = dict(self.picture, firstVideoQpc100=100000, lastVideoQpc100=300000,
                   recorderSHA256=EXPECTED,
                   source="HWND-only WGC + target-process tree WASAPI loopback")
        (self.root / "native-clock.txt").write_text("32 400 1280 720 5 12000000\n")
        (self.root / "raw").write_bytes(array.array("h", [250] * 1920).tobytes())
        cfg = dict(pcm="raw", index="ix", format="s16le", channels=2, rate=48000, sampleBits=16,
                   qpcColumn="qpc100", countColumn="frames", offsetColumn="byte_offset")
        def verify(row):
            (self.root / "ix").write_text("qpc100,device_frame,frames,flags,byte_offset,observed_qpc100\n"
                                          "100000,0,480,0,0,210000\n" + row + "\n")
            return verify_audio(self.root, cfg, pic)
        good = "200000,0,480,0,1920,310000"
        result = verify(good)
        self.assertTrue(result["observed"])
        self.assertFalse(result["devicePositionVerified"])
        for bad in (good.replace("200000", "200001"), good.replace("310000", "200001"),
                    good.replace("480,0", "480,4"), good.replace("1920", "1916")):
            self.assertFalse(verify(bad)["observed"])
        (self.root / "raw").write_bytes(array.array("h", [1] * 1920).tobytes())
        for packet in (good, good.replace("200000,0,", "200000,480,")):
            result = verify(packet)
            self.assertFalse(result["observed"])
            self.assertFalse(result["nonSilent"])
            self.assertEqual(result["peakS16"], 1)
            self.assertIn("peakS16=1", result["reason"])
        (self.root / "raw").write_bytes(array.array("h", [250]*960 + [1]*960).tobytes())
        self.assertTrue(verify(good)["observed"])
        programme_audio = verify_audio(self.root, cfg, pic, [200000,300000])
        self.assertEqual(programme_audio["peakS16"], 1)
        self.assertFalse(programme_audio["observed"])

    def packets(self, gaps, level=250, positioned=False, count=500, start=10000000):
        av = self.root / "av"
        av.mkdir(exist_ok=True)
        t = start
        index = ["qpc100,device_frame,frames,flags,byte_offset,observed_qpc100"]
        for i in range(count):
            t += gaps.get(i, 0)
            index.append(f"{t},{i*480 if positioned else 0},480,0,{i*1920},{t+100001}")
            t += 100000
        pic = dict(self.picture, width=160, height=96, qpcOrigin100=start, qpcEnd100=t,
                   firstVideoQpc100=start, lastVideoQpc100=t-1000000, recorderSHA256=EXPECTED,
                   source="HWND-only WGC + target-process tree WASAPI loopback")
        (av / "native-clock.txt").write_text(f"32 400 160 96 {start} {t}\n")
        (av / SPEC["index"]).write_text("\n".join(index)+"\n")
        (av / SPEC["pcm"]).write_bytes(array.array("h", [level]*960).tobytes()*count)
        return av, pic, [start+30000000, pic["lastVideoQpc100"]]

    def test_3f6_reported_silent_programme_spans(self):
        # Reproduce the measured offsets, gaps and durations with disposable packets, never old receipts.
        for ms, ticks, frames in ((595, 716400000, 3438720), (457, 741900000, 3561120), (459, 739500000, 3549600)):
            with self.subTest(gap_ms=ms):
                av, pic, _ = self.packets({650: ms*10000}, 1, count=9000, start=99988769)
                end = pic["lastVideoQpc100"]
                audio = verify_audio(av, SPEC, pic, [end-ticks, end])
                self.assertTrue(audio["physicalIntegrity"])
                self.assertFalse(audio["nonSilent"])
                self.assertEqual((audio["peakS16"], audio["windowSampleFrames"], audio["maxGapQpc100"]), (1, frames, 0))
                self.assertEqual(audio["preRollDefects"], [dict(qpc100=164988769+ms*10000,
                                 deltaQpc100=ms*10000, deviceDeltaFrames=0, flags=0, byteOffset=1248000)])

    def test_pcm_declaration_requires_exact_integers(self):
        av, pic, window = self.packets({})
        for field in ("rate", "channels", "sampleBits"):
            n = SPEC[field]
            for invalid in (n+.5, float(n), str(n), True, None):
                with self.subTest(field=field, value=invalid):
                    audio = verify_audio(av, dict(SPEC, **{field:invalid}), pic, window)
                    self.assertFalse(audio["physicalIntegrity"])
                    self.assertIn("format", audio["reason"])

    def test_stop_and_bounded_recorder_drain(self):
        # Synthetic 10 ms packets. Reproduce the two measured late receipt times relative
        # to the video trailer. Only the tail is loud, and neither packet can count as signal.
        av, pic, window = self.packets({}, 1, count=502)
        index, pcm = av / SPEC["index"], av / SPEC["pcm"]
        rows = index.read_text().splitlines()
        stop = 60000000
        pic.update(qpcEnd100=stop, qpcLimit100=61000000, encoderPID=33, recorderExitQpc100=stop+260000)
        (av / "native-clock.txt").write_text("32 400 160 96 10000000 61000000\n")
        pcm.write_bytes(pcm.read_bytes()[:-3840] + b"\xff\x7f"*1920)
        def receipts(t1=165003, t2=248735, sample=stop):
            rows[-2] = f"{sample},0,480,0,{500*1920},{stop+t1}"
            rows[-1] = f"{sample+100000},0,480,0,{501*1920},{stop+t2}"
            index.write_text("\n".join(rows)+"\n")
            return sha256(index.read_bytes()).hexdigest()
        pic["audioPacketsSHA256"] = receipts()
        raw = {p: sha256(p.read_bytes()).digest() for p in av.iterdir()}
        audio = verify_audio(av, SPEC, pic, window)
        self.assertTrue(audio["physicalIntegrity"], audio)
        self.assertEqual([p["afterStopQpc100"] for p in audio["drainPackets"]], [165003,248735])
        self.assertEqual(audio["sampleFrames"], 502*480)
        self.assertEqual((audio["peakS16"], audio["maxGapQpc100"], audio["observed"]), (1,0,False))
        self.assertEqual(raw, {p:sha256(p.read_bytes()).digest() for p in raw})
        for changes in (dict(pid=34), dict(hwnd=401), dict(encoderPID=32), dict(encoderPID=0),
                        dict(recorderExitQpc100=stop+248734), dict(recorderExitQpc100=None),
                        dict(audioPacketsSHA256="a"*64), dict(recorderSHA256="b"*64)):
            with self.subTest(change=changes):
                self.assertFalse(verify_audio(av,SPEC,dict(pic,**changes),window)["physicalIntegrity"])
        unbound = {k:v for k,v in pic.items() if k not in ("recorderExitQpc100","audioPacketsSHA256")}
        self.assertFalse(verify_audio(av,SPEC,unbound,window)["physicalIntegrity"])
        receipts(t2=248736)
        self.assertIn("changed packet", verify_audio(av,SPEC,pic,window)["reason"])
        for changes in (dict(t2=300001),dict(t2=90000000),dict(t2=165002),dict(t2=199999),dict(sample=stop+1)):
            bad = dict(pic, audioPacketsSHA256=receipts(**changes), recorderExitQpc100=stop+100000000)
            with self.subTest(change=changes):
                self.assertFalse(verify_audio(av,SPEC,bad,window)["physicalIntegrity"])
        # The first late sample starts one tick before the last frame in this variant.
        # Neither its receipt nor a later packet can be used to finish the programme.
        changed = dict(pic,qpcEnd100=stop+50000,lastVideoQpc100=stop+1,
                       audioPacketsSHA256=receipts(t1=215003,t2=298735),recorderExitQpc100=stop+320000)
        denied = verify_audio(av,SPEC,changed,[window[0], stop+1])
        self.assertFalse(denied["physicalIntegrity"])
        self.assertIn("drain", denied["reason"])

    def test_pre_roll_measurements_do_not_hide_silence_or_change_raw_bytes(self):
        for gap in (5950000, 4570000, 4590000):
            for positioned in (False, True):
                av, pic, window = self.packets({20: gap}, 1, positioned)
                raw = {p: p.read_bytes() for p in av.iterdir()}
                self.assertFalse(verify_audio(av, SPEC, pic)["physicalIntegrity"])
                audio = verify_audio(av, SPEC, pic, window)
                self.assertTrue(audio["physicalIntegrity"])
                self.assertFalse(audio["observed"])
                self.assertFalse(audio["nonSilent"])
                self.assertEqual(audio["peakS16"], 1)
                self.assertEqual(audio["maxGapQpc100"], 0)
                self.assertEqual(audio["preRollDefects"], [dict(qpc100=12000000+gap, deltaQpc100=gap,
                                 byteOffset=20*1920, deviceDeltaFrames=0, flags=0)])
                self.assertEqual(raw, {p: p.read_bytes() for p in av.iterdir()})
        data = bytearray((av / SPEC["pcm"]).read_bytes())
        data[400*1920] = 81
        (av / SPEC["pcm"]).write_bytes(data)
        audio = verify_audio(av, SPEC, pic, window)
        self.assertEqual(audio["peakS16"], 81)
        self.assertEqual(audio["aboveThresholdWindowFrames"], 1)

    def test_post_ready_gaps_overlap_flags_clock_and_boundaries_fail(self):
        for delta in (-1, 1, 5950000):
            av, pic, window = self.packets({20: 4570000, 320: delta})
            for lo in (window[0], window[0]+15000000):
                audio = verify_audio(av, SPEC, pic, [lo,window[1]], window[0])
                self.assertFalse(audio["physicalIntegrity"])
                self.assertEqual(len(audio["preRollDefects"]), 1)
        av, pic, window = self.packets({20: 5950000})
        self.assertTrue(verify_audio(av, SPEC, pic, [17950000,window[1]])["observed"])
        for bounds in ([17949999,window[1]], [window[0],window[1]+1], window[::-1]):
            self.assertFalse(verify_audio(av, SPEC, pic, bounds)["physicalIntegrity"])
        for change in (dict(pid=33), dict(hwnd=401), dict(recorderSHA256="0"*64)):
            self.assertFalse(verify_audio(av, SPEC, dict(pic, **change), window)["observed"])
        index = av / SPEC["index"]
        original = index.read_text().splitlines()
        flagged = original.copy()
        flagged[2] = flagged[2].replace(",480,0,", ",480,1,")
        index.write_text("\n".join(flagged)+"\n")
        audio = verify_audio(av, SPEC, pic, window)
        self.assertTrue(audio["observed"])
        self.assertEqual([d["flags"] for d in audio["preRollDefects"]], [1,0])
        self.assertFalse(verify_audio(av, SPEC, pic, window, 10150000)["physicalIntegrity"])
        for packet, column, value in ((1,4,1), (3,5,0), (4,2,479), (5,3,4), (400,3,1),
                                      (400,3,2), (400,3,4), (400,5,0), (401,1,42)):
            rows = original.copy()
            row = rows[packet].split(",")
            row[column] = str(value)
            rows[packet] = ",".join(row)
            index.write_text("\n".join(rows)+"\n")
            with self.subTest(packet=packet, column=column, value=value):
                self.assertFalse(verify_audio(av, SPEC, pic, window)["physicalIntegrity"])
        index.write_text("\n".join(original[:-11])+"\n")
        pcm = av / SPEC["pcm"]
        pcm.write_bytes(pcm.read_bytes()[:-11*1920])
        self.assertFalse(verify_audio(av, SPEC, pic, window)["physicalIntegrity"])

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for decoded QPC audit")
    def test_native_mux_preserves_sparse_pre_roll_without_filling_audio(self):
        self.check_mux(0)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for decoded QPC audit")
    def test_first_picture_inside_pre_roll_hole(self):
        self.check_mux(300)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for decoded QPC audit")
    def test_pcm_jumps_match_both_sides_of_ready_without_padding(self):
        for gap in (5700000,5990000,6000000):
            with self.subTest(gap=gap), TemporaryDirectory() as tmp:
                self.root = Path(tmp)
                self.check_mux(0,{240:gap})

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for MP4 duration and seek")
    def test_long_loading_gap_and_three_pcm_jumps_have_seekable_review(self):
        from io import BytesIO
        import subprocess
        from PIL import Image
        from mux_scoped import mux
        from movie_audit import playback, validate_movie

        # Laptop B boundaries. Synthetic pictures and packets only, including the three drain receipts.
        origin = 6357455522120
        first, stop = origin+83750, origin+900000000
        gaps = {381:300000, 386:400000, 515:4568047}
        av, pic, _ = self.packets(gaps, level=1, count=8950, start=first-123313)
        block = b"\1\0\0\0\xff\xff\0\0"*127+b"\1\0"*5
        (av / SPEC["pcm"]).write_bytes((block*(8950*1920//len(block)+1))[:8950*1920])
        index = av / SPEC["index"]
        rows = index.read_text().splitlines()
        for i, delta in enumerate((41362,141685,243095), -3):
            rows[i] = rows[i].rsplit(",",1)[0]+f",{stop+delta}"
        index.write_text("\n".join(rows)+"\n")
        (av / "native-clock.txt").write_text(f"32 400 160 96 {origin} {stop}\n")
        ticks = [0,175970000,178680000,179170000]
        ticks.extend(179170000+round(720050000*i/2163) for i in range(1,2164))
        pic.update(qpcOrigin100=origin, qpcEnd100=stop, firstVideoQpc100=first, lastVideoQpc100=first+ticks[-1],
                   frames=len(ticks), encoderPID=2204, recorderExitQpc100=stop+951179,
                   audioPacketsSHA256=sha256(index.read_bytes()).hexdigest())
        (av / "origin.json").write_text(json.dumps(pic))
        gate = dict(pid=32, hwnd=400, qpcAnchor=[first+200000000,0,0])
        (self.root / "capture-ready.json").write_text(json.dumps(gate))
        with (av / "samples.mjpg").open("wb") as raw, (av / "delivered-video.csv").open("w") as ledger:
            ledger.write("source_qpc100,byte_offset,length\n")
            for i, tick in enumerate(ticks):
                buf = BytesIO()
                Image.new("RGB", (160,96), (i%256,57,84)).save(buf, "JPEG")
                ledger.write(f"{first+tick},{raw.tell()},{buf.tell()}\n")
                raw.write(buf.getvalue())
        before = {p:sha256(p.read_bytes()).digest() for p in av.iterdir()}
        ffmpeg = Path(os.environ["STUDIO_TEST_FFMPEG"])
        movie = mux(av, ffmpeg, native=True)
        audit = json.loads((av / "mux.json").read_bytes())
        self.assertEqual(audit["preRollAudioGaps"], [[182288,1440],[184688,1920],[246608,21926]])
        self.assertEqual([d["deltaQpc100"] for d in audit["audio"]["preRollDefects"]], list(gaps.values()))
        self.assertEqual(len(audit["audio"]["drainPackets"]), 3)
        self.assertFalse(audit["audio"]["nonSilent"])
        result = validate_movie(av, movie, ffmpeg, [first+298490000,first+598490000])
        self.assertEqual((result["videoFrames"],result["audioDecodedFrames"],result["insertedGapFrames"]),
                         (2167,4294312,0))
        self.assertLessEqual(result["maxFramePTSErrorSeconds"], .000501)
        info = result["playback"]
        self.assertEqual((info["firstVideoDTS"],info["videoDurationSeconds"],info["audioDurationSeconds"],
                          info["containerDurationSeconds"]), (0,89.923,89.991625,89.991625))
        self.assertEqual([s["targetSeconds"] for s in info["seeks"]], [29.849,44.849,59.849])
        for s in info["seeks"]:
            self.assertTrue(0 <= s["targetSeconds"]-s["keyframeSeconds"] < .534)
            self.assertTrue(0 <= s["firstAtOrAfterSeconds"]-s["targetSeconds"] <= .034)
        decoded = subprocess.check_output([ffmpeg,"-nostdin","-v","error","-i",movie,"-map","0:a:0",
                                           "-c:a","pcm_s16le","-f","s16le","pipe:1"])
        self.assertEqual(decoded, (av / SPEC["pcm"]).read_bytes()[592*4:-1096*4])
        self.assertEqual(result["decodedPCMSHA256"], sha256(decoded).hexdigest())
        self.assertEqual(before, {p:sha256(p.read_bytes()).digest() for p in before})

        # Sequentially readable data alone cannot establish the seek index or the advertised end.
        frames = [round(t/10000)/1000 for t in ticks]
        data = movie.read_bytes()
        broken = av / "broken.mp4"
        mfra = len(data)-int.from_bytes(data[-4:],"big")
        broken.write_bytes(data[:mfra])
        with self.assertRaisesRegex(ValueError, "fragment index"):
            playback(broken, frames, result["audioPTS"], 29.849, 59.849)
        offset = mfra+8+24+8
        broken.write_bytes(data[:offset]+bytes(8)+data[offset+8:])
        with self.assertRaisesRegex(ValueError, "fragment offset"):
            playback(broken, frames, result["audioPTS"], 29.849, 59.849)
        # Inflate only the last video sample's duration in the final fragment's duration/size table.
        trun = data.index(b"trun", data.rindex(b"moof"))-4
        last = trun+int.from_bytes(data[trun:trun+4],"big")-8
        self.assertEqual(int.from_bytes(data[last:last+4],"big"), 16)
        broken.write_bytes(data[:last]+(16+17868*16).to_bytes(4,"big")+data[last+4:])
        with self.assertRaisesRegex(ValueError, "duration"):
            playback(broken, frames, result["audioPTS"], 29.849, 59.849)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for PCM fault injection")
    def test_equal_length_pcm_substitutions_and_audio_index(self):
        from io import BytesIO
        from PIL import Image
        import av as player
        import struct
        from validation.owned import mux
        from movie_audit import validate_movie

        ffmpeg = Path(os.environ["STUDIO_TEST_FFMPEG"])
        for peak in (500,1,8809):
            # Use the Home preview's first-picture trim, or a native preroll gap and overlap.
            native = peak != 8809
            with self.subTest(peak=peak), TemporaryDirectory() as temp:
                self.root = Path(temp)
                n = 600 if native else 1200
                root, pic, window = self.packets({20:5950000,100:-40000} if native else {}, peak, count=n)
                pcm = root / SPEC["pcm"]
                packet = b"".join(struct.pack("<hh",peak-i%2,-peak+i%2) for i in range(480))
                pcm.write_bytes(packet*n)
                if native:
                    gate = dict(pid=32, hwnd=400, qpcAnchor=[window[0],0,0])
                    (self.root / "capture-ready.json").write_text(json.dumps(gate))
                    expected = packet*100+packet[192*4:]+packet*(n-101)
                else:
                    pic["firstVideoQpc100"] += 1042123
                    window[0] = pic["firstVideoQpc100"]
                    expected = pcm.read_bytes()[5003*4:]
                pts = [*range(pic["firstVideoQpc100"], window[1], 1000000),window[1]]
                (root / "origin.json").write_text(json.dumps(dict(pic, frames=len(pts))))
                buf = BytesIO()
                Image.new("RGB", (160,96), "blue").save(buf, "JPEG")
                (root / "samples.mjpg").write_bytes(buf.getvalue()*len(pts))
                (root / "delivered-video.csv").write_text("source_qpc100,byte_offset,length\n"+
                    "".join(f"{t},{i*buf.tell()},{buf.tell()}\n" for i,t in enumerate(pts)))
                raw = {p:sha256(p.read_bytes()).digest() for p in root.iterdir()}
                stage = SimpleNamespace(python=SimpleNamespace(path=sys.executable), r5=SimpleNamespace(path=KIT),
                                        buildManifest=native)
                mux(stage, root, ffmpeg)
                movie = root / "review.mp4"
                result = validate_movie(root, movie, ffmpeg, window)
                self.assertEqual(result["decodedPCMSHA256"], sha256(expected).hexdigest())
                self.assertEqual(result["audioDecodedFrames"]*4, len(expected))
                self.assertEqual(json.loads((root/"mux.json").read_bytes())["audio"]["peakS16"], peak)
                data = movie.read_bytes()
                broken = root / "fault.mp4"
                with player.open(str(movie)) as container:
                    packets = [(p.pos,p.size,p.pts) for p in container.demux(audio=0) if p.size]
                def reject(label, changed, message="decoded PCM differs"):
                    with self.subTest(fault=label):
                        self.assertEqual(len(changed), len(data))
                        self.assertNotEqual(changed, data)
                        broken.write_bytes(changed)
                        with self.assertRaisesRegex(ValueError, message):
                            validate_movie(root, broken, ffmpeg, window)
                changed = bytearray(data)
                replace = struct.pack("<hh",7000,-7000) if peak==1 else bytes(4)
                for pos,size,_ in packets:
                    changed[pos:pos+size] = replace*(size//4)
                reject("add signal" if peak==1 else "mute", changed)
                target = 168000 if native else 122882
                pos,size,t = next(p for p in packets if p[2]<=target<p[2]+p[1]//4)
                start = pos+4*(target-t)
                x,y = data[start:start+4],data[start+4:start+8]
                for label,edit in (("one bit",bytes([x[0]^1])), ("swap channels",x[2:]+x[:2]),
                                   ("attenuate",struct.pack("<hh",peak//2,-(peak//2))),
                                   ("reorder",y+x), ("duplicate",x+x)):
                    reject(label, data[:start]+edit+data[start+len(edit):])
                if native:
                    # Corrupt either side of the 595 ms hole and the final partial block.
                    for sample in (9599,38160,packets[-1][2]+packets[-1][1]//4-1):
                        pos,_,t = next(p for p in packets if p[2]<=sample<p[2]+p[1]//4)
                        at = pos+4*(sample-t)
                        reject(f"edge {sample}",data[:at]+bytes([data[at]^1])+data[at+1:])
                if not native:
                    # Entry 9 of the second tfra. A player can recover by scanning this corrupt file.
                    table = len(data)-int.from_bytes(data[-4:],"big")+8
                    table += int.from_bytes(data[table:table+4],"big")
                    slot = table+24+9*19
                    for label,at,value in (("audio offset",slot+8,bytes(8)), ("other moof",slot+8,data[slot-11:slot-3]),
                                           ("audio timestamp",slot,bytes(8)), ("audio ordinal",slot+18,b"\2"),
                                           ("video traf is not audio",slot+16,b"\1")):
                        reject(label,data[:at]+value+data[at+len(value):],"audio fragment index")
                off=data.index(b"mehd")+8
                reject("wrong fragment duration",data[:off]+bytes(4)+data[off+4:],"duration")
                self.assertEqual(raw, {p:sha256(p.read_bytes()).digest() for p in raw})

    def check_mux(self, video_delay_ms, gaps=None):
        from io import BytesIO
        from PIL import Image
        from validation.owned import mux
        from movie_audit import validate_movie
        av, pic, window = self.packets(gaps or {20:5950000, 60:4570000, 100:4590000})
        if gaps:
            (av / SPEC["pcm"]).write_bytes(array.array("h",range(-16000,16000)).tobytes()*15)
        pic["firstVideoQpc100"] += video_delay_ms * 10000
        ffmpeg = Path(os.environ["STUDIO_TEST_FFMPEG"])
        gate = dict(pid=pic["pid"], hwnd=pic["hwnd"], qpcAnchor=[window[0],0,0])
        (self.root / "capture-ready.json").write_text(json.dumps(gate))
        pts = [*range(pic["firstVideoQpc100"], window[1], 1000000),window[1]]
        (av / "origin.json").write_text(json.dumps(dict(pic, frames=len(pts))))
        b = BytesIO()
        Image.new("RGB", (160,96), "blue").save(b, "JPEG")
        jpeg = b.getvalue()
        (av / "samples.mjpg").write_bytes(jpeg*len(pts))
        (av / "delivered-video.csv").write_text("source_qpc100,byte_offset,length\n"+
            "".join(f"{q},{i*len(jpeg)},{len(jpeg)}\n" for i,q in enumerate(pts)))
        raw = {p:p.read_bytes() for p in av.iterdir()}
        stage = SimpleNamespace(python=SimpleNamespace(path=sys.executable), r5=SimpleNamespace(path=KIT),
                                buildManifest="1"*64)
        mux(stage, av, ffmpeg)
        audit = json.loads((av / "mux.json").read_bytes())
        self.assertEqual(audit["audio"], verify_audio(av, SPEC, pic, window))
        if gaps:
            import subprocess
            delta = gaps[240]*48000//10000000
            self.assertEqual(audit["preRollAudioGaps"], [[115200,delta]])
            cmd = [ffmpeg,"-nostdin","-loglevel","error","-i",av/"review.mp4","-map","0:a:0","-c:a","pcm_s16le"]
            self.assertEqual(subprocess.check_output(cmd+["-f","s16le","pipe:1"]),raw[av/SPEC["pcm"]])
            decoded = subprocess.check_output(cmd+["-f","framehash","pipe:1"])
            ledger = [list(map(int,line.split(b",")[:5])) for line in decoded.splitlines() if not line.startswith(b"#")]
            jumps = [(a[2]+a[3],b[2]) for a,b in zip(ledger,ledger[1:]) if a[2]+a[3]!=b[2]]
            self.assertEqual(jumps,[(115200,115200+delta)])
            self.assertLessEqual(jumps[0][1],144000)
        else:
            self.assertEqual([n for _,n in audit["preRollAudioGaps"]], [(795-max(200,video_delay_ms))*48,457*48,459*48])
        result = validate_movie(av, av / "review.mp4", ffmpeg, window)
        self.assertEqual(result["insertedGapFrames"], 0)
        self.assertEqual(result["encoderPaddingFrames"], 0)
        self.assertEqual(result["maxAudioJoinErrorSeconds"], 0)
        self.assertTrue(result["fullyDecoded"])
        self.assertEqual(raw, {p:p.read_bytes() for p in raw})
        audit["preRollAudioGaps"].pop()
        (av / "mux.json").write_text(json.dumps(audit))
        with self.assertRaisesRegex(ValueError, "decoded audio"):
            validate_movie(av, av / "review.mp4", ffmpeg, window)

    def test_programme(self):
        index = self.root / "qpc-utc.csv"
        data = "qpc_measurement_span_hns,utc_epoch_s,qpc_hns\n50,10,0\n100,11.2,12000000\n"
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
        # UTC must increase independently, even when the existing drift check would pass.
        for utc in ("10", "9.99", "inf", "nan"):
            index.write_text(data.replace("11.2,12000000", utc+",100000"))
            with self.assertRaises(ValueError):
                clock_offsets(self.root, dict(self.picture, qpcEnd100=100000))
        index.write_text(data)
        with self.assertRaisesRegex(ValueError, "outside anchors"):
            clock_offsets(self.root, dict(self.picture, recorderExitQpc100=12000001))

    def test_release(self):
        start = dict(instance="a" * 32, processPID=32)
        release = dict(state="finished", instance=start["instance"], released=True, nativePID=32, returnCode=0)
        for change in (dict(state="failed"), dict(released=False), dict(nativePID=33),
                       dict(instance="b" * 32), dict(returnCode=1)):
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                verify(None, dict(receipts=str(self.root)), self.root, start, dict(release, **change), None)
