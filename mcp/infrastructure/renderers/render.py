"""Execute one configured renderer. Native capture never falls back to a different engine."""
from pathlib import Path
from tempfile import TemporaryDirectory

from infrastructure.renderers.registry import renderer


def render(cfg: dict, src: Path, params: dict, context: dict | None = None) -> dict:
    engine = cfg["renderer"]
    spec = renderer(engine)
    if spec.capacity and not spec.capacity.acquire(blocking=False):
        raise ValueError(f"{engine} 预览正在运行，请等待结束")
    try:
        with TemporaryDirectory(prefix="studio-preview-") as tmp:
            return spec.render(cfg, src, params, context, Path(tmp))
    finally:
        if spec.capacity:
            spec.capacity.release()
