"""Reel scheduling and cockpit provenance tests only: no renderer and no network."""
import hashlib,json,sqlite3,tempfile,unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import reel_candidates as reel
import cockpit_h3 as cabin
import story_candidates as story
import motion_candidates as motion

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
 def test_latest_review_blocks_picture_or_dialogue(self):
  env=Fixture()
  with patch.object(reel,'FORMAL_SHA','a'*64):
   args=(None,env,env.refs(),{'sha256':'a'*64,'cockpit_dialogue':'Synthetic dialogue only'},Path,lambda p,*_:p,'dummy')
   cab=env.map['candidate-4'];cab['history'][0]['dialogue_status']='approved-original-dialogue'
   self.assertTrue(reel.plan(*args,'approved-original-dialogue',None)[0]['can_render'])
   cab['history'].insert(0,{**cab['history'][0],'id':'new-audio-review','dialogue_status':'unverified'})
   self.assertFalse(reel.plan(*args,'approved-original-dialogue',None)[0]['can_render'])
   self.assertTrue(reel.plan(*args,'dialogue-unverified-cut',None)[0]['can_render'])
   cab['history'].insert(0,{**cab['history'][0],'id':'latest-whole-return','shot':'','action':'return'})
   self.assertFalse(reel.plan(*args,'dialogue-unverified-cut',None)[0]['can_render'])

 def test_real_review_db_reopen(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);dbfile=root/'review.sqlite3';asset=root/'synthetic-placeholder.mp4'
   asset.write_bytes(b'only a hashing fixture, not a video')
   exact=hashlib.sha256(asset.read_bytes()).hexdigest()
   clip={'id':'synthetic-cabin','mime':'video/mp4','size':asset.stat().st_size,'sha256':exact,'relative_path':asset.name,
         'duration':4,'scene':'act01/scene02','shots':[{'id':'S02-03','clip_in_frame':0,'clip_out_frame_exclusive':96,'in_frame':0}]}
   with closing(sqlite3.connect(dbfile)) as db, db:
    db.row_factory=sqlite3.Row;story.init(db)
    db.execute('INSERT INTO story_candidate VALUES (?,?,?)',(clip['id'],json.dumps(clip),str(root)))
    point=motion.position(clip,'S02-03',1.25)
    point['dialogue_status']='approved-original-dialogue'
    story.review(db,clip,exact,'S02-03','approve','Synthetic separate appearance/audio audit',lambda:'now',point)
    with self.assertRaises(ValueError):story.review(db,clip,'wrong','S02-03','approve','wrong SHA',lambda:'now',point)
   with closing(sqlite3.connect(dbfile)) as db, db:
    db.row_factory=sqlite3.Row
    row=story.lookup(db,clip['id'])
    result=story.get(db,row,Path,lambda path,*_:Path(path),'http://127.0.0.1:1')
    audit=result['history'][0]
    self.assertEqual((audit['sha'],audit['shot'],audit['scene'],audit['clip_frame'],audit['dialogue_status']),
                     (exact,'S02-03','act01/scene02',30,'approved-original-dialogue'))
    self.assertEqual(result['status'],'pending')
 def test_unsupported_identity(self):
  class G:COMFY='http://127.0.0.1:8188'
  with self.assertRaises(ValueError):cabin.inspect(G(),{'comfy':G.COMFY},{},'S01-030',None,None,None)
if __name__=='__main__':unittest.main()
