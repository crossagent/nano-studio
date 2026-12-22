"""Locate and read the operator configuration without loading any service adapter."""

import os
from pathlib import Path

from infrastructure.storage.files import BASE, jread


def config_path() -> Path:
    return Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).absolute()


def config_file() -> dict:
    return jread(config_path())
