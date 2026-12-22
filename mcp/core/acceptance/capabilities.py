"""Static validator contracts shared by pipeline compilation and measurement."""

METRICS = {
    "video_spec": {"width", "height", "frames", "fps", "duration", "flat_run", "audio_tracks"},
    "image_spec": {"width", "height", "channels", "rgb"},
    "mesh_transform": {"matrix_delta"},
    "mesh_uv": {"uv_delta", "topology_match"},
    "projection_coverage": {"coverage_ratio", "missed_samples", "samples"},
}
INPUTS = {
    "video_spec": ("video",),
    "image_spec": ("image",),
    "mesh_transform": ("scene", "source", "target"),
    "mesh_uv": ("scene", "reference", "target"),
    "projection_coverage": ("scene", "source", "target"),
}
