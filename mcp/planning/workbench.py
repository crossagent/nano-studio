"""Read-only MCP App, authenticated browser view and static cloud introduction."""
import base64
import hashlib
import json
import secrets
from pathlib import Path
from typing import Any

from mcp.types import ToolAnnotations
from starlette.responses import HTMLResponse

from exchange import Id

_URI = "ui://studio/workbench.html"


def register(mcp, project_get, projects, settings, dashboard):
    @mcp.resource(_URI, name="Nano Studio · 规划与验收", mime_type="text/html;profile=mcp-app",
                  meta={"ui": {"prefersBorder": False}})
    def workbench() -> str:
        return _HTML

    @mcp.tool(meta={"ui": {"resourceUri": _URI, "visibility": ["model", "app"]},
                    "ui/resourceUri": _URI},
              annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False))
    def studio_workbench_open(project: Id | None = None) -> dict[str, Any]:
        """打开项目首页与工具设置，或查看指定项目的计划、任务与历史验收。"""
        listing = projects()
        if project is None:
            return dict(projects=listing, settings=settings)
        return dict(projection(project_get(project)), projects=listing, settings=settings)

    def projection(info, *, browser=False):
        # Positive field selection keeps signed envelopes, grants, and execution context off the page.
        tasks = []
        for task in info["tasks"]:
            summary = {k: task[k] for k in ("id", "goal", "state", "checkpoint", "activity", "planId",
                                              "workVersion", "aligned", "files", "prerequisites", "created",
                                              "reason", "meta") if k in task}
            if submission := task.get("submission"):
                summary["submission"] = {k: submission[k] for k in ("planVersion", "source", "outputs",
                                                                     "submitted") if k in submission}
                summary["submission"]["criteria"] = task["submittedCriteria"]
            if validation := task.get("validation"):
                receipt = validation["receipt"]
                summary["validation"] = dict(reviewed=validation["reviewed"], decisions=receipt["decisions"],
                                             observations=receipt["files"], artifacts=receipt["artifacts"])
            if "operator" in task:
                summary["approved"] = task["operator"]["approved"]
            tasks.append(summary)
        activities = [dict(id=a["id"], purpose=a["purpose"], **({"name": a["name"]} if a.get("name") else {})) for a in info["activities"]] if browser else info["activities"]
        return {**{k: info[k] for k in ("project", "goal", "repositories", "status", "plans")},
                "name": info.get("name",info["project"]), "activities": activities, "tasks": tasks}

    def browser_view(project):
        records = dashboard() if project is None else [project_get(project)]
        summaries = [projection(record, browser=True) for record in records]
        snapshot = dict(projects=summaries)
        if project is not None:
            snapshot.update(summaries[0])
        payload = json.dumps(snapshot, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
        nonce = secrets.token_urlsafe(24)
        page = _HTML.replace("<style>", f'<style nonce="{nonce}">').replace(
            "<script>", f'<script type="application/json" id="snapshot" nonce="{nonce}">{payload}</script>'
                        f'<script nonce="{nonce}">')
        policy = (f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return HTMLResponse(page, headers={"Vary":"Authorization", "Content-Security-Policy":policy, "Cache-Control":"private, no-store",
                                           "Referrer-Policy":"same-origin", "X-Content-Type-Options":"nosniff",
                                           "X-Robots-Tag":"noindex, nofollow"})

    return browser_view


_APP = Path(__file__).with_name("app")


def _asset(name: str) -> str:
    return (_APP / name).read_text(encoding="utf-8")


# Both MCP and browser views require a self-contained document.
_HTML = (_asset("index.html").removesuffix("\n")
         .replace("{{style.css}}", _asset("style.css"))
         .replace("{{flow.js}}", _asset("flow.js"))
         .replace("{{tasks.js}}", _asset("tasks.js"))
         .replace("{{main.js}}", _asset("main.js")))
_LANDING_CSS = "\n" + _asset("landing.css")
_LANDING_HTML = _asset("landing.html").removesuffix("\n").replace("{{landing.css}}", _LANDING_CSS)
_STYLE_HASH = base64.b64encode(hashlib.sha256(_LANDING_CSS.encode()).digest()).decode("ascii")


def landing_page():
    """Public cloud introduction. No browser snapshot or project access."""
    return HTMLResponse(_LANDING_HTML, headers={
        "Content-Security-Policy": (f"default-src 'none'; style-src 'sha256-{_STYLE_HASH}'; "
                                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })
