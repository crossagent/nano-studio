"""Static capabilities. Importing a workflow must never start a measurement runtime."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ValidatorSpec:
    metrics: frozenset[str]
    inputs: tuple[str, ...]
    file_input: str
    folders: tuple[str, ...]


VALIDATORS = {
    "video_spec": ValidatorSpec(
        frozenset({"width", "height", "frames", "fps", "duration", "flat_run", "audio_tracks"}),
        ("video",), "video", ("Output", "Evidence")),
    "image_spec": ValidatorSpec(
        frozenset({"width", "height", "channels", "rgb"}),
        ("image",), "image", ("Source", "Evidence", "Output")),
    "mesh_transform": ValidatorSpec(
        frozenset({"matrix_delta"}), ("scene", "source", "target"), "scene", ("Work", "Source", "Evidence")),
    "mesh_uv": ValidatorSpec(
        frozenset({"uv_delta", "topology_match"}), ("scene", "reference", "target"), "scene", ("Work", "Source", "Evidence")),
    "projection_coverage": ValidatorSpec(
        frozenset({"coverage_ratio", "missed_samples", "samples"}),
        ("scene", "source", "target"), "scene", ("Work", "Source", "Evidence")),
}

CONTENT_VALIDATORS = frozenset({"audio"})
