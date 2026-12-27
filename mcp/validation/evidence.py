"""Read the original R5 release, WGC frame clock and process-tree WASAPI packets."""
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
    require(path.resolve(strict=True) == path and path.stat().st_size <= 4 * 1024**2, "invalid R5 record")
    try:
        return json.loads(path.read_bytes())
    except (ValueError, RecursionError):
        raise ValueError("malformed R5 record") from None


def audit(stage, name):
    # Standalone media checks from the measured kit. Never load another Nano exchange or signer.
    spec = spec_from_file_location(name, Path(stage.r5.path) / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def programme(av, timeline, picture):
    with (av / "qpc-utc.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == 2 and all(0 <= float(r["qpc_measurement_span_hns"]) <= 250000 for r in rows),
            "missing R5 clock calibration")
    offsets = [float(r["utc_epoch_s"]) - int(r["qpc_hns"]) / 1e7 for r in rows]
    require(all(map(math.isfinite, offsets)) and abs(offsets[0] - offsets[1]) < .15, "unstable R5 clock")
    first = math.floor((timeline["firstUtc"] - max(offsets)) * 1e7)
    end = math.ceil((timeline["programmeEndUtc"] - min(offsets)) * 1e7)
    require(picture["firstVideoQpc100"] <= first + 20000 and picture["lastVideoQpc100"] >= end - 20000
            and first < end, "R5 recording does not span the programme")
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
            require(len(hits) == 1, "missing or duplicate R5 native clock field")
            value = hits[0]
        values.append(int(value, 16 if value.lower().startswith("0x") else 10))
    require(values == [pic[k] for k in ("pid", "hwnd", "width", "height", "qpcOrigin100", "qpcEnd100")],
            "R5 native clock or owner mismatch")


def verify(stage, profile, run, started, release, mux):
    instance, pid = started["instance"], started["processPID"]
    receipt = Path(profile["receipts"]) / instance
    require(release["state"] == "finished" and release["released"] is True and release["returnCode"] == 0
            and release["instance"] == instance and release["nativePID"] == pid and pid > 0
            and read(receipt / "started.json") == started and read(receipt / "release.json") == release,
            "unconfirmed R5 release")
    av = run / "av"
    contents = {}
    for name in ("Trip.log", "map-ready.json", "capture-armed.json", "av/origin.json", "av/samples.mjpg",
                 "av/delivered-video.csv", "av/process-pcm.s16", "av/audio-packets.csv", "av/native-clock.txt",
                 "av/source-video.csv", "av/qpc-utc.csv"):
        path = run / name
        row = release["files"].get(name)
        require(row and Path(row["path"]) == path and digest(path) == row["sha256"]
                and path.stat().st_size == row["bytes"], "missing or changed R5 release file")
        contents[name] = dict(sha256=row["sha256"], bytes=row["bytes"])
    pic = read(av / "origin.json")
    require(pic == release["evidence"]["picture"] and pic["pid"] == pid and pic["hwnd"] > 0
            and pic["recorderSHA256"] == profile["pins"]["recorder"]["sha256"]
            and pic["nonBlackFrames"] >= 2 and pic["frames"] >= 2, "wrong R5 capture owner or empty frames")
    clock_matches(av, pic)
    kind = profile["entry"]["kind"]
    lines = (run / "Trip.log").read_text("utf-8-sig", errors="replace").splitlines()
    if kind == "preview":
        ready = read(run / "map-ready.json")
        target = ready["map"]
        require(ready["registeredBodiesSeen"] is True
                and any("LoadMap(" + target + ")" in line or "Load map complete " + target in line for line in lines),
                "unconfirmed R5 preview map")
        timeline = dict(map=target, preview=True)
        window = [pic["firstVideoQpc100"], pic["lastVideoQpc100"]]
    else:
        driver = audit(stage, "round_timeline")
        timeline = driver.timeline(lines, kind, instance)
        require(timeline["instance"] == instance and timeline["map"] == driver.TARGETS[kind][0]
                and not timeline.get("preview"), "wrong R5 round or entry")
        window = programme(av, timeline, pic)
    require(timeline["map"].rsplit("/", 1)[-1] == Path(started["map"]).stem, "wrong R5 recorded map")
    for name in ("map-ready.json", "capture-armed.json"):
        gate = read(run / name)
        require(gate["instance"] == instance and gate["map"] == timeline["map"] and gate["pid"] == pid
                and gate["hwnd"] == pic["hwnd"] and gate["originalLoadComplete"] is True, "wrong R5 map or HWND")
    physical = audit(stage, "scoped_audio").verify_audio(av, profile["audio"], pic, window)
    require(physical["observed"] and release["evidence"]["audio"]["observed"], "incomplete R5 process audio")
    ffmpeg = Path(profile["pins"]["ffmpeg"]["path"])
    mux(stage, av, ffmpeg)
    movie = av / "review.mp4"
    decoded = audit(stage, "movie_audit").validate_movie(av, movie, ffmpeg, window)
    for path in (movie, av / "mux.json"):
        contents["av/" + path.name] = dict(sha256=digest(path), bytes=path.stat().st_size)
    return dict(mode="preview" if kind == "preview" else "controlled-offline-native",
                entry=kind, controlledFixture=True, autonomousRound="refused", productVerdict=None,
                freeze=profile["freeze"], instance=instance, nativePID=pid, hwnd=pic["hwnd"],
                nativeLifecycle=timeline, programAudio=physical, decodedMovie=decoded, contents=contents)
