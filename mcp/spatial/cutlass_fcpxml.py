"""Editable FCPXML 1.10 interchange for one neutral Cutlass video lane.

Not a native Cutlass export. Refuse edits outside the supported subset; never
flatten the movie or silently discard an edit. Relative URLs refer to the Media/
members of the *same pinned* .cutlass save, unpacked beside the .fcpxml.
"""
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import re
import xml.etree.ElementTree as ET

from . import cutlass_bundle as bundle


def require(condition, reason):
    if not condition:
        raise ValueError("FCPXML: " + reason)


def neutral(mapping, special, defaults, context):
    """Unknown fields fail closed, even if false (semantics can be inverted)."""
    require(isinstance(mapping, dict), context)
    for key, value in mapping.items():
        if key not in special:
            require(key in defaults and value == defaults[key], context + ": " + key)


def frames(micros, fps):
    require(type(micros) is int and 0 <= micros <= 300_000_000, "invalid time")
    n = round(Fraction(micros * fps, 1_000_000))
    require(abs(n * 1_000_000 - micros * fps) <= 2 * fps, "cut not on frame grid")
    return n


def stamp(n, fps):
    return str(Fraction(n, fps)) + "s"


def probe(path, width, height, fps):
    import av
    require(path.suffix.lower() in {".mp4", ".mov"}, "only MP4/MOV sources supported")
    with av.open(str(path), format="mov", options={"enable_drefs": "0", "use_absolute_path": "0"}) as c:
        vs, aus = list(c.streams.video), list(c.streams.audio)
        require(len(vs) == 1 and len(aus) <= 1 and len(c.streams) == 1 + len(aus), "source streams")
        v = vs[0]
        require(v.codec_context.name == "h264" and (v.width, v.height) == (width, height)
                and v.average_rate == fps and v.start_time == 0
                and v.sample_aspect_ratio in (None, Fraction(1)), "expected same-format H.264 source")
        count = 0
        v.codec_context.thread_count = 1
        for frame in c.decode(v):
            require(frame.pts is not None and frame.pts * frame.time_base * fps == count
                    and frame.rotation == 0 and not frame.interlaced_frame and frame.format.name == "yuv420p"
                    and frame.color_trc in (1, 2, 6) and frame.color_primaries in (1, 2, 5, 6)
                    and frame.colorspace in (1, 2, 5, 6)
                    and not any(x.type.name == "DISPLAYMATRIX" for x in frame.side_data),
                    "source is not neutral progressive CFR")
            count += 1
            require(count <= 300 * fps, "source over five minutes")
        require(count > 0, "empty source")
        if not aus:
            return count, 0, 0
        a = aus[0]
        channels = a.codec_context.channels
        require(a.start_time == 0 and channels in (1, 2) and a.duration is not None
                and abs(a.duration * a.time_base * fps - count) <= Fraction(1, 100),
                "unsupported source audio timing/layout")
        rate = a.codec_context.sample_rate
        require(rate in (32000, 44100, 48000, 96000), "unsupported source sample rate")
        return count, channels, rate


CLIP = {"scale": {"x": 1, "y": 1}, "rotation": 0, "transform": {"x": 0, "y": 0},
        "flip": {"horizontal": False, "vertical": False}, "alpha": 1}
SEG = {k: False for k in (
    "is_loop is_tone_modify reverse intensifies_audio cartoon enable_lut enable_adjust enable_hsl "
    "enable_color_curves enable_hsl_curves enable_color_wheels is_placeholder enable_smart_color_adjust "
    "enable_color_match_adjust enable_color_correct_adjust enable_adjust_mask enable_video_mask "
    "enable_mask_stroke enable_mask_shadow enable_color_adjust_pro").split()}
SEG.update({k: "" for k in (
    "desc group_id template_id raw_segment_id digital_human_template_group_id color_correct_alg_result segment_color_tag"
    ).split()})
SEG.update({k: [] for k in ("extra_material_refs", "common_keyframes", "keyframe_refs")})
SEG.update(dict(state=0, speed=1, volume=1, last_nonzero_volume=1, visible=True,
                render_index=0, track_attribute=0, track_render_index=0,
                clip=CLIP, uniform_scale={"on": True, "value": 1},
                render_timerange={"start": 0, "duration": 0}, template_scene="default",
                source="segmentsourcenormal", hdr_settings=None, hdr_vivid_settings=None,
                caption_info=None, lyric_keyframes=None,
                responsive_layout={"enable": False, "target_follow": "", "size_layout": 0,
                                   "horizontal_pos_layout": 0, "vertical_pos_layout": 0}))
CROP = {corner + "_" + axis: 0 for corner in ("upper_left", "upper_right", "lower_left", "lower_right")
        for axis in ("x", "y")}


def convert(data):
    with TemporaryDirectory(prefix="studio-fcpxml-") as tmp:
        base = Path(tmp)
        (base / "Media").mkdir()
        bundle.unpack(data, base)
        def read(path):
            return json.loads((base / "Project" / path).read_bytes())
        doc = read("draft_info.json")
        require(doc == read("Timelines/project-1/draft_info.json"), "divergent native timelines")
        neutral(doc, {"id", "name", "version", "new_version", "create_time", "update_time", "duration",
                      "fps", "canvas_config", "config", "tracks", "materials"},
                dict(is_drop_frame_timecode=False, color_space=0, relationships=[],
                     render_index_track_mode_on=False, free_render_index_mode_on=False, mixed_track_mode_on=False,
                     draft_type="video", source="default", keyframe_graph_list=[]), "timeline")
        cfg = doc["canvas_config"]
        neutral(cfg, {"width", "height", "ratio", "background"}, {}, "canvas")
        require(cfg.get("background") in (None, "", "#000000"), "non-black background")
        neutral(doc["config"], {"maintrack_adsorb", "cutlass_lanes_kept"},
                dict(video_mute=False, subtitle_sync=False, lyrics_sync=False, voice_change_sync=False,
                     use_float_render=False, hdr_vivid=False, material_save_mode=0), "timeline config")
        w, h, rate = cfg["width"], cfg["height"], doc["fps"]
        require(type(w) is int and type(h) is int and 1 <= min(w, h) <= max(w, h) <= 1920, "dimensions")
        require(type(rate) in (float, int) and rate in range(1, 31), "integer FPS 1-30 required")
        fps = int(rate)
        duration = frames(doc["duration"], fps)
        tracks = doc["tracks"]
        require(len(tracks) == 1 and tracks[0].get("type") == "video", "expected one video lane")
        track = tracks[0]
        neutral(track, {"id", "type", "name", "is_default_name", "segments"},
                {"flag": 0, "attribute": 0}, "track")
        mats = doc["materials"]
        require(all(v == [] for k,v in mats.items() if k != "videos"), "extra material lanes or effects")
        assets = {}
        videos = mats["videos"]
        require(0 < len(videos) <= 100 and
                sum(frames(m["duration"], fps) * w * h for m in videos) <= 8_000_000_000,
                "aggregate source decode exceeds interchange budget")
        root = ET.Element("fcpxml", version="1.10")
        resources = ET.SubElement(root, "resources")
        ET.SubElement(resources, "format", id="r1", frameDuration=stamp(1, fps), width=str(w), height=str(h))
        for m in videos:
            neutral(m, {"id", "path", "material_name", "type", "width", "height", "duration", "has_audio"},
                    dict(has_sound_separated=False, crop_ratio="free", crop_scale=1, crop=CROP, reverse_path="",
                         reverse_intensifies_path="", freeze=None, stable=None, video_algorithm=None), "material")
            require(m["type"] == "video" and (m["width"], m["height"]) == (w,h), "video format mismatch")
            path = Path(m["path"])
            name = path.relative_to(base).as_posix()
            require(bundle.MEDIA.fullmatch(name) and m["id"] not in assets, "invalid/duplicate asset")
            total, channels, audio_rate = probe(path, w, h, fps)
            require(frames(m["duration"], fps) == total and m["has_audio"] is bool(channels), "asset metadata mismatch")
            ref = "r" + str(len(assets) + 2)
            assets[m["id"]] = ref, total
            asset = ET.SubElement(resources, "asset", id=ref, name=path.name, start="0s", duration=stamp(total, fps),
                                  hasVideo="1", hasAudio=str(int(bool(channels))), format="r1")
            if channels:
                asset.attrib.update(audioSources="1", audioChannels=str(channels), audioRate=str(audio_rate))
            ET.SubElement(asset, "media-rep", kind="original-media", src="./" + name)
        event = ET.SubElement(ET.SubElement(root, "library"), "event", name="Nano Studio")
        project = ET.SubElement(event, "project", name="Cutlass timeline")
        seq = ET.SubElement(project, "sequence", format="r1", duration=stamp(duration, fps), tcStart="0s", tcFormat="NDF")
        spine = ET.SubElement(seq, "spine")
        cursor = 0
        segs = track["segments"]
        require(0 < len(segs) <= 500 and len(assets) <= 100, "empty or excessive timeline")
        for s in sorted(segs, key=lambda x:x["target_timerange"]["start"]):
            neutral(s, {"id", "material_id", "source_timerange", "target_timerange"}, SEG, "clip")
            require(s["material_id"] in assets, "missing source")
            ref, length = assets[s["material_id"]]
            a, b = s["source_timerange"], s["target_timerange"]
            require(isinstance(a, dict) and isinstance(b, dict) and set(a) == set(b) == {"start","duration"},
                    "expected trimmed source")
            start, where = frames(a["start"], fps), frames(b["start"], fps)
            n = frames(a["duration"], fps)
            require(n > 0 and frames(b["duration"], fps) == n and where >= cursor and start + n <= length,
                    "overlap, retime or source trim outside media")
            if where > cursor:
                ET.SubElement(spine, "gap", offset=stamp(cursor, fps), start="0s", duration=stamp(where-cursor, fps))
            ET.SubElement(spine, "asset-clip", ref=ref, offset=stamp(where, fps),
                          start=stamp(start, fps), duration=stamp(n, fps))
            cursor = where + n
        require(cursor == duration, "native duration does not match its final cut")
        output = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        measure(output)
        return output


def measure(data):
    """Independently parse the delivered bytes. Does not claim Final Cut app playback."""
    require(isinstance(data, bytes) and 0 < len(data) <= 1024**2 and b"<!" not in data
            and b"\0" not in data, "invalid XML envelope")
    try:
        root = ET.fromstring(data.decode("utf-8"))
        attrs = {
            "fcpxml": {"version"}, "resources": set(), "format": {"id","frameDuration","width","height"},
            "asset": {"id","name","start","duration","hasVideo","hasAudio","format","audioSources","audioChannels","audioRate"},
            "media-rep": {"kind","src"}, "library": set(), "event": {"name"}, "project": {"name"},
            "sequence": {"format","duration","tcStart","tcFormat"}, "spine": set(),
            "gap": {"offset","start","duration"}, "asset-clip": {"ref","offset","start","duration"},
        }
        require(all(e.tag in attrs and e.attrib.keys() <= attrs[e.tag] and not (e.text or "").strip()
                    and not (e.tail or "").strip() for e in root.iter()), "unexpected XML semantics")
        require(root.tag == "fcpxml" and root.attrib == {"version": "1.10"}
                and [e.tag for e in root] == ["resources", "library"], "document shape")
        resources, library = root
        fmt = resources.find("format")
        require(fmt is not None and fmt.get("id") == "r1" and list(resources).count(fmt) == 1
                and not len(fmt) and list(resources)[0] is fmt and all(c.tag == "asset" for c in list(resources)[1:]),
                "unknown resource")
        def time(x):
            require(isinstance(x, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:/[1-9][0-9]{0,8})?s", x),
                    "invalid rational time")
            return Fraction(x[:-1])
        step = time(fmt.get("frameDuration"))
        require(step.numerator == 1 and 1 <= step.denominator <= 30
                and all(0 < int(fmt.get(k)) <= 1920 for k in ("width","height")), "format settings")
        asset_map, names = {}, set()
        for a in resources.findall("asset"):
            ref = a.get("id")
            require(ref == "r" + str(len(asset_map) + 2) and a.get("format") == "r1" and a.get("hasVideo") == "1"
                    and a.get("hasAudio") in ("0","1") and time(a.get("start")) == 0 and len(a) == 1, "asset reference")
            mr = a[0]
            src = mr.get("src", "")
            require(mr.tag == "media-rep" and not len(mr) and mr.get("kind") == "original-media"
                    and src.startswith("./") and bundle.MEDIA.fullmatch(src[2:]), "unexpected media locator")
            if a.get("hasAudio") == "1":
                require(a.get("audioSources") == "1" and a.get("audioChannels") in ("1","2")
                        and a.get("audioRate") in ("32000","44100","48000","96000"), "source audio properties")
            else:
                require(not a.attrib.keys() & {"audioChannels","audioSources","audioRate"}, "unexpected audio properties")
            length = time(a.get("duration"))
            require(0 < length <= 300 and length % step == 0, "asset duration")
            asset_map[ref] = length
            names.add(src)
        seqs = library.findall("./event/project/sequence")
        require(len(seqs) == 1 and len(library) == len(library[0]) == len(library[0][0]) == 1, "project hierarchy")
        seq = seqs[0]
        require(seq.get("format") == "r1" and seq.get("tcFormat") == "NDF" and time(seq.get("tcStart")) == 0
                and len(seq) == 1 and seq[0].tag == "spine", "sequence")
        cursor, cuts = Fraction(0), 0
        for clip in seq[0]:
            start, offset, length = [time(clip.get(k)) for k in ("start", "offset", "duration")]
            require(offset == cursor and length > 0 and all(t % step == 0 for t in (start,offset,length))
                    and not len(clip), "invalid edit placement")
            if clip.tag == "gap":
                require(start == 0, "invalid gap")
            else:
                require(clip.tag == "asset-clip" and clip.get("ref") in asset_map
                        and start + length <= asset_map[clip.get("ref")], "invalid source cut")
                cuts += 1
            cursor += length
        require(cuts and time(seq.get("duration")) == cursor and cursor <= 300, "duration mismatch")
        return {"format":"fcpxml", "version":"1.10", "assets":len(asset_map), "cuts":cuts, "frames":int(cursor/step),
                "fps":step.denominator, "relative_media":sorted(names), "validation":"parsed editing interchange"}
    except (ET.ParseError, KeyError, TypeError, IndexError, ArithmeticError):
        raise ValueError("FCPXML: malformed editing interchange") from None
