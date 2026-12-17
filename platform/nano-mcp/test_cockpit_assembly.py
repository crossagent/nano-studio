"""Reel scheduling and cockpit provenance tests only: no renderer and no network."""
import unittest
from pathlib import Path
from unittest.mock import patch
import reel_candidates as reel
import cockpit_h3 as cabin

class Fixture:
 def __init__(self):
  self.map={}
  for i,(shot,scene,profile,start,stop) in enumerate(reel.DECLARED):
   marker=hex(i+1)[2:]*64
   x=dict(id=f'candidate-{i}',sha256=marker,source_sha256='a'*64,category='shot',purpose='production',mime='video/mp4',
          scene=scene,duration=(stop-start)/24,shots=[dict(id=shot,in_frame=start,out_frame_exclusive=stop,frames=stop-start)],
          h3_provenance=dict(source_profile=profile,engine='local ComfyUI MiniMax H3',prompt_id=f'non-live-{i}',raw_sha256=marker,raw_decoded={'audio':True}),
          relative_path='synthetic-no-media.mp4',history=[dict(id=f'review-{i}',sha=marker,shot=shot,action='approve')])
   self.map[x['id']]=x
 def lookup(self,db,key):return {'output':'.','info':self.map[key]} if key in self.map else None
 def get(self,db,value,*_):return value['info']
 def refs(self):return [dict(shot_id=v['shots'][0]['id'],artifact_id=v['id'],sha256=v['sha256']) for v in self.map.values()]

class CockpitAssembly(unittest.TestCase):
 def test_preview_not_dialogue_or_legacy(self):
  env=Fixture()
  with patch.object(reel,'FORMAL_SHA','a'*64):
   args=(None,env,env.refs(),{'sha256':'a'*64,'cockpit_dialogue':'Synthetic dialogue only'},Path,lambda p,*_:p,'dummy')
   p,_,_=reel.plan(*args,'dialogue-unverified-cut',None)
   self.assertEqual([x['clip_in_frame'] for x in p['shots']],[0,144,228,300,432])
   self.assertEqual(p['frame_count'],528);self.assertTrue(p['can_render'])
   self.assertIn('not final',p['delivery_status'])
   p,_,_=reel.plan(*args,'approved-original-dialogue',None)
   self.assertFalse(p['can_render'])
   cockpit=env.map['candidate-4']
   cockpit['history'][0]['dialogue_status']='approved-original-dialogue'
   p,_,srt=reel.plan(*args,'approved-original-dialogue',{'start_frame':440,'end_frame':524,'text':'Synthetic dialogue only'})
   self.assertTrue(p['can_render']);self.assertIn('00:00:18,333',srt)
   cockpit['h3_provenance']['source_profile']='cockpit-r02'
   with self.assertRaises(ValueError):reel.plan(*args,'approved-original-dialogue',None)
 def test_unsupported_identity(self):
  class G:COMFY='http://127.0.0.1:8188'
  with self.assertRaises(ValueError):cabin.inspect(G(),{'comfy':G.COMFY},{},'S01-030',None,None,None)
if __name__=='__main__':unittest.main()
