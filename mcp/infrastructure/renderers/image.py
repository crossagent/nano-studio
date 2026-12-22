"""Still image preview."""
from infrastructure.renderers.frames import picture


def render(cfg, src, params, context, work):
    return picture(src)
