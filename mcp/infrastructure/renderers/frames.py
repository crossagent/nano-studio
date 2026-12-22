"""Decode stills and prepare native frames for transport."""
import base64
import io
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def webp_bytes(image: Image.Image, quality: int = 92) -> bytes:
    data = io.BytesIO()
    image.save(data, format="WEBP", quality=quality)
    return data.getvalue()


def data_uri(raw: bytes, mime: str = "image/webp") -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def load_checked(path: Path, native: bool = False) -> Image.Image:
    with Image.open(path) as source:
        if source.width * source.height > 64000000:
            raise ValueError("预览图超过 6400 万像素")
        result = ImageOps.exif_transpose(source).convert("RGB")
        if native and all(hi - lo < 3 for lo, hi in result.getextrema()):
            raise ValueError("渲染画面近似纯色，请检查几何可见性、相机及灯光")
        return result


def picture(path: Path, native: bool = False) -> dict:
    result = load_checked(path, native=native)
    result.thumbnail((1024, 1024))
    return {"image": data_uri(webp_bytes(result))}


def compose_contact_sheet(
    frame_items: list[tuple[Path, str]], native: bool = True
) -> bytes:
    if not frame_items:
        raise ValueError("联系表没有可用帧")
    loaded: list[tuple[Image.Image, str]] = []
    for path, label in frame_items:
        img = load_checked(path, native=native)
        img.thumbnail((384, 384))
        loaded.append((img, label))
    count = len(loaded)
    cols = 1 if count == 1 else 2 if count <= 4 else 3 if count <= 9 else 4
    rows = math.ceil(count / cols)
    tile_w = max(im.width for im, _ in loaded)
    tile_h = max(im.height for im, _ in loaded)
    bar_h = 24
    pad = 8
    sheet = Image.new(
        "RGB",
        (cols * tile_w + (cols + 1) * pad, rows * (tile_h + bar_h) + (rows + 1) * pad),
        (16, 20, 28),
    )
    draw = ImageDraw.Draw(sheet)
    for idx, (img, label) in enumerate(loaded):
        r, c = divmod(idx, cols)
        x = pad + c * (tile_w + pad)
        y = pad + r * (tile_h + bar_h + pad)
        ox = x + (tile_w - img.width) // 2
        oy = y + (tile_h - img.height) // 2
        sheet.paste(img, (ox, oy))
        draw.rectangle([x, y + tile_h, x + tile_w, y + tile_h + bar_h], fill=(28, 35, 48))
        draw.text((x + 6, y + tile_h + 6), str(label)[:42], fill=(228, 234, 245))
    return webp_bytes(sheet, quality=90)
