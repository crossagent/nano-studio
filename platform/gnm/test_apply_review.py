import unittest,numpy as np,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from apply_review import apply_review
class ReviewTest(unittest.TestCase):
 def setUp(self):
  self.i=[dict(id='test',sha256='test-hash',pad_left_top=[10,20],scale=.5,native_wh=[1000,1000])]
  self.o={'points':np.full((1,1,1,729,2),[60.,70.],dtype='float32'),'weights':np.ones((1,1,1,729),dtype='float32'),'mask':np.ones((1,1,1,729),dtype=bool)}
  self.f={'a':'b'};self.ids=list(range(200,929))
  self.review={'schema':'GNM-GLR-click-review-v1','point_count':729,'model_fingerprint':self.f,'changes':[dict(image_id='test',image_sha256='test-hash',point_id=1,vertex=201,initial_xy=[100,100],original_xy=[120,140],status='corrected'),dict(image_id='test',image_sha256='test-hash',point_id=2,vertex=202,initial_xy=[100,100],original_xy=[100,100],status='hidden')]}
 def test_explicit_changes_only(self):
  x,ch=apply_review(self.i,self.o,self.review,self.f,self.ids);self.assertEqual(len(ch),2);np.testing.assert_allclose(x['points'][0,0,0,1],[70,90]);self.assertFalse(x['mask'][0,0,0,2]);self.assertEqual(x['weights'][0,0,0,2],0);np.testing.assert_array_equal(x['points'][0,0,0,3:],self.o['points'][0,0,0,3:]);self.assertTrue(np.all(self.o['mask']))
 def test_model_mismatch(self):
  self.review['model_fingerprint']={'a':'c'}
  with self.assertRaises(ValueError):apply_review(self.i,self.o,self.review,self.f,self.ids)
 def test_wrong_vertex_or_hash(self):
  self.review['changes'][0]['vertex']=202
  with self.assertRaises(ValueError):apply_review(self.i,self.o,self.review,self.f,self.ids)
 def test_masked_correction_cannot_raise_weight(self):
  self.o['mask'][0,0,0,1]=False
  with self.assertRaises(ValueError):apply_review(self.i,self.o,self.review,self.f,self.ids)
 def test_only_reviewer_changes(self):
  self.review['changes'][0]['provenance']='agent_proposal'
  with self.assertRaises(ValueError):apply_review(self.i,self.o,self.review,self.f,self.ids)
if __name__=='__main__':unittest.main()
