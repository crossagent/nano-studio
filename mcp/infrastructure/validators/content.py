"""Trusted artifact validators operate on materialized snapshots."""
from infrastructure.validators.audio import validate_audio

CONTENT_CHECKS = {"audio": validate_audio}
