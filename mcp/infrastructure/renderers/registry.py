"""Native capabilities and resource limits scoped to each renderer."""

from dataclasses import dataclass
from importlib import import_module
from threading import BoundedSemaphore
from typing import Callable


def _lazy(name):
    def run(*args, **kwargs):
        try:
            render = import_module(f".{name}", __package__).render
        except Exception as exc:
            raise ValueError(f"预览器 {name} 加载失败 · {exc}") from exc
        return render(*args, **kwargs)

    return run


@dataclass(frozen=True)
class Renderer:
    extensions: frozenset[str]
    render: Callable
    executable: bool = False
    fit_pair: bool = False
    capacity: BoundedSemaphore | None = None


RENDERERS = {
    "image": Renderer(frozenset({".png", ".jpg", ".jpeg", ".webp", ".tga", ".psd"}), _lazy("image")),
    "text": Renderer(frozenset({".md", ".txt", ".xml", ".fcpxml", ".edl"}), _lazy("text")),
    "media": Renderer(frozenset({".mp4", ".wav", ".flac", ".mp3"}), _lazy("media"), executable=True),
    "blender": Renderer(
        frozenset({".blend"}), _lazy("blender"), executable=True, capacity=BoundedSemaphore(1)
    ),
    "unreal": Renderer(
        frozenset({".uproject", ".uasset", ".umap"}),
        _lazy("unreal"),
        executable=True,
        fit_pair=True,
        capacity=BoundedSemaphore(1),
    ),
}


def renderer(name):
    if name not in RENDERERS:
        raise ValueError(f"未知预览器: {name}")
    return RENDERERS[name]
