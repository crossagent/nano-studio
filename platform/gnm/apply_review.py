"""Validate and apply explicit human review changes to a new GNM landmark dataset."""
from __future__ import annotations
import argparse,hashlib,json
from pathlib import Path
import numpy as np

def read(path):return json.loads(Path(path).read_text('utf-8-sig'))
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def apply_review(inputs, observations, review, model_fingerprint, vertex_indices):
    """Return copies. Unreviewed points and all initial weights stay unmodified.
    A human-marked hidden/uncertain point is excluded, never assigned new target.
    A corrected point uses original pixel coordinates mapped to fitter canvas.
    """
    if review.get('schema')!='GNM-GLR-click-review-v1' or review.get('point_count')!=729:
        raise ValueError('unexpected review schema or count')
    if review.get('model_fingerprint')!=model_fingerprint: raise ValueError('model version mismatch')
    points=np.asarray(observations['points']).copy(); weights=np.asarray(observations['weights']).copy();mask=np.asarray(observations['mask']).copy()
    n=len(inputs); assert points.shape==(1,n,1,729,2) and mask.shape==weights.shape==(1,n,1,729)
    if len(vertex_indices)!=729 or len(set(vertex_indices))!=729:raise ValueError('invalid vertex indices')
    lookup={r['id']:(i,r) for i,r in enumerate(inputs)}
    if len(lookup)!=n:raise ValueError('duplicate input IDs')
    seen=set();changes=[]
    for c in review['changes']:
        frame,r=lookup[c['image_id']]
        if c['image_sha256']!=r['sha256']:raise ValueError('image hash mismatch')
        k=c['point_id']
        if isinstance(k,bool) or not isinstance(k,int) or not 0<=k<729 or c['vertex']!=vertex_indices[k]:raise ValueError('point correspondence mismatch')
        idx=(frame,k)
        if idx in seen:raise ValueError('duplicate review decision')
        seen.add(idx)
        pad=np.asarray(r['pad_left_top'],dtype=float);scale=float(r['scale'])
        if not np.isfinite(scale) or scale<=0:raise ValueError('invalid image transform')
        original=np.asarray(c['initial_xy'],dtype=float)
        if original.shape!=(2,) or not np.isfinite(original).all() or np.max(np.abs(original*scale+pad-points[0,frame,0,k]))>0.02:raise ValueError('initial point mismatch')
        if c.get("provenance")=="agent_proposal":raise ValueError("agent proposal not confirmed by reviewer")
        state=c['status']
        if state in ('hidden','uncertain'):
            mask[0,frame,0,k]=False;weights[0,frame,0,k]=0.
        elif state in ('approved','corrected'):
            if state=='corrected':
                new=np.asarray(c['original_xy'],dtype=float)
                if new.shape!=(2,) or not np.isfinite(new).all() or (new<0).any() or (new>=r['native_wh']).any():raise ValueError('correction outside original image')
                if not mask[0,frame,0,k] or weights[0,frame,0,k]<=0:raise ValueError('masked/zero-weight GLR point needs separate approved weight policy; no automatic invention')
                points[0,frame,0,k]=new*scale+pad
        else:raise ValueError('invalid status')
        changes.append({'image_id':r['id'],'point_id':k,'status':state})
    return {'points':points,'weights':weights,'mask':mask},changes

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=Path,required=True);p.add_argument('--model-dir',type=Path,required=True)
    p.add_argument('--review',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();r=args.run;w=args.model_dir
    inf=read(r/'inputs.json')['fit'];meta=read(w/'glr/metadata.json');s=next(s for s in meta['signatures'] if s['signature_name']==meta['default_signature']);t=next(t for t in s['tasks'] if t['name']=='landmarks')['landmarks']
    fp={'glr_metadata_sha256':sha(w/'glr/metadata.json'),'gnm_head_sha256':sha(w/'gnm_head.npz')}
    for i in inf:
        fn=Path(i['file']);fn=fn if fn.is_absolute() else r/fn
        if sha(fn)!=i['sha256']:raise ValueError('source image changed')
    old=r/'fit/landmarks.npz';review=read(args.review)
    if args.output.resolve()==old.resolve() or args.output.exists():raise ValueError('output must be a new file')
    new,changes=apply_review(inf,np.load(old),review,fp,t['landmark_indices'])
    args.output.parent.mkdir(parents=True,exist_ok=True);np.savez_compressed(args.output,**new)
    manifest={'review_sha256':sha(args.review),'input_npz_sha256':sha(old),'output_npz_sha256':sha(args.output),'model_fingerprint':fp,'changes':changes}
    args.output.with_suffix('.review.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
    print('explicit reviewed points',len(changes),'output',args.output)
if __name__=='__main__':main()
