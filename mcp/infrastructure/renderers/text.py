"""Bounded text preview."""


def render(cfg, src, params, context, work):
    if src.stat().st_size > 262144:
        raise ValueError("文本预览上限为 256 KiB")
    return {"text": src.read_text(encoding="utf-8-sig")}
