"""Independent action and film-art sign-off. A look anchor is only a reference."""
import base64,hashlib,re
from story_candidates import png_bytes
from runtime_config import RUNTIME,binding,pin,relative

SHOTS=('S01-010','S01-020','S01-030','S01-040','S02-03')
DIMENSIONS=('motion-continuity','film-art')

def reference(root,safe,shot):
    if shot not in SHOTS:raise ValueError('Unknown motion or film review shot')
    tag=shot.lower().replace('-','_')
    sha=pin('film_reference.'+tag)
    if not sha:return None
    location=binding('film_reference_location','runtime')
    if location not in ('runtime','project'):raise ValueError('Film reference must be under an authorized project or runtime root')
    base=RUNTIME if location=='runtime' else root
    f=safe(base/relative('film_reference_'+tag,'unconfigured.png'),base,True)
    if f.suffix.lower()!='.png' or not 24<f.stat().st_size<=12*1024*1024:
        raise ValueError('Invalid private look reference')
    data=f.read_bytes()
    if data[:8]!=b'\x89PNG\r\n\x1a\n' or hashlib.sha256(data).hexdigest()!=sha:
        raise ValueError('Look reference checksum differs from sealed image')
    _,w,h=png_bytes(base64.b64encode(data).decode('ascii'))
    if not (32<=w<=4096 and 32<=h<=4096 and w*h<=8388608):raise ValueError('Reference exceeds visual bounds')
    return (sha,data)

def metadata(root,safe,shot,origin):
    try:r=reference(root,safe,shot)
    except (OSError,ValueError):return None
    if not r:return None
    return dict(shot_id=shot,sha256=r[0],url=f'{origin}/film-reference/{shot}/{r[0]}',reference_only=True)

def current(history,dimension,shot,sha,frames,reference_sha=None):
    latest=next((t for t in history if t.get('review_dimension')==dimension and t.get('shot')==shot),None)
    if not latest or latest.get('sha')!=sha or latest.get('action')!='approve' or latest.get('reviewed_frames')!=[0,frames]:
        return None
    if dimension=='film-art' and (not reference_sha or latest.get('look_reference_sha256')!=reference_sha):
        return None
    return latest['id']

def stamp(root,safe,asset,review,shot,position,dimension,look_sha,whole_clip):
    if dimension not in DIMENSIONS or asset.get('category')!='shot' or asset.get('mime')!='video/mp4' or asset.get('purpose')!='production' or asset.get('audition'):
        raise ValueError('Use this review only on the exact played production shot')
    if not (asset.get('h3_provenance') or asset.get('h3_derivative')):
        raise ValueError('A Blender preview or still does not qualify for film sign-off')
    if asset.get('h3_provenance',{}).get('preview_only'):
        raise ValueError('A short technical pilot is not a formal delivery shot')
    shots=asset.get('shots') or []
    if len(shots)!=1 or shot not in SHOTS or shots[0]['id']!=shot or not position:
        raise ValueError('Select the exact shot and actual playback position')
    length=shots[0]['frames']
    if not 0<=position['clip_frame']<length:raise ValueError('Observed frame exceeds this clip')
    if review=='approve' and not whole_clip:raise ValueError('Approval requires an explicit review of the whole moving clip, not a first frame')
    if dimension=='film-art':
        ref=reference(root,safe,shot)
        if not ref or look_sha!=ref[0]:raise ValueError('Film-art requires the exact current visual-reference SHA')
    elif look_sha:raise ValueError('Look references belong only to film-art review')
    position.update(review_dimension=dimension,look_reference_sha256=look_sha or None,
                    reviewed_frames=[0,length] if whole_clip else None)
    return position
