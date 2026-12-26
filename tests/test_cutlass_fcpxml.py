"""Interchange contract: generated CPU-only media. No native/GPU or Final Cut claim."""
import io
import json
from fractions import Fraction
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from spatial import cutlass_bundle as bundle, cutlass_fcpxml as fcp


def make_movie(sound=False):
    import av
    out = io.BytesIO()
    with av.open(out, mode="w", format="mp4") as cont:
        stream = cont.add_stream("libx264", rate=5)
        stream.width, stream.height, stream.pix_fmt = 64, 64, "yuv420p"
        stream.codec_context.thread_count = 1
        if sound:
            channel = cont.add_stream("aac", rate=48000)
            channel.layout = "mono"
            channel.codec_context.thread_count = 1
        for i in range(5):
            frame = av.VideoFrame(64,64,"yuv420p")
            for j,p in enumerate(frame.planes):
                p.update(bytes([32 + i*32 if j == 0 else 128]) * p.buffer_size)
            for packet in stream.encode(frame):
                cont.mux(packet)
        for packet in stream.encode():
            cont.mux(packet)
        if sound:
            sample = av.AudioFrame("fltp", "mono", samples=48000)
            sample.sample_rate = 48000
            sample.pts, sample.time_base = 0, Fraction(1,48000)
            for p in sample.planes:
                p.update(bytes(p.buffer_size))
            for packet in list(channel.encode(sample)) + list(channel.encode()):
                cont.mux(packet)
    return out.getvalue()


def source(video, edit=lambda d: None):
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        media = base / "Media" / ("a"*32 + ".mp4")
        media.parent.mkdir()
        media.write_bytes(video)
        def seg(offset, start, length):
            return {"id":str(offset), "material_id":"v1", "source_timerange":{"start":start,"duration":length},
                    "target_timerange":{"start":offset,"duration":length}, **fcp.SEG}
        track = {"type":"video", "segments":[seg(0,600000,400000),seg(600000,0,200000)]}
        doc = {"fps":5.0, "canvas_config":{"width":64,"height":64}, "duration":800000, "config":{},
               "materials":{"videos":[{"id":"v1", "path":str(media), "type":"video", "width":64,"height":64,
                                       "duration":1000000, "has_audio":False}]}, "tracks":[track]}
        edit(doc)
        for name in bundle.NATIVE:
            value = doc if name.endswith("draft_info.json") else (
                {"main_timeline_id":"project-1","timelines":[{"id":"project-1"}]} if name=="project.json" else {})
            p = base / "Project" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(value), encoding="utf-8")
        return bundle.pack(base, video)  # unit envelope; this preview was created by test, not native Cutlass


class FcpxmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.movie = make_movie()

    def test_real_source_relative_urls_kept_trims_gap(self):
        saved = source(self.movie)
        data = fcp.convert(saved)
        m = fcp.measure(data)
        self.assertEqual((m["cuts"],m["frames"],m["fps"]),(2,4,5))
        root = ET.fromstring(data)
        url = root.find(".//media-rep").get("src")
        with ZipFile(io.BytesIO(saved)) as z:
            self.assertEqual(z.read(url[2:]),self.movie)
        self.assertEqual([(n.tag,n.get("offset"),n.get("start"),n.get("duration")) for n in root.find(".//spine")],
                         [("asset-clip","0s","3/5s","2/5s"),("gap","2/5s","0s","1/5s"),
                          ("asset-clip","3/5s","0s","1/5s")])
        self.assertNotIn(b"preview.mp4", data)
        self.assertEqual(data,fcp.convert(saved))

    def test_preserves_real_embedded_audio_metadata(self):
        movie = make_movie(sound=True)  # actual AAC track carrying silence, no music
        xml = fcp.convert(source(movie, lambda d:d["materials"]["videos"][0].update(has_audio=True)))
        a = ET.fromstring(xml).find(".//asset")
        self.assertEqual([a.get(k) for k in ("hasAudio","audioSources","audioChannels","audioRate")],
                         ["1","1","1","48000"])

    def test_rejects_lossy_conversions(self):
        for mutate in (
            lambda d:d["tracks"].append({"type":"text","segments":[]}),
            lambda d:d["tracks"][0]["segments"][0].update(volume=0),
            lambda d:d["tracks"][0]["segments"][0].update(cutlass_zoom=True),
            lambda d:d["tracks"][0]["segments"][0].update(reverse=True),
            lambda d:d["tracks"][0]["segments"][0].update(extra_material_refs=["effect"]),
            lambda d:d["tracks"][0]["segments"][0]["target_timerange"].update(start=1_001),
            lambda d:d["tracks"][0]["segments"][0]["source_timerange"].update(start=800000),
            lambda d:d["materials"]["videos"][0].update(has_audio=True),
            lambda d:d["canvas_config"].update(background="#fcfcfc"),
            lambda d:d["config"].update(video_mute=True),
        ):
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                fcp.convert(source(self.movie,mutate))

    def test_refuses_invalid_bytes_and_invalid_xml_links(self):
        with self.assertRaises((ValueError, OSError)):
            fcp.convert(source(b"not a video"))
        data = fcp.convert(source(self.movie))
        for bad in (b'<!DOCTYPE evil>' + data, data.replace(b'./Media/', b'file:///Media/'),
                    data.replace(b'ref="r2"', b'ref="r0"'),
                    data.replace(b'<asset-clip ', b'<asset-clip enabled="0" '),
                    data.replace(b'start="3/5s"',b'start="4/5s"'),
                    data.replace(b'offset="3/5s"',b'offset="0s"')):
            with self.assertRaises(ValueError): fcp.measure(bad)


if __name__ == "__main__":
    unittest.main()
