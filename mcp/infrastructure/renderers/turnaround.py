"""Display the reference sheet and two native Blender renders of the same model."""

from PIL import Image
from infrastructure.renderers.frames import data_uri, load_checked, webp_bytes


def rows(original, bald, assembled):
    # Rows stay separate until the final display step. Never use reference pixels in the assembly.
    w, h = bald.size
    if original.size != (w, h) or assembled.size != (w, h):
        raise ValueError("三排图的尺寸必须一致")
    sheet = Image.new("RGB", (w, 3 * h + 12), "#23262a")
    for i, row in enumerate((original, bald, assembled)):
        sheet.paste(row, (0, (h + 6) * i))
    sheet.thumbnail((2400, 2400))
    return dict(image=data_uri(webp_bytes(sheet, quality=95)),
                rowLabels=["原版三视图", "全妆光头", "光头＋验证发型"])


def blender_rows(original_path, work):
    frames = [load_checked(work / f"{i}.png", native=True) for i in range(6)]
    w, h = frames[0].size
    original = load_checked(original_path)
    if original.width * h != original.height * 3 * w or any(f.size != (w,h) for f in frames):
        raise ValueError("原图和 Blender 正侧背画幅不一致")
    strips = [Image.new("RGB", (3*w,h)) for _ in range(2)]
    for i, frame in enumerate(frames):
        strips[i//3].paste(frame, ((i%3)*w,0))
    return rows(original.resize((3*w,h), Image.Resampling.LANCZOS), *strips)
