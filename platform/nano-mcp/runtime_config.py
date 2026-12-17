"""Nano runtime values belong outside the tracked application source tree."""
import json,os,re
from pathlib import Path

APP_DIR=Path(__file__).resolve().parent
PROJECT_ROOT=Path(os.environ.get("NANO_PROJECT_ROOT",APP_DIR.parents[1])).expanduser().resolve()
RUNTIME=Path(os.environ.get("NANO_RUNTIME_DIR",PROJECT_ROOT/'local'/'nano-mcp')).expanduser().resolve()
if RUNTIME==PROJECT_ROOT or RUNTIME==APP_DIR or RUNTIME.is_relative_to(APP_DIR):
    raise ValueError('Nano state must not be written to the source directory')
if RUNTIME.is_relative_to(PROJECT_ROOT) and not RUNTIME.is_relative_to(PROJECT_ROOT/'local'):
    raise ValueError('In-repository runtime must be under the ignored local/ directory')
PORT=int(os.environ.get("NANO_PORT","4292"))
if not 1024<=PORT<=65534:raise ValueError('Invalid local Nano port')
ORIGIN=f'http://127.0.0.1:{PORT}'

def file_json(path):
    if not path.is_file():return {}
    if path.is_symlink() or getattr(path.lstat(),'st_file_attributes',0)&1024 or path.stat().st_size>256*1024:
        raise ValueError('Unsafe local configuration file')
    value=json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value,dict):raise ValueError('Expected JSON object')
    return value

PROFILE=file_json(RUNTIME/'machine-profile.json')
PINS=file_json(RUNTIME/'production-pins.json')

def pin(key):
    x=PINS.get(key)
    if x is None:return ''
    if not isinstance(x,str) or not re.fullmatch('[0-9a-f]{32}|[0-9a-f]{64}',x):raise ValueError(f'Invalid production pin: {key}')
    return x

def executable(key, default):
    value=PROFILE.get(key)
    if value is None:return default
    p=Path(value).expanduser()
    if not p.is_absolute() or str(p).startswith(('\\\\','//')):raise ValueError('Configure an absolute local executable')
    if p.name.lower() not in ('ffmpeg.exe','ffmpeg','blender.exe','blender') and not p.name.lower().startswith('ffmpeg-win-'):
        raise ValueError('Unknown configured executable name')
    if not p.resolve(strict=True).is_file():raise ValueError('Configured executable missing')
    return p.resolve()

BINDINGS=file_json(RUNTIME/'production-bindings.json')

def binding(key,default):
    v=BINDINGS.get(key)
    if v is None:return default
    if type(v)!=type(default) or (isinstance(v,str) and (len(v)>400 or not v)) or (type(v) is int and not 0<=v<=2**63-1):
        raise ValueError('Invalid local production binding: '+key)
    return v

def relative(key,default):
    from pathlib import PurePosixPath
    v=binding(key,default)
    path=PurePosixPath(v)
    if path.is_absolute() or not path.parts or '..' in path.parts or ':' in v or chr(92) in v:
        raise ValueError('Production binding is not source-root relative: '+key)
    return Path(*path.parts)

def slug(key,default):
    v=binding(key,default)
    if not re.fullmatch('[A-Za-z0-9_-]+',v):raise ValueError('Invalid production identifier: '+key)
    return v
