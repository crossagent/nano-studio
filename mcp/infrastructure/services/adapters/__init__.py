"""Trusted service adapters. Each owns its binding check and execution protocol."""


# Keep discovery cheap. Loading a broken provider must not affect unrelated services.
ADAPTERS = {"blender": "blender", "comfy-h3": "h3", "http": "http", "manager": "manager",
            "capcut": "capcut",
            "ue-creator": "creator", "cloud-video": "cloud_video"}

_ROUTES = {
    "capcut": lambda key, ep, unit: ep.get("kind") == "mcp_stdio" and unit.get("operation") == "capcut.session",
    "blender": lambda key, ep, unit: False,  # Explicit endpoint adapter only.
    "manager": lambda key, ep, unit: False,
    "ue-creator": lambda key, ep, unit: ep.get("kind") == "cli" and unit.get("operation") == "creator.refine",
    "comfy-h3": lambda key, ep, unit: key == "minimax-h3" and ep.get("kind") == "api" and not unit["effectiveCredential"],
    "http": lambda key, ep, unit: ep.get("kind") == "api" and bool(unit["effectiveCredential"]),
}


def eligible(name, key, ep, unit):
    if ep.get("adapter"):
        return ep["adapter"] == name
    if "runtime" in unit or name == "cloud-video":
        return "runtime" in unit and name == "cloud-video"
    route = _ROUTES.get(name)
    return route is None or route(key, ep, unit)
