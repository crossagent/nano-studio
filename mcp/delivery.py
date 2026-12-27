"""Inputs shared only by local execution roles."""
import base64
import os
from pathlib import Path
from typing import Literal
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from exchange import Contract, Id


class WorkingAgent(Contract):
    role: Literal["working_agent"]
    agent: Id
    environment: Id | None = None
    repositories: dict[Id, str]


def local(value):
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(("//", chr(92)*2)):
        raise ValueError("expected a local absolute operator path")
    return path.resolve()


def signing_key():
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(
        os.environ.pop("STUDIO_SIGNING_KEY"), validate=True))
