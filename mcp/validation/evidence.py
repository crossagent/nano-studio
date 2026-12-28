"""Read the local UE workspace release, WGC frame clock and process-tree WASAPI packets."""
import csv
from hashlib import file_digest
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
from pathlib import Path
import re


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_file()
            and path.stat().st_size > 0, "missing or redirected native file")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    require(path.resolve(strict=True) == path and path.stat().st_size <= 4 * 1024**2, "invalid UE record")
    try:
        return json.loads(path.read_bytes())
    except (ValueError, RecursionError):
        raise ValueError("malformed UE record") from None


def _r5_dir(stage=None):
    # Keep evidence.py dependency-free from validation.owned per architecture rules.
    if stage is not None and getattr(stage, "r5", None):
        return Path(stage.r5).resolve(strict=True)
    here = Path(__file__).resolve()
    for parent in (here.parents[2], here.parents[3]):
        candidate = parent / "ops/providers/ue/r5"
        if candidate.is_dir():
            return candidate
    raise ValueError("missing bundled UE provider directory")


def audit(stage, name):
    # Standalone media/lifecycle helpers from the local kit. Never load another exchange or signer.
    spec = spec_from_file_location(name, _r5_dir(stage) / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def clock_offsets(av, picture):
    with (av / "qpc-utc.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == 2 and all(0 <= int(r["qpc_measurement_span_hns"]) <= 250000 for r in rows),
            "missing clock calibration")
    ticks = [int(r["qpc_hns"]) for r in rows]
    utc = [float(r["utc_epoch_s"]) for r in rows]
    stop = picture["qpcEnd100"]
    require(0 <= ticks[0] <= picture["qpcOrigin100"] < stop
            <= picture.get("recorderExitQpc100", stop) <= ticks[1] and 0 < utc[0] < utc[1],
            "unordered calibration or capture outside anchors")
    offsets = [u - q / 1e7 for u, q in zip(utc, ticks)]
    require(all(map(math.isfinite, offsets)) and abs(offsets[0] - offsets[1]) < .15, "unstable clock")
    return offsets


def programme(av, timeline, picture):
    offsets = clock_offsets(av, picture)
    first = math.floor((timeline["firstUtc"] - max(offsets)) * 1e7)
    end = math.ceil((timeline["programmeEndUtc"] - min(offsets)) * 1e7)
    require(picture["firstVideoQpc100"] <= first + 20000 and picture["lastVideoQpc100"] >= end - 20000
            and first < end, "recording does not span the programme")
    return [first, end]


def clock_matches(av, pic):
    text = (av / "native-clock.txt").read_text("utf-8-sig")
    rows = [re.split(r"[\s,]+", line.strip().lower()) for line in text.splitlines() if line.strip()]
    header = ["pid", "hwnd", "width", "height", "zero", "end"]
    # ClockScoped writes exactly six decimal fields without a header.
    raw = re.fullmatch(r"[0-9]+(?: [0-9]+){5}\n?", text)
    values = []
    for i, key in enumerate(header):
        if raw:
            value = rows[0][i]
        elif len(rows) == 2 and rows[0] == header and len(rows[1]) == 6:
            value = rows[1][i]
        else:
            hits = re.findall(r"(?im)(?:^|[\s,;])" + key + r"\s*(?:=|:|\s)\s*(0x[0-9a-f]+|[0-9]+)(?=$|[\s,;])", text)
            require(len(hits) == 1, "missing or duplicate native clock field")
            value = hits[0]
        values.append(int(value, 16 if value.lower().startswith("0x") else 10))
    limit = pic.get("qpcLimit100", pic["qpcEnd100"])
    require(values == [pic[k] for k in ("pid", "hwnd", "width", "height", "qpcOrigin100")] + [limit]
            and pic["qpcEnd100"] <= limit,
            "native clock or owner mismatch")


def native_evidence(stage, profile, run, started, release, lines, pic):
    entry, instance = profile["entry"], started["instance"]
    ports = started["ports"]
    require(ports in profile["portPairs"], "unexpected UE port pair")
    expected = audit(stage, "native_entry").argv(profile, instance, run, ports, started.get("gamePort"))
    require(started["argv"] == expected, "foreign UE launch command")
    timeline = audit(stage, "round_timeline").timeline(lines, instance, expected, entry.get("markers"))
    offsets = clock_offsets(run / "av", pic)
    lo, hi = pic["firstVideoQpc100"], pic["lastVideoQpc100"]
    first, last = lo / 1e7 + max(offsets), hi / 1e7 + min(offsets)
    require(pic["requestedSeconds"] == pic["reportedDuration"] == entry["seconds"]
            and pic.get("qpcLimit100", pic["qpcEnd100"]) == pic["qpcOrigin100"] + entry["seconds"] * 10**7
            and pic["qpcOrigin100"] <= lo < hi <= pic["qpcEnd100"]
            and last <= timeline["exitUtc"] + .15, "insufficient or inconsistent native capture span")
    anchors = []
    for name in ("capture-armed", "map-ready", "capture-ready"):
        gate = read(run / (name + ".json"))
        require(gate["instance"] == instance and gate["map"] == timeline["map"]
                and gate["pid"] == started["processPID"] and gate["hwnd"] == pic["hwnd"]
                and (name != "map-ready" or gate["originalLoadComplete"] is True), "wrong native gate or HWND")
        ticks, utc, span = gate["qpcAnchor"]
        require(type(ticks) is int and ticks > 0 and 0 <= span <= 250000
                and all(abs(utc - ticks / 1e7 - offset) < .15 for offset in offsets), "invalid native gate clock")
        anchors.append(ticks)
    armed, mapped, ready = anchors
    require(armed <= pic["qpcOrigin100"] and armed <= mapped < ready, "wrong map readiness clock")
    window = [ready, hi]
    if "firstUtc" in timeline and "programmeEndUtc" in timeline:
        window = programme(run / "av", timeline, pic)
        require(ready <= window[0] < window[1] <= hi, "stable capture does not span the natural round")
    elif "windowEndUtc" in timeline:
        minimum = max(30, entry["minSeconds"]) if entry["scope"] == "window" else entry["minSeconds"]
        end = timeline["windowEndUtc"]
        require(ready / 1e7 + max(offsets) + minimum <= end <= last, "capture misses the native window boundary")
        window = [math.floor((end - minimum - max(offsets)) * 1e7), math.ceil((end - min(offsets)) * 1e7)]
    timing = audit(stage, "scoped_capture").native_window(run, pic, entry, window)
    require(timing == release["evidence"]["cadence"], "changed native cadence")
    timeline.update(firstVideoUtc=first, lastUtc=last, spanSeconds=(hi - lo) / 1e7,
                    captureReadyUtc=ready / 1e7 + max(offsets), cadence=timing)
    return timeline, window


def audio_policy(request, entry):
    if request is None or request.audioPolicy == "required":
        return "required"
    require(request.audioPolicy == "visual_only" and request.mode == "validation"
            and request.ability == "ue_level_validation"
            and entry.get("scope") == "window", "visual_only requires a native validation window")
    return request.audioPolicy


def verify(stage, profile, run, started, release, mux, *, request=None):
    policy = audio_policy(request, profile.get("entry", {}))
    instance, pid = started["instance"], started["processPID"]
    receipt = Path(profile["receipts"]) / instance
    silent = release["state"] == "silent_window"
    require((release["state"] == "finished" or silent and policy == "visual_only")
            and release["released"] is True and release["returnCode"] == 0
            and release["instance"] == instance and release["nativePID"] == pid and pid > 0
            and not release.get("evidenceError") and not release["evidence"].get("mediaError")
            and read(receipt / "started.json") == started and read(receipt / "release.json") == release,
            "unconfirmed UE release")
    av = run / "av"
    contents = {}
    for name in ("Trip.log", "map-ready.json", "capture-armed.json", "capture-ready.json",
                 "av/origin.json", "av/samples.mjpg", "av/delivered-video.csv", "av/process-pcm.s16",
                 "av/audio-packets.csv", "av/native-clock.txt", "av/source-video.csv", "av/qpc-utc.csv"):
        path = run / name
        row = release["files"].get(name)
        require(row and Path(row["path"]) == path and digest(path) == row["sha256"]
                and path.stat().st_size == row["bytes"], "missing or changed release file")
        contents[name] = dict(sha256=row["sha256"], bytes=row["bytes"])
    pic = read(av / "origin.json")
    rec_sha = pic.get("recorderSHA256")
    require(pic == release["evidence"]["picture"] and pic["pid"] == pid and pic["hwnd"] > 0
            and isinstance(rec_sha, str) and re.fullmatch(r"[0-9a-f]{64}", rec_sha)
            and pic["nonBlackFrames"] >= 2 and pic["frames"] >= 2, "wrong capture owner or empty frames")
    clock_matches(av, pic)
    lines = (run / "Trip.log").read_text("utf-8-sig", errors="replace").splitlines()
    timeline, window = native_evidence(stage, profile, run, started, release, lines, pic)
    require(timeline["map"].rsplit("/", 1)[-1] == Path(started["map"]).stem, "wrong recorded map")
    ready = timeline["cadence"]["readyQpc100"]
    physical = audit(stage, "scoped_audio").verify_audio(av, profile["audio"], pic, window, ready)
    captured = release["evidence"]["audio"]
    require(all(a.get("physicalIntegrity") is True and type(a.get("peakS16")) is int
                and 0 <= a["peakS16"] <= 32768 and a.get("nonSilent") is (a["peakS16"] > 80)
                and a.get("observed") is a["nonSilent"] and (a["nonSilent"] or policy == "visual_only")
                for a in (physical, captured)) and captured["nonSilent"] == (release["state"] == "finished"),
            "incomplete process audio: " + physical.get("reason", "missing audio receipt"))
    require(physical["readyQpc100"] == captured["readyQpc100"] == ready
            and captured["windowQpc100"] == [ready, pic["lastVideoQpc100"]]
            and physical["windowQpc100"] == window and physical["preRollDefects"] == captured["preRollDefects"]
            and physical["drainPackets"] == captured.get("drainPackets"),
            "inconsistent programme, pre-roll or recorder drain")
    files_map = profile.get("files") or profile.get("pins") or {}
    ffmpeg_entry = files_map["ffmpeg"]
    ffmpeg = Path(ffmpeg_entry["path"] if isinstance(ffmpeg_entry, dict) else ffmpeg_entry)
    mux(stage, av, ffmpeg)
    require(read(av / "mux.json")["audio"] == captured, "mux changed the observed audio interval")
    movie = av / "review.mp4"
    for path in (movie, av / "mux.json"):
        contents["av/" + path.name] = dict(sha256=digest(path), bytes=path.stat().st_size)
    decoded = audit(stage, "movie_audit").validate_movie(av, movie, ffmpeg, window)
    for name in ("av/origin.json", "av/native-clock.txt", "av/delivered-video.csv", "av/audio-packets.csv",
                 "av/process-pcm.s16", "av/mux.json", "av/review.mp4", "capture-ready.json"):
        require(digest(run / name) == contents[name]["sha256"], "evidence changed during movie audit")
    return dict(mode="native-" + profile["entry"]["scope"], entry="native", productVerdict=None,
                instance=instance, nativePID=pid, hwnd=pic["hwnd"],
                nativeLifecycle=timeline, audioPolicy=policy, programAudio=physical, decodedMovie=decoded,
                contents=contents)
