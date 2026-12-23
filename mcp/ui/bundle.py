"""Assemble trusted local components into one offline MCP App resource."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).parent
SHELL = (
    "dom",
    "components/document",
    "mcp-client",
    "credential-entry",
    "home",
    "assets",
    "collections",
    "references",
    "pipeline",
    "tasks",
    "components/preview",
    "components/editable",
    "components/artifacts",
    "main",
)


def _read(path):
    return path.read_text(encoding="utf-8")


def _registry(folder, styles):
    entries = []
    for path in sorted((ROOT / folder).glob("*/render.js")):
        name = path.parent.name
        if not re.fullmatch("[a-z][a-z0-9_]*", name):
            raise ValueError(f"Invalid component name: {name}")
        css = path.with_name("style.css")
        if css.is_file():
            styles.append(_read(css))
        # Each renderer has a private lexical scope, outside the application shell.
        entries.append(f"{json.dumps(name)}: (() => {{\n{_read(path)}\nreturn render\n}})()")
    return "Object.freeze({__proto__:null,\n" + ",\n".join(entries) + "\n})"


def workbench_html():
    styles = [_read(ROOT / "base.css")]
    editors = _registry("editors", styles)
    views = _registry("views", styles)
    previews = _registry("previews", styles)
    shell = "\n".join(_read(ROOT / (name + ".js")) for name in SHELL)
    script = (
        '"use strict";\n'
        "(function(EDITOR_VIEWS, ARTIFACT_VIEWS, PREVIEW_VIEWS){\n"
        # Local markdown-it 15.2.0 UMD, isolated from the MCP host.
        + "const module = { exports: {} }, exports = module.exports;\n"
        + _read(ROOT / "vendor/markdown-it.min.js") + "\n"
        + shell
        + "\n})(\n"
        + editors
        + ",\n"
        + views
        + ",\n"
        + previews
        + "\n);"
    )
    return (
        _read(ROOT / "workbench.html")
        .replace("/* STUDIO_STYLES */", "\n".join(styles))
        .replace("/* STUDIO_APP */", script)
    )
