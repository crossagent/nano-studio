"""Generic UE5 -game entry builder and static validator. No game-specific rules."""
import json
from pathlib import Path
import re

_BLOCKED_ENV = {"STUDIO_SIGNING_KEY", "STUDIO_MCP_TOKEN", "STUDIO_POSTGRES_DSN"}
_ALLOWED_ENTRY = {"kind", "scope", "map", "seconds", "minSeconds", "gamePort", "extraArgs", "passEnv", "markers"}
_ALLOWED_MARKERS = {"start", "end", "windowEnd"}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(Path(path).read_text("utf-8-sig"))


def file_path(c, name):
    table = c.get("files") or c.get("pins") or {}
    check(name in table, "missing UE profile file: " + name)
    entry = table[name]
    raw = entry["path"] if isinstance(entry, dict) else entry
    p = Path(raw)
    check(p.is_absolute() and p.resolve(strict=True) == p and p.is_file(), "missing or noncanonical file: " + name)
    return p


def _validate_ports(values, label):
    if isinstance(values, int):
        values = [values]
    check(isinstance(values, list) and values and all(type(n) is int and 1024 <= n <= 65535 for n in values),
          "invalid " + label)
    return values


def validate(c):
    e = c["entry"]
    check(set(e) <= _ALLOWED_ENTRY and e.get("kind", "native") == "native", "unexpected UE entry options")
    check(e["scope"] in ("window", "round"), "entry scope must be window or round")
    check(type(e["minSeconds"]) is int and type(e["seconds"]) is int
          and 1 <= e["minSeconds"] < e["seconds"] <= 600 and e["seconds"] >= 5,
          "invalid capture bounds")
    pairs = c.get("portPairs")
    check(isinstance(pairs, list) and pairs, "missing portPairs")
    seen = set()
    for pair in pairs:
        check(isinstance(pair, list) and len(pair) == 2 and pair[0] != pair[1]
              and all(type(n) is int and 1024 <= n <= 65535 for n in pair), "invalid port pair")
        for p in pair:
            check(p not in seen, "duplicate port in portPairs")
            seen.add(p)
    if "gamePort" in e:
        for gp in _validate_ports(e["gamePort"], "gamePort"):
            check(gp not in seen, "gamePort conflicts with portPairs")
            seen.add(gp)
    if "extraArgs" in e:
        args = e["extraArgs"]
        check(isinstance(args, list) and all(isinstance(a, str) and a for a in args), "invalid extraArgs")
    if "passEnv" in e:
        names = e["passEnv"]
        check(isinstance(names, list) and all(isinstance(n, str) and n and n not in _BLOCKED_ENV for n in names),
              "invalid passEnv")
    if "markers" in e:
        m = e["markers"]
        check(isinstance(m, dict) and set(m) <= _ALLOWED_MARKERS, "invalid markers")
        for rx in m.values():
            check(isinstance(rx, str) and rx, "invalid marker regex")
            re.compile(rx)

    project = file_path(c, "project")
    editor = file_path(c, "editor")
    check(editor.name.lower() == "unrealeditor.exe" and project.suffix.lower() == ".uproject", "wrong UE editor or project")
    for name in ("recorder", "ffmpeg", "capturePython"):
        file_path(c, name)
    check(re.fullmatch(r"/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)+", e["map"]), "invalid UE map package")
    plugin, asset = e["map"][1:].split("/", 1)
    level = file_path(c, "map")
    world = project.parent
    if plugin == "Game":
        matches = [world]
    else:
        roots = [world / "Plugins", *(world / d for d in read(project).get("AdditionalPluginDirectories", []))]
        matches = {p.parent.resolve() for root in roots for prefix in ("", "*/", "*/*/")
                   for p in root.glob(prefix + plugin + ".uplugin") if p.is_file()}
    check(len(matches) == 1 and (next(iter(matches)) / "Content" / (asset + ".umap")).resolve() == level,
          "missing, ambiguous or wrong UE map mount")
    return dict(map=str(level), project=str(project), editor=str(editor))


def argv(c, sid, run, ports, game_port=None):
    e = c["entry"]
    editor = str(file_path(c, "editor"))
    project = str(file_path(c, "project"))
    args = [editor, project, e["map"], "-game", "-d3d12", "-windowed",
            "-ForceRes", "-ResX=1280", "-ResY=720", "-NoLiveCoding", "-NoHotReload", "-NoAnalytics",
            "-NoSaveConfig", "-nop4", "-nosplash", "-FORCELOGFLUSH",
            "-ini:Engine:[Audio]:UnfocusedVolumeMultiplier=1.0",
            "-UserDir=" + (run / "user").as_posix(),
            "-abslog=" + (run / "Trip.log").as_posix()]
    if game_port is not None:
        args.append("-Port=" + str(game_port))
    for item in e.get("extraArgs", []):
        expanded = (item.replace("{instance}", sid)
                        .replace("{port0}", str(ports[0]))
                        .replace("{port1}", str(ports[1]))
                        .replace("{run}", Path(run).as_posix()))
        args.append(expanded)
    return args
