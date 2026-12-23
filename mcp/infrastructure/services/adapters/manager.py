"""Service adapter for the configured local manager."""
from infrastructure.services import manager_client


def attach(key, unit, ep, credentials):
    if ep["adapter"] == "manager":
        return {"tool": "blender"} if key == "home-blender" else {}


def execute(key, args, probe):
    return manager_client.call("studio_dispatch", dict(key=key, inputs=args, probe=probe))


def invoke(key, unit, ep, args, probe, project_path):
    return execute(key, args, probe)
