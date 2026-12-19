"""Small neutral wireframe from real static GLB triangle geometry, never a source file transfer."""
import binascii
import json
import math
import struct
import zlib

WIDTH, HEIGHT = 240, 135


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data))


def _png(rgb):
    row = WIDTH * 3
    raw = b"".join(b"\0" + rgb[y:y + row] for y in range(0, len(rgb), row))
    return (b"\x89PNG\r\n\x1a\n" +
            _chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)) +
            _chunk(b"IDAT", zlib.compress(raw, 7)) + _chunk(b"IEND", b""))


def render(raw):
    if len(raw) < 28:
        return None
    magic, version, length, json_size, kind = struct.unpack_from("<4sIII4s", raw)
    binary = 20 + json_size
    if (magic, version, length, kind) != (b"glTF", 2, len(raw), b"JSON") or json_size > 1024 * 1024:
        return None
    size, kind = struct.unpack_from("<I4s", raw, binary)
    offset = binary + 8
    if kind != b"BIN\0" or offset + size != len(raw):
        return None
    g = json.loads(raw[20:binary])
    if (len(g["buffers"]) != 1 or g["buffers"][0].get("uri") or g.get("extensionsRequired")
            or g.get("skins") or g.get("animations")):
        return None
    roots = g["scenes"][g.get("scene", 0)]["nodes"]
    # Flat static representations are sufficient for cards; other meshes can provide a real companion image.
    if len(roots) != 1:
        return None
    node = g["nodes"][roots[0]]
    if node.get("children") or node.get("matrix") or node.get("weights"):
        return None
    [primitive] = g["meshes"][node["mesh"]]["primitives"]
    if primitive.get("mode", 4) != 4 or primitive.get("targets") or primitive.get("extensions"):
        return None

    def accessor(idx, position):
        a = g["accessors"][idx]
        b = g["bufferViews"][a["bufferView"]]
        k = a["componentType"]
        if b.get("buffer") != 0 or a.get("sparse") or a.get("normalized") or a["count"] < 3:
            raise ValueError("Unsupported accessor")
        if position:
            if k != 5126 or a["type"] != "VEC3":
                raise ValueError("Unsupported vertex format")
            fmt = "<fff"
        else:
            if a["type"] != "SCALAR":
                raise ValueError("Unsupported index format")
            fmt = {5121: "<B", 5123: "<H", 5125: "<I"}[k]
        width = struct.calcsize(fmt)
        start, stride = a.get("byteOffset", 0), b.get("byteStride", width)
        base = b.get("byteOffset", 0)
        limit = min(size, g["buffers"][0]["byteLength"])
        if (min(start, base) < 0 or stride < width or
            start + width + (a["count"] - 1) * stride > b["byteLength"] or
            base + b["byteLength"] > limit):
            raise ValueError("Invalid geometry bounds")

        def read(i):
            if i < 0 or i >= a["count"]:
                raise ValueError("Invalid vertex index")
            return struct.unpack_from(fmt, raw, offset + base + start + i * stride)
        return a["count"], read

    count, vertex = accessor(primitive["attributes"]["POSITION"], True)
    total, ix = accessor(primitive["indices"], False) if "indices" in primitive else (count, lambda i: (i,))
    if total % 3:
        return None
    triangles = []
    for i in range(0, total // 3, max(1, math.ceil(total / 3 / 800))):
        triangle = []
        for k in range(3):
            x, y, z = vertex(ix(3*i + k)[0])
            s = node.get("scale", [1, 1, 1])
            x, y, z = x*s[0], y*s[1], z*s[2]
            if not all(math.isfinite(v) and abs(v) < 1e12 for v in (x, y, z)):
                return None
            # Honor node rotation; translation does not affect framing of a single mesh.
            a,b,c,d = node.get("rotation", [0,0,0,1])
            u,v,w = 2*(b*z-c*y),2*(c*x-a*z),2*(a*y-b*x)
            x,y,z = x+d*u+b*w-c*v,y+d*v+c*u-a*w,z+d*w+a*v-b*u
            triangle.append((.86*x+.5*z,.92*y+.19*x-.34*z))
        triangles.append(triangle)
    points = [v for t in triangles for v in t]
    for point in points:
        if not all(math.isfinite(v) for v in point):
            return None
    lo, hi = tuple(map(min, zip(*points))), tuple(map(max, zip(*points)))
    span = max(hi[0]-lo[0],hi[1]-lo[1])
    if span == 0:
        return None
    fit = min((WIDTH-20)/max((hi[0]-lo[0])/span,.001), (HEIGHT-20)/max((hi[1]-lo[1])/span,.001))
    rgb = bytearray(b"\x12\x1a\x28" * (WIDTH*HEIGHT))
    for triangle in triangles:
        pixels = [(round(WIDTH/2+(((x-lo[0])/span)-(hi[0]-lo[0])/span/2)*fit),
                   round(HEIGHT/2-(((y-lo[1])/span)-(hi[1]-lo[1])/span/2)*fit)) for x,y in triangle]
        for (x,y),(u,v) in zip(pixels, pixels[1:]+pixels[:1]):
            steps = max(abs(u-x), abs(v-y), 1)
            for j in range(steps+1):
                xi, yi = round(x+(u-x)*j/steps), round(y+(v-y)*j/steps)
                if 0 <= xi < WIDTH and 0 <= yi < HEIGHT:
                    pos = 3*(xi + yi*WIDTH)
                    rgb[pos:pos+3] = b"\x67\xc5\xc9"
    return _png(rgb)
