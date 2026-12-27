"""The ordinary UE -game entry. Shared by R5 and the read-only Nano verifier."""
from hashlib import file_digest
import json
from pathlib import Path
import re


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def pinned(c, name):
    pin = c["pins"][name]
    p = Path(pin["path"])
    check(p.is_absolute() and p.resolve(strict=True) == p and p.is_file()
          and sha(p) == pin["sha256"], "changed native pin: " + name)
    return p


def validate(c):
    """Use an independently pinned base_release manifest and UBT's original build products."""
    e = c["entry"]
    check(set(e) <= {"kind", "scope", "map", "runtime", "seconds", "minSeconds", "modules",
                     "gamePort", "audience"} and e["kind"] == "native", "unexpected native launch options")
    check(e["scope"] in ("window", "round") and e["runtime"] in ("fixture", "live")
          and (e["scope"] == "window" or e["runtime"] == "live" and "audience" not in e),
          "a full round requires the live runtime without fixtures")
    check(type(e["minSeconds"]) is int and type(e["seconds"]) is int
          and 1 <= e["minSeconds"] < e["seconds"] <= 600 and e["seconds"] >= 5
          and e["seconds"] in c["verifiedCaptureDurations"], "invalid native capture bounds")
    pair, = c["portPairs"]
    ports = [*pair, e["gamePort"]]
    if "audience" in e:
        a = e["audience"]
        check(e["runtime"] == "fixture" and set(a) == {"room", "session", "port"}
              and all(re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", a[k]) for k in ("room", "session")),
              "invalid LocalBridge binding")
        ports.append(a["port"])
    check(len(pair) == 2 and len(set(ports)) == len(ports)
          and all(type(n) is int and 1024 <= n <= 65535 for n in ports), "invalid native ports")
    pinned(c, "ca")
    pinned(c, "serverCertificate")
    if e["runtime"] == "live":
        pinned(c, "runtimePython")
    project = pinned(c, "project")
    editor = pinned(c, "editor")
    check(editor.name.lower() == "unrealeditor.exe" and project.suffix == ".uproject", "wrong native editor")
    check(re.fullmatch(r"/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)+", e["map"]), "invalid UE package")
    plugin, asset = e["map"][1:].split("/", 1)
    level = pinned(c, "map")
    world = project.parent
    if plugin == "Game":
        matches = [world]
    else:
        roots = [world / "Plugins", *(world / d for d in read(project).get("AdditionalPluginDirectories", []))]
        matches = {p.parent.resolve() for root in roots for prefix in ("", "*/", "*/*/")
                   for p in root.glob(prefix + plugin + ".uplugin") if p.is_file()}
    check(len(matches) == 1 and (next(iter(matches)) / "Content" / (asset + ".umap")).resolve() == level,
          "missing, ambiguous or wrong native map mount")

    manifest = read(pinned(c, "buildManifest"))
    source = manifest["base_commit"]
    check(manifest["format"] == 1 and re.fullmatch("[0-9a-f]{40}", source)
          and sum(r["commit"] == source for r in c["repositories"]) == 1, "unbound build source commit")
    hashes = manifest["sha256"]
    engine = manifest["engine"]
    build = engine["build_id"]
    check(build and pinned(c, "engineModuleManifest") == editor.with_suffix(".modules")
          and read(editor.with_suffix(".modules"))["BuildId"] == build
          and all(sha(editor.parent / n) == engine["files"][n] for n in (editor.name, "UnrealEditor.modules")),
          "wrong build engine")
    target = [project.stem + "Editor", "Win64", "Development"]
    check(manifest["target"] == target, "wrong native target")

    def product(name):
        check(not re.search(r"[:\\]", name) and all(s not in ("", ".", "..") for s in name.split("/")),
              "invalid build product path")
        path = (world / name).resolve(strict=True)
        check(sha(path) == hashes["world/" + name], "build product hash mismatch: " + name)
        return path

    receipt = read(product("Binaries/Win64/" + target[0] + ".target"))
    check([receipt[k] for k in ("TargetName", "Platform", "Configuration")] == target
          and receipt["Version"]["BuildId"] == build, "UBT receipt mismatch")
    products = {p["Path"].removeprefix("$(ProjectDir)/") for p in receipt["BuildProducts"]
                if p["Path"].startswith("$(ProjectDir)/") and p["Path"].lower().endswith(".dll")}
    modules = {}
    for folder in sorted({name.rsplit("/", 1)[0] for name in products}):
        index = read(product(folder + "/UnrealEditor.modules"))
        check(index["BuildId"] == build, "UBT module build mismatch")
        for name, filename in index["Modules"].items():
            rel = folder + "/" + filename
            check(name not in modules and rel in products and Path(filename).name == filename
                  and filename == "UnrealEditor-" + name + ".dll", "conflicting UBT module")
            modules[name] = dict(path=str(product(rel)), sha256=hashes["world/" + rel])
    required = e["modules"]
    check(sorted(modules) == sorted(manifest["modules"]) and len(products) == len(modules)
          and isinstance(required, list) and required and {project.stem, *required} <= modules.keys(),
          "missing required UBT modules")
    return dict(sourceCommit=source, buildId=build, modules=modules,
                required=sorted({project.stem, *required}), manifestSHA256=c["pins"]["buildManifest"]["sha256"])


def loaded(c, build, paths):
    """Paths come directly from the module table of the running job's PID."""
    project = Path(c["pins"]["project"]["path"]).stem
    lookup = {Path(v["path"]).name.lower(): k for k, v in build["modules"].items()}
    found = {}
    for path in paths:
        p = Path(path)
        key = p.name.lower()
        if key in lookup or key.startswith("unrealeditor-" + project.lower()) and key.endswith(".dll"):
            name = lookup.get(key)
            check(name and name not in found, "foreign or duplicate UE module")
            expected = build["modules"][name]
            check(p.resolve(strict=True) == Path(expected["path"]) and sha(p) == expected["sha256"],
                  "loaded module differs from build")
            found[name] = expected["sha256"]
    check(set(build["required"]) <= found.keys(), "required module was not loaded")
    return found


def argv(c, sid, run, ports):
    e = c["entry"]
    p = c["pins"]
    args = [p["editor"]["path"], p["project"]["path"], e["map"], "-game", "-d3d12", "-windowed",
            "-ForceRes", "-ResX=1280", "-ResY=720", "-NoLiveCoding", "-NoHotReload", "-NoAnalytics",
            "-NoSaveConfig", "-nop4", "-nosplash", "-FORCELOGFLUSH",
            "-ini:Engine:[Audio]:UnfocusedVolumeMultiplier=1.0", "-ini:Engine:[HTTP]:HttpProxyAddress=",
            "-Port=" + str(e["gamePort"]), "-ModelContextProtocolPort=" + str(ports[1]),
            "-CausalStageRuntimeEndpoint=https://causal-stage.test:" + str(ports[0]),
            "-ini:Engine:[SSL]:OverrideCertificateBundlePath=" + Path(p["ca"]["path"]).as_posix(),
            "-CausalStageValidationRun=" + sid, "-UserDir=" + (run / "user").as_posix(),
            "-abslog=" + (run / "Trip.log").as_posix()]
    if "audience" in e:
        a = e["audience"]
        args.extend(["-AudienceInput", "-AudienceProvider=fixture", "-AudienceRoom=" + a["room"],
                     "-AudienceSession=" + a["session"], "-AudiencePort=" + str(a["port"])])
    return args
