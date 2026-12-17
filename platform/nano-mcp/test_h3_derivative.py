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
if __name__=='__main__':unittest.main()
