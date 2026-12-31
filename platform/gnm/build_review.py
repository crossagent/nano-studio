from pathlib import Path
import hashlib,io,base64,json,sys
import numpy as np
from PIL import Image,ImageOps,ImageDraw,ImageFont
import argparse
parser=argparse.ArgumentParser(description='Build a local review from a completed official GNM run.')
parser.add_argument('--run',type=Path,required=True)
parser.add_argument('--model-dir',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--gnm-code',type=Path)
parser.add_argument('--stage', choices=['initial','fitted'], default='initial')
args=parser.parse_args()
R=args.run.resolve(); W=args.model_dir.resolve(); D=args.output.resolve()
D.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str((args.gnm_code or W/'gnm-code').resolve()))
from gnm.shape import gnm_numpy
m=gnm_numpy.GNM.from_custom_file(W/'gnm_head.npz')
model=np.load(W/'gnm_head.npz'); tris=model['triangles']
meta=json.loads((W/'glr/metadata.json').read_text());sig=next(s for s in meta['signatures'] if s['signature_name']==meta['default_signature']);ix=np.asarray(next(t for t in sig['tasks'] if t['name']=='landmarks')['landmarks']['landmark_indices']);assert len(ix)==len(set(ix))==729
regions={str(k):g[ix]>0 for k,g in zip(model['vertex_group_names'],model['vertex_groups'])}
labels=[('tongue','舌头'),('teeth','牙齿'),('eyes','眼球'),('ears','耳朵'),('nose_region','鼻部'),('upper_lip','上嘴唇'),('lower_lip','下嘴唇'),('left_orbital_region','左眼眶'),('right_orbital_region','右眼眶'),('left_brow_region','左眉'),('middle_brow_region','眉间'),('right_brow_region','右眉'),('forehead_region','额头'),('chin_region','下巴'),('left_cheek_region','左面颊'),('right_cheek_region','右面颊'),('left_zygomatic_region','左颧部'),('right_zygomatic_region','右颧部'),('left_infraorbital_region','左眼下'),('right_infraorbital_region','右眼下'),('left_temple_region','左太阳穴'),('right_temple_region','右太阳穴'),('left_parotid_region','左耳前'),('right_parotid_region','右耳前'),('upper_lip_region','上唇周围'),('lower_lip_region','下唇周围'),('skin','其他皮肤')]
def label(k):return next((cn for key,cn in labels if regions[key][k]),'其他')
landmarks=json.load(open(R/'inputs.json'))['fit'];o=np.load(R/'fit/landmarks.npz')
p=np.load(R/('fit/optimized.npz' if args.stage=='fitted' else 'fit/initial.npz'))
q=np.load(R/'fit/projected.npz') if args.stage=='fitted' else None
def camera_for(k):
 if q is not None:return q['w2c'][0,k,0],q['K'][0,k,0]
 from cv2 import Rodrigues
 def frame(name,dim):return np.broadcast_to(p[name],(1,len(landmarks),1,dim))[0,k,0]
 rot=Rodrigues(frame('rotation',3).astype(float))[0];pos=frame('position',3)
 camera=np.eye(4);camera[:3,:3]=rot;camera[:3,3]=-rot@pos
 fx,fy=frame('focal_length',2);cx,cy=frame('principal_point',2)
 return camera,np.array([[fx,0,cx],[0,fy,cy],[0,0,1]],float)
b=p['identity'].reshape(-1)
def occlusion(v,xy):
 # Visibility proxy: ray through projected mesh vertex; exact perspective-depth interpolation.
 t=xy[tris]; zz=v[tris,2]; good=(zz>1e-5).all(1)
 lo=t.min(axis=1)-1e-3;hi=t.max(axis=1)+1e-3
 out=[]
 for k in ix:
  x=xy[k]; z=v[k,2]
  eligible=good&(lo[:,0]<=x[0])&(hi[:,0]>=x[0])&(lo[:,1]<=x[1])&(hi[:,1]>=x[1]); u=t[eligible];d=zz[eligible]
  if len(u)==0:out.append(None);continue
  ab=u[:,1]-u[:,0];ac=u[:,2]-u[:,0];ap=x-u[:,0]
  det=ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0];valid=abs(det)>1e-7
  safe=np.where(valid,det,1.)
  w1=(ap[:,0]*ac[:,1]-ap[:,1]*ac[:,0])/safe;w2=(ab[:,0]*ap[:,1]-ab[:,1]*ap[:,0])/safe;w0=1-w1-w2
  inside=valid&(w0>=-1e-4)&(w1>=-1e-4)&(w2>=-1e-4)
  if not inside.any():out.append(None);continue
  depth=1/(w0[inside]/d[inside,0]+w1[inside]/d[inside,1]+w2[inside]/d[inside,2])
  out.append(float((z-depth.min())*1000))
 return out
def encode(img):
 f=io.BytesIO();img.save(f,format='JPEG',quality=93);return 'data:image/jpeg;base64,'+base64.b64encode(f.getvalue()).decode()
res=[]
for k,src in enumerate(landmarks):
 path=Path(src['file']);path=path if path.is_absolute() else R/path
 assert hashlib.sha256(path.read_bytes()).hexdigest()==src['sha256']
 im=ImageOps.exif_transpose(Image.open(path)).convert('RGB');assert list(im.size)==src['native_wh']
 e=p['expression'][0,k,0];r=p['rotations'][0,k,0];tr=p['translation'][0,k,0]
 v=m.vertex_positions_world(m.vertex_positions_bind_pose(b,e)+m.compute_pose_correctives(r),m.joint_positions_bind_pose(b),r,tr)
 cam,K=camera_for(k);vc=v@cam[:3,:3].T+cam[:3,3];px=vc@K.T;xy=px[:,:2]/px[:,2:]
 if q is not None:assert np.max(np.abs(xy[ix]-q['xy'][0,k,0]))<.01
 oc=occlusion(vc,xy);s=src['scale'];pad=np.array(src['pad_left_top']);pts=(o['points'][0,k,0]-pad)/s;proj=(xy[ix]-pad)/s
 bb=np.array(src['xyxy']);a=(bb[:2]-pad)/s;z=(bb[2:]-pad)/s;c=(a+z)/2;size=max(z-a)*1.22
 x0=max(0,int(c[0]-size/2));y0=max(0,int(c[1]-size/2));x1=min(im.width,int(c[0]+size/2));y1=min(im.height,int(c[1]+size/2))
 crop=im.crop((x0,y0,x1,y1));crop.thumbnail((840,840),Image.Resampling.LANCZOS);sw=crop.width/(x1-x0);sh=crop.height/(y1-y0)
 weights=o['weights'][0,k,0];mask=o['mask'][0,k,0];wcut=float(np.quantile(weights[mask],.10)) if mask.any() else 0
 rows=[]
 for i in range(729):
  inside=bool(mask[i] and 0<=pts[i,0]<im.width and 0<=pts[i,1]<im.height)
  blocked=oc[i] is not None and oc[i]>2.0
  internal=bool(regions['tongue'][i] or regions['teeth'][i])
  uncertain=oc[i] is None or weights[i]<wcut
  state='hidden' if not inside or blocked or internal else ('uncertain' if uncertain else 'candidate')
  rows.append(dict(id=i,vertex=int(ix[i]),region=label(i),xy=pts[i].round(3).tolist(),reprojected=proj[i].round(3).tolist(),display=[round((pts[i,0]-x0)*sw,3),round((pts[i,1]-y0)*sh,3)],reprojection_display=[round((proj[i,0]-x0)*sw,3),round((proj[i,1]-y0)*sh,3)],weight=round(float(weights[i]),7),depth_gap_mm=None if oc[i] is None else round(oc[i],3),state=state))
 res.append(dict(id=src['id'],kind=src['kind'],sha256=src['sha256'],width=crop.width,height=crop.height,original_wh=list(im.size),crop=[x0,y0,x1,y1],display_scale=[sw,sh],image=encode(crop),yaw=round(src.get('selection_yaw',0),1),pitch=round(src.get('selection_pitch',0),1),points=rows))
 print(src['id'],{state:sum(x['state']==state for x in rows) for state in ['candidate','uncertain','hidden']},flush=True)
manifest={'schema':'GNM-GLR-click-review-v1','model':'google GNM v4','point_count':729,'source':R.name+' — '+args.stage+' candidate; not human approved','projection_stage':args.stage,'visibility':'candidate = projected mesh self-visible and confidence threshold, not guaranteed real visibility; external occlusion needs human review. 66 tongue +22 teeth default hidden.','images':res}

# The sparse-68 landmarks are barycentric reference points, not equal to GLR vertices.
s=np.loadtxt((args.gnm_code or W/'gnm-code')/'gnm/shape/data/landmarks/head_sparse_68.txt')
tv=model['template_vertex_positions']; sp=(tv[s[:,::2].astype(int)]*s[:,1::2,None]).sum(1)
anchors={}
for i,p0 in enumerate(sp):
 if i<17 and i!=8: continue
 reg=(['chin_region'] if i==8 else ['left_brow_region','middle_brow_region','right_brow_region'] if i<=26 else ['nose_region'] if i<=35 else ['left_orbital_region','right_orbital_region'] if i<=47 else ['upper_lip','lower_lip','upper_lip_region','lower_lip_region'])
 mask=np.logical_or.reduce([regions[x] for x in reg]); dist=np.linalg.norm(tv[ix]-p0,axis=-1)*1000;dist[~mask]=np.inf;k=int(dist.argmin())
 if dist[k]<=2.5 and (k not in anchors or dist[k]<anchors[k]['template_distance_mm']):
  anchors[k]={'reference_68_index':i,'template_distance_mm':round(float(dist[k]),3),'basis':'nearest GLR vertex in same region to sparse-68 barycentric reference; proposed, not identical label'}
for side in [-1,1]:
 ear=np.where(regions['ears']&(tv[ix,0]*side>0))[0]
 if len(ear):
  for k in [int(ear[np.argmin(tv[ix[ear],1])]),int(ear[np.argmax(tv[ix[ear],1])])]: anchors[k]={'basis':'ear upper/lower template extremity candidate; user review'}
pn=['nose_region','left_orbital_region','right_orbital_region','left_brow_region','middle_brow_region','right_brow_region','upper_lip_region','lower_lip_region','upper_lip','lower_lip','ears','chin_region','eyes']
prof=set(np.where(np.logical_or.reduce([regions[k] for k in pn]))[0].tolist())|set(anchors)
edges=[[e['first'],e['second']] for e in next(t for t in sig['tasks'] if t['name']=='landmarks')['landmarks']['connectivity']]
assert len(edges)==637 and all(0<=j<729 for e in edges for j in e)
manifest['connectivity']=edges
manifest['model_fingerprint']={'glr_metadata_sha256':hashlib.sha256((W/'glr/metadata.json').read_bytes()).hexdigest(),'gnm_head_sha256':hashlib.sha256((W/'gnm_head.npz').read_bytes()).hexdigest()}
manifest['tiers']={'compact':sorted(anchors),'professional':sorted(prof),'full':list(range(729))}
manifest['anchor_basis']={str(k):x for k,x in anchors.items()}
payload=json.dumps(manifest,ensure_ascii=False,separators=(',',':'))
(D/'review-data.json').write_text(payload,encoding='utf8')
h=Path(__file__).with_name('template.html').read_text('utf8')
assert h.count('__DATA__')==1
(D/'GNM-729-Review.html').write_text(h.replace('__DATA__',payload),encoding='utf8')
print('tiers',{k:len(v) for k,v in manifest['tiers'].items()})
