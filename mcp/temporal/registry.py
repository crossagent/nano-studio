"""Role filtering over the operator-configured settings."""
from typing import Literal

Role = Literal["work", "validation"]


class Registry:
    def __init__(self, profiles):
        self.profiles = profiles

    def listing(self, role=None):
        rows = []
        for name, profile in self.profiles.items():
            if role is None or role in profile.capabilities:
                row = profile.model_dump()
                if role:
                    row["capabilities"] = {role: profile.capabilities[role]}
                    row["rules"] = {role: profile.rules[role]}
                rows.append(dict(id=name, **row))
        return dict(profiles=rows)
