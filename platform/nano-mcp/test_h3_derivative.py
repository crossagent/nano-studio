"""No HTTP/render: real temporary pinned files, exact source metadata and tamper gates."""
import hashlib,json,tempfile,types,unittest,uuid
from pathlib import Path
from unittest.mock import patch
import h3_derivative as d
from test_cockpit_assembly import Fixture
import reel_candidates as reel
def mark(p):return hashlib.sha256(p.read_bytes()).hexdigest()
class EditorialPlan(unittest.TestCase):
 def test_bound_current_return(self):
  with tempfile.TemporaryDirectory() as tmp:
   src=Path(tmp); asset=src/'synthetic-no-media.mp4';asset.write_bytes(b'synthetic-original')
   cut=src/'edited-test.mp4';cut.write_bytes(b'synthetic-local edit')
   receipt=src/'receipt.json'; recipe=src/'recipe.py';recipe.write_text('# not executed',encoding='utf8')
   fixtures=Fixture();a=fixtures.map['candidate-1'];a['h3_provenance']['prompt_id']=str(uuid.uuid4())
   a['sha256']=mark(asset);a['history'][0].update(sha=a['sha256'],action='return')
   raw=dict(shot='S01-020',source_candidate_id=a['id'],source_candidate_sha256=a['sha256'],
            source_raw_h3_sha256=a['h3_provenance']['raw_sha256'],source_return_record=a['history'][0]['id'],
            timeline_scene_frames=[144,228],local_frames=84,unique_frames=84,fps=24,candidate_sha256=mark(cut),candidate_bytes=cut.stat().st_size,
            formal_write=False,changed_luminosity=[{'frame':i} for i in range(64,76)],new_accents=[70,71],audio_processing={'kind':'synthetic'})
   receipt.write_text(json.dumps(raw),encoding='utf8')
   sealed={'local_editorial.media':mark(cut),'local_editorial.receipt':mark(receipt),'local_editorial.recipe':mark(recipe)}
   a['relative_path']=asset.name # Fixture output is resolved to the temporary local folder.
   def safe(q,root,required):return Path(q).resolve(strict=required)
   kwargs=dict(SHOT='S01-020',FRAMES=84,IN_FRAME=144,OUT_FRAME=228,EDIT_START=64,EDIT_STOP=76,ACCENT_IN=70,ACCENT_OUT=71,
               SOURCE_PROFILE='r6-original',ROOT=Path(),PATHS={'media':Path(cut.name),'receipt':Path(receipt.name),'recipe':Path(recipe.name)})
   with patch.multiple(d,**kwargs),patch.object(d,'pin',lambda x:sealed[x]):
    args=(None,fixtures,types.SimpleNamespace(ROOT=src),a['id'],a['sha256'],lambda _:src,safe,mark,'http://127.0.0.1:1',{'sha256':'a'*64})
    plan,source,original,edited=d.design(*args)
    self.assertFalse(plan['generation_submitted']);self.assertEqual(plan['frames'],84)
    self.assertEqual(plan['source_review'],a['history'][0]['id']);self.assertEqual(original,asset);self.assertEqual(edited,cut)
    a['history'][0]['action']='approve'
    with self.assertRaises(ValueError):d.design(*args)
    a['history'][0]['action']='return';cut.write_bytes(b'tampered')
    with self.assertRaises(ValueError):d.design(*args)
 def test_reel_checks_new_review_and_retained_same_sha_return(self):
  stories=Fixture();original=stories.map['candidate-1']
  original['history'][0]['action']='return'
  lineage=original['h3_provenance']
  new_sha='d'*64
  child={**original,'id':'editorial-child','sha256':new_sha,'history':[],
         'predecessor':{'id':original['id'],'sha256':original['sha256']},'h3_provenance':None,
         'h3_derivative':{'source_profile':lineage['source_profile'],'output_sha256':new_sha,'generation_submitted':False,
                          'parent_id':original['id'],'parent_sha256':original['sha256'],'original_raw_sha256':lineage['raw_sha256'],
                          'original_prompt_id':lineage['prompt_id'],'source_review':original['history'][0]['id'],
                          'verified_timing':{'audio':True},'treatment':'synthetic local edit'}}
  refs=stories.refs()
  refs[1]={'shot_id':'S01-020','artifact_id':'editorial-child','sha256':new_sha}
  stories.map['editorial-child']=child
  args=(None,stories,refs,{'sha256':'a'*64},Path,lambda p,*_:p,'fixture','dialogue-unverified-cut',None)
  with patch.multiple(reel,FORMAL_SHA='a'*64,EDITORIAL_SHOT='S01-020'):
   self.assertFalse(reel.plan(*args)[0]['can_render'])
   child['history'].append({'shot':'S01-020','sha':new_sha,'action':'approve','id':'new-review'})
   self.assertTrue(reel.plan(*args)[0]['can_render'])
   original['history'].clear()
   with self.assertRaisesRegex(ValueError,'Original same-SHA return'):reel.plan(*args)
class ExteriorFlashTransport(unittest.TestCase):
 def test_full_raster_window_and_proxy_locality(self):
  w,h,n=128,128,4
  size=w*h*3//2
  proof=bytearray(size*n)
  proof[size:size+w*h]=bytes([4])*(w*h)
  a=(n,1,3)
  self.assertEqual(d.raster_metrics(proof,*a,True,w,h)['outside_local_peak'],0)
  proof[0]=1
  with self.assertRaisesRegex(ValueError,'beyond'):d.raster_metrics(proof,*a,True,w,h)
  within_limit=bytearray(size*n)
  within_limit[0]=24
  self.assertEqual(d.raster_metrics(within_limit,*a,False,w,h)['proxy_max_pixel_delta'],24)
  corrupt=bytearray(size*n)
  for row in range(16):corrupt[row*w:row*w+16]=bytes([22])*16
  with self.assertRaisesRegex(ValueError,'re-encoding'):d.raster_metrics(corrupt,*a,False,w,h)
  corrupt=bytearray(size*n);corrupt[w*h]=65
  with self.assertRaisesRegex(ValueError,'re-encoding'):d.raster_metrics(corrupt,*a,False,w,h)
 def test_bound_exterior_profiles_and_old_lane_are_not_interchangeable(self):
  correct={'local_editorial_exterior_020_edit_in':9,'local_editorial_exterior_020_edit_out':18}
  with patch.object(d,'binding',side_effect=lambda k,z: correct.get(k,z)):
   self.assertEqual(d.edit_scope(d.EXT020)[:6],('S01-020',84,144,228,9,18))
   self.assertEqual(d.edit_scope(d.EXT040)[:6],('S01-040',132,300,432,0,0))
  original=Fixture()
  source=original.map['candidate-1']
  arg=(None,original,object(),source['id'],source['sha256'],None,None,None,None,{'sha256':'a'*64},d.EXT020)
  for edit in ((8,18),(9,19),(61,77)):
   with patch.object(d,'binding',side_effect=lambda k,z:edit[0] if k.endswith('_edit_in') else edit[1] if k.endswith('_edit_out') else z):
    with self.assertRaisesRegex(ValueError,'machine-local editorial scope'):d.design(*arg)
  with patch.object(d,'binding',side_effect=lambda k,z:correct.get(k,z)):
   with self.assertRaisesRegex(ValueError,'exact original generated H3'):d.design(*arg)
  self.assertNotEqual(d.edit_scope(d.PROFILE)[-1],d.edit_scope(d.EXT020)[-1])
 def test_timing_and_actual_frame_sar(self):
  from subprocess import CompletedProcess
  trace='Video: ffv1\n'+''.join(f'n:{i} pts:{i} pts_time:{round(i/24,3)} sar:1/1 s:608x256\n' for i in range(132))
  verify=lambda: d.master_timing('master.mkv',132,lambda p,*_:p,lambda _:'')
  with patch.object(d.subprocess,'run',return_value=CompletedProcess([],0,'',trace)):
   self.assertEqual(verify()['frames'],132)
  for tampered in (trace.replace('pts_time:0.125 ','pts_time:0.2 '),trace.replace('sar:1/1','sar:2/1',1)):
   with patch.object(d.subprocess,'run',return_value=CompletedProcess([],0,'',tampered)):
    with self.assertRaisesRegex(ValueError,'24 fps'):verify()

if __name__=='__main__':unittest.main()
