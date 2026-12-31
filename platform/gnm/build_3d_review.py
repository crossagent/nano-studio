"""Package a completed native GNM/Blender result for the offline Editor MCP. No fitting."""
from __future__ import annotations
import argparse,base64,hashlib,json
from pathlib import Path
import numpy as np

def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def pack(review_path,inputs_path,candidate_path,posed_path,projection_path,registration_path,blend_path,output):
    data=json.loads(review_path.read_text('utf8'))
    if data['projection_stage']!='fitted' or data['point_count']!=729:raise ValueError('fitted 729 review data required')
    inputs=json.loads(inputs_path.read_text('utf8'))['fit']
    if len(inputs)!=len(data['images']):raise ValueError('image count mismatch')
    n=np.load(candidate_path,allow_pickle=False);p=np.load(posed_path,allow_pickle=False);q=np.load(projection_path,allow_pickle=False)
    if not np.array_equal(n['identity'],p['identity']) or n['identity'].shape!=(253,):raise ValueError('chosen native identity changed')
    fields=[i['id'] for i in data['images']]
    if fields!=p['ids'].tolist() or fields!=q['ids'].tolist() or fields!=[i['id'] for i in inputs]:raise ValueError('image order mismatch')
    faces=n['faces'];idx=q['vertex_index'];T=np.array(json.loads(registration_path.read_text('utf8'))['candidate_native_m_to_n2_mm'])
    if n['xyz'].shape!=(17821,3) or faces.shape!=(35324,3) or idx.shape!=(729,) or len(np.unique(idx))!=729 or idx.min()<0 or idx.max()>=17821 or faces.min()<0 or faces.max()>=17821 or T.shape!=(4,4):raise ValueError('GNM native topology mismatch')
    if p['vertices'].shape!=(1,len(fields),1,17821,3) or q['xy_canvas_px'].shape!=(len(fields),729,2):raise ValueError('posed/projection shapes mismatch')
    if not np.isfinite(T).all() or not np.isfinite(n['xyz']).all() or not np.isfinite(p['vertices']).all() or not np.isfinite(q['xy_canvas_px']).all():raise ValueError('nonfinite geometry or projection')
    if p['landmark_proj'].shape!=(1,len(fields),1,729,2) or np.max(abs(q['xy_canvas_px']-p['landmark_proj'][0,:,0]))>.01:raise ValueError('actual Blender projections do not match GNM fitted camera')
    s=np.linalg.svd(T[:3,:3],compute_uv=False)
    if not np.allclose(s,s[0],rtol=1e-7,atol=1e-7) or np.linalg.det(T[:3,:3])<=0:raise ValueError('registration must preserve shape')
    def enc(x,t):return base64.b64encode(np.asarray(x,dtype=t,order='C').tobytes()).decode()
    def convert(x):
        y=x@T[:3,:3].T+T[:3,3]
        return y[:,[0,2,1]]*np.array([1,1,-1])
    base=convert(n['xyz']);scale=1.65/np.ptp(base,axis=0).max()
    def frame(x):
        v=convert(x);v=(v-(v.max(0)+v.min(0))/2)*scale
        f=v[faces];normal=np.cross(f[:,1]-f[:,0],f[:,2]-f[:,0]);N=np.zeros_like(v)
        for k in range(3):np.add.at(N,faces[:,k],normal)
        N=N/np.maximum(1e-9,np.linalg.norm(N,axis=1,keepdims=True))
        return dict(vertices=enc(v,'<f4'),normals=enc(N,'<f4'))
    data['mesh_viewer']={'vertex_count':17821,'triangle_count':35324,'triangles':enc(faces,'<u2'),'frames':{'neutral':frame(n['xyz'])},'identity_sha256':hashlib.sha256(n['identity'].tobytes()).hexdigest(),'vertex_index_sha256':hashlib.sha256(idx.tobytes()).hexdigest(),'position_note':'only global uniform display scale and center; no mesh edit'}
    data['projection_stage']='blender_final'
    data['projection_fingerprint']={'blender_sha256':sha(blend_path),'projection_npz_sha256':sha(projection_path),'fixed_material_source':'geometry review; no texture or per-photo adjustment'}
    for k,(im,source) in enumerate(zip(data['images'],inputs)):
        if im['sha256']!=source['sha256'] or im['original_wh']!=source['native_wh'] or [x['vertex'] for x in im['points']]!=idx.tolist():raise ValueError('image/hash or point mapping mismatch')
        uv=(q['xy_canvas_px'][k]-np.asarray(source['pad_left_top']))/source['scale']
        for j,row in enumerate(im['points']):
            if np.max(abs(np.asarray(row['reprojected'])-uv[j]))>.025:raise ValueError('actual Blender pixel projection differs from recorded fitted coordinate')
            row['reprojected']=uv[j].round(3).tolist()
            row['reprojection_display']=((uv[j]-np.asarray(im['crop'][:2]))*np.asarray(im['display_scale'])).round(3).tolist()
        data['mesh_viewer']['frames'][im['id']]=frame(p['vertices'][0,k,0])
        im['fit_input']=True
        im.pop('render_image',None);im.pop('makeup_image',None)
    data['source']='Native GNM final Blender projection / human semantic review; no approval inferred'
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x',encoding='utf8') as f:json.dump(data,f,ensure_ascii=False,separators=(',',':'))
    return {'images':len(fields),'point_count':729,'tiers':{k:len(v) for k,v in data['tiers'].items()},'projection_fingerprint':data['projection_fingerprint']}

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('review-data','inputs','candidate','posed','projection','registration','blend','output'):
        cli.add_argument('--'+name,type=Path,required=True)
    a=cli.parse_args()
    print(json.dumps(pack(a.review_data,a.inputs,a.candidate,a.posed,a.projection,a.registration,a.blend,a.output),ensure_ascii=False))
if __name__=='__main__':main()
