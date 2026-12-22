"""Dispatch a service selected and authorized by the application."""

from infrastructure.services import client, h3, http


def execute(result, key, args, probe, project_path=None):
    unit = result["services"][key]
    ep = result["endpoints"][unit["endpoint"]]
    if unit.get("adapter") == "comfy-h3":
        return h3.execute(project_path, args, probe)
    if ep["kind"] == "api" and not ep["adapter"]:
        return http.execute(unit, ep, args, probe)
    return client.execute(key, args, probe, project_path=project_path)
