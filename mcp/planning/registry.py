"""Tool group filtering over the operator-configured settings."""
from typing import Literal

ToolGroup = Literal["work", "validation"]


class Registry:
    def __init__(self, profiles):
        self.profiles = profiles

    def listing(self, group=None):
        rows = []
        for name, profile in self.profiles.items():
            if group is None or group in profile.capabilities:
                row = profile.model_dump()
                if group:
                    row["capabilities"] = {group: profile.capabilities[group]}
                    row["rules"] = {group: profile.rules[group]}
                rows.append(dict(id=name, **row))
        return dict(profiles=rows)
