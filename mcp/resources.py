import re
import base64
import hashlib
import os
import uuid
from project import safe


def verify(p, key):
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('文件标识无效')
    f = safe(p / 'Objects' / key)
    with f.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest() != key:
            raise ValueError('快照校验失败')
    return f


def freeze(p, f):
    safe(f)
    directory = safe(p / 'Objects')
    directory.mkdir(exist_ok=True)
    tmp = directory / uuid.uuid4().hex
    digest = hashlib.sha256()
    try:
        with f.open('rb') as src, tmp.open('xb') as dst:
            while block := src.read(1024*1024):
                digest.update(block)
                dst.write(block)
        key = digest.hexdigest()
        target = safe(directory / key)
        if not target.exists():
            os.replace(tmp, target)
        else:
            verify(p,key)
        return key
    finally:
        tmp.unlink(missing_ok=True)


def image(p, key):
    f = verify(p,key)
    if f.stat().st_size > 5*1024*1024:
        raise ValueError('预览图请控制在 5 MiB 内')
    data = f.read_bytes()
    mime = 'png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'jpeg' if data.startswith(b'\xff\xd8') else None
    if not mime:
        raise ValueError('仅支持 PNG 或 JPEG 预览')
    return {'image': 'data:image/'+mime+';base64,'+base64.b64encode(data).decode()}
