"""Necessary checks on evidence from a pinned, trusted autonomous runtime only."""
from array import array
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re

from exchange import Decision


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_file()
            and path.stat().st_size > 0, "missing or redirected native file")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path, limit=4 * 1024**2):
    require(path.resolve(strict=True) == path and path.stat().st_size <= limit, "invalid evidence file")
    try:
        return json.loads(path.read_bytes())
    except (ValueError, RecursionError):
        raise ValueError("malformed native record") from None


def canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def check_round(stage, binding, facts, audit, results):
    require(facts["binding"] == binding and facts["runtime"] == "autonomous"
            and facts["fixture"] is False and facts["naturalTerminal"] is True
            and facts["released"] is True and facts["technicalErrors"] == [],
            "missing natural autonomous completion for this run")
    rid = facts["round"]
    require(re.fullmatch("[a-f0-9]{32}", rid) and int(rid, 16), "invalid round")
    players = facts["players"]
    require(type(players) is list and len(players) == len(set(players)) == stage.players
            and all(type(p) is str and p.strip() for p in players), "invalid roster")
    for record in (audit, results):
        require(record["instance"] == binding["instance"] and record["round"] == rid
                and set(record["players"]) == set(players), "foreign round or incomplete roster")
    require(results["sealed"] is True and results["endCause"] and results["mechanismTimeline"],
            "no sealed semantic outcome")
    sessions = set()
    for player in players:
        row = audit["players"][player]
        decision, receipt = row["decision"], row["receipt"]
        require(row["session"] and row["session"] not in sessions and row["closed"] is True
                and decision["modelTrace"] and decision["command"]
                and decision["command"] == receipt["command"] and receipt["terminal"] is True,
                "missing model decision, command receipt or normal closure")
        sessions.add(row["session"])
        result = results["players"][player]
        for item in (decision, receipt, result):
            require(item["round"] == rid and item["player"] == player, "cross-round player evidence")
        require(result["outcome"] and type(result["score"]) is int, "missing player result")


def check_log(stage, facts, path):
    require(path.stat().st_size <= 128 * 1024**2, "oversized UE log")
    text = path.read_text(encoding="utf-8-sig")
    require(not re.search(r"Fatal error:|: Error:|STAGE_START_FAILED|-(ExecCmds|NoSound|RenderOffscreen)\b",
                          text, re.I), "native failure or forbidden run flags")

    def one(marker):
        hits = list(re.finditer(re.escape(marker) + r"([^\r\n]*)", text))
        require(len(hits) == 1, "missing or duplicate native log event")
        return hits[0]

    command = one("LogInit: Command Line:")
    load = one("LogLoad: LoadMap:")
    world = one("LogWorld: Bringing World")
    start = one("STAGE_STARTED")
    exit_event = one("LogExit: Exiting.")
    require(command.start() < load.start() < world.start() < start.start() < exit_event.start()
            and re.findall(r'-\w*ValidationRun=([^\s"]+)', command[1]) == [facts["binding"]["instance"]]
            and load[1].split()[0].split("?")[0] == stage.level
            and world[1].split()[0] == stage.level + "." + stage.level.rsplit("/", 1)[-1]
            and start[1].split()[:3] == ["stage=" + stage.stage, "round=" + facts["round"],
                                         f"cast={stage.players}"], "wrong native log identity or order")


def check_capture(root, capture):
    """Cross-check physical 48 kHz stereo packets and the recorder's frame clock."""
    with (root / "delivered-video.csv").open(encoding="utf-8-sig") as stream:
        pts = [int(row["source_qpc100"]) for row in csv.DictReader(stream)]
    require(len(pts) == capture["frames"] >= 2 and all(a < b for a, b in zip(pts, pts[1:])),
            "missing or duplicate physical frames")
    lo, hi = capture["windowQpc100"]
    require(0 < pts[0] <= lo < hi <= pts[-1], "physical video misses part of the round")
    tick = 10_000_000 / 48000
    cursor, device, offset, audible = lo, None, 0, False
    with (root / "audio.pcm").open("rb") as pcm, (root / "packets.csv").open(encoding="utf-8-sig") as index:
        for row in csv.DictReader(index):
            t, n, start, dev, flags = (int(row[k]) for k in ("qpc100", "frames", "offset", "device_frame", "flags"))
            require(t > 0 and 0 < n <= 48000 and start == offset and dev >= 0 and not flags & ~7,
                    "invalid physical packet")
            offset += n * 4
            if t + n * tick <= lo or t >= hi:
                continue
            require(not flags & 4 and (device is None or (device == dev and not flags & 1))
                    and abs(max(t, lo) - cursor) <= 2 * tick + 1, "discontinuous device or audio clock")
            device, cursor = dev + n, t + n * tick
            pcm.seek(start)
            samples = array("h", pcm.read(n * 4))
            require(len(samples) == 2 * n and (not flags & 2 or not any(samples)), "invalid scoped PCM")
            first, end = max(0, round((lo - t) / tick)), min(n, round((hi - t) / tick))
            audible |= any(abs(x) > 80 for x in samples[2 * first:2 * end])
        require(offset == (root / "audio.pcm").stat().st_size and cursor >= hi - 2 * tick and audible,
                "physical audio missing, silent or truncated")
    return pts


def decode_movie(path, capture, pts):
    import av
    # Decode both streams to EOF. Duration metadata alone cannot establish coverage.
    with av.open(str(path), format="mp4", options={"protocol_whitelist": "file"}) as movie:
        require(len(movie.streams) == 2 and len(movie.streams.video) == len(movie.streams.audio) == 1,
                "recording needs one video and one audio track")
        first, last, count = {}, {}, {}
        for frame in movie.decode():
            video = isinstance(frame, av.VideoFrame)
            t = float(frame.pts * frame.time_base)
            if video:
                require(video not in last or 0 < t - last[video] <= 2, "video timestamp gap")
                require(abs(t - (pts[count.get(True, 0)] - pts[0]) / 1e7) <= .0021,
                        "decoded frame timestamp differs from recording")
            else:
                require(frame.sample_rate == 48000 and len(frame.layout.channels) == 2
                        and abs(t - last.get(video, t)) <= 2 / 48000, "discontinuous stereo audio")
            first.setdefault(video, t)
            last[video] = t if video else t + frame.samples / 48000
            count[video] = count.get(video, 0) + 1
        lo, hi = [(x - pts[0]) / 1e7 for x in capture["windowQpc100"]]
        require(count.get(True, 0) == capture["frames"] >= 2 and count.get(False, 0)
                and max(first.values()) <= lo + .0021 and min(last.values()) >= hi - .0021,
                "decoded recording does not cover the round")


def verify(stage, binding, root, recording, *, decode):
    facts = read(root / "round.json")
    paths = {name: root / name for name in ("ue.log", "runtime.json", "results.json", "modules.json")}
    paths.update({name: recording / name for name in
                  ("capture.json", "full.mp4", "audio.pcm", "packets.csv", "delivered-video.csv")})
    require(facts["digests"] == {name: digest(path) for name, path in paths.items()},
            "raw native evidence missing or changed")
    check_round(stage, binding, facts, read(paths["runtime.json"]), read(paths["results.json"]))
    check_log(stage, facts, paths["ue.log"])
    modules = read(paths["modules.json"])
    manifest = read(Path(stage.manifest.path))
    expected = {k: v for k, v in manifest["sha256"].items() if k.lower().endswith(".dll")}
    require(expected and modules["instance"] == binding["instance"] and modules["pid"] == facts["pid"]
            and modules["loaded"] == expected, "loaded modules do not match release")
    capture = read(paths["capture.json"])
    require(capture["instance"] == binding["instance"] and capture["round"] == facts["round"]
            and capture["pid"] == facts["pid"] and capture["hwnd"] > 0 and facts["pid"] > 0
            and capture["recorderSHA256"] == stage.recorder.sha256
            and capture["processScoped"] is True and capture["continuousPCM"] is True
            and capture["nonSilentSamples"] > 0 and capture["nonBlackFrames"] > 0,
            "missing scoped full audiovisual audit")
    if decode:
        decode_movie(paths["full.mp4"], capture, check_capture(recording, capture))
    review = read(root / "review.json")
    require(review["requestDigest"] == binding["requestDigest"]
            and review["reportDigest"] == sha256(canonical(facts)).hexdigest()
            and review["independent"] is True, "no independent review of this evidence")
    return facts, [Decision.model_validate(row) for row in review["decisions"]]
