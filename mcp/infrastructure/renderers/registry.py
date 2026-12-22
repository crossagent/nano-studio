"""Native capabilities and resource limits scoped to each renderer."""
from dataclasses import dataclass
from threading import BoundedSemaphore
from typing import Callable

from infrastructure.renderers import blender, image, media, text, unreal


@dataclass(frozen=True)
class Renderer:
    extensions: frozenset[str]
    render: Callable
    executable: bool = False
    fit_pair: bool = False
    capacity: BoundedSemaphore | None = None


RENDERERS = {
    "image": Renderer(frozenset({".png", ".jpg", ".jpeg", ".webp", ".tga", ".psd"}), image.render),
    "text": Renderer(frozenset({".md", ".txt", ".xml", ".fcpxml", ".edl"}), text.render),
    "media": Renderer(frozenset({".mp4", ".wav", ".flac", ".mp3"}), media.render, executable=True),
    "blender": Renderer(frozenset({".blend"}), blender.render, executable=True, capacity=BoundedSemaphore(1)),
    "unreal": Renderer(frozenset({".uproject", ".uasset", ".umap"}), unreal.render,
                       executable=True, fit_pair=True, capacity=BoundedSemaphore(1)),
}


def renderer(name):
    if name not in RENDERERS:
        raise ValueError(f"未知预览器: {name}")
    return RENDERERS[name]
