import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import film_review as film
import reel_candidates as reel
from test_cockpit_assembly import Fixture

class FilmGuards(unittest.TestCase):
 def test_legacy_approve_only_draft_then_scoped_revocation(self):
  env=Fixture();sha='a'*64; image='b'*64
  formal={'sha256':sha,'cockpit_dialogue':'Synthetic reference'}
  with patch.object(reel,'FORMAL_SHA',sha),patch.object(film,'metadata',return_value={'sha256':image}):
   args=(None,env,env.refs(),formal,Path,lambda p,*_:p,'origin','dialogue-unverified-cut',None,'',Path('.'))
   draft=reel.plan(*args)[0]
   assert draft['can_render'] and not draft['film_picture_inputs_ready'] and not draft['can_adopt']
   assert not reel.plan(*args,'film-picture-review')[0]['can_render']
   for i,x in enumerate(env.map.values()):
    shot=x['shots'][0]
    for kind in film.DIMENSIONS:
     x['history'].insert(0,dict(id=str(i)+kind,sha=x['sha256'],shot=shot['id'],action='approve',review_dimension=kind,
                 reviewed_frames=[0,shot['frames']],look_reference_sha256=image if kind=='film-art' else None))
   release=reel.plan(*args,'film-picture-review')[0]
   assert release['can_render'] and release['film_picture_inputs_ready'] and not release['whole_reel_approved'] and not release['can_adopt']
   a=env.map['candidate-4']
   a['history'].insert(0,dict(a['history'][0],action='return'))
   assert not reel.plan(*args,'film-picture-review')[0]['can_render']
   assert reel.plan(*args)[0]['can_render']
   a['history'].pop(0)
   with patch.object(film,'metadata',return_value={'sha256':'c'*64}):
    assert not reel.plan(*args,'film-picture-review')[0]['can_render']

 def test_still_and_one_point_cannot_approve(self):
  a=dict(category='shot',purpose='production',mime='video/mp4',h3_provenance={'present':True},shots=[{'id':'S02-03','frames':96}])
  timing={'clip_frame':23,'clip_seconds':23/24}
  with patch.object(film,'reference',return_value=('e'*64,b'fixture')):
   with self.assertRaises(ValueError):film.stamp(None,None,a,'approve','S02-03',timing,'film-art','e'*64,False)
   with self.assertRaises(ValueError):film.stamp(None,None,a,'approve','S02-03',timing,'film-art','f'*64,True)
   with self.assertRaises(ValueError):film.stamp(None,None,dict(a,mime='image/png'),'approve','S02-03',timing,'film-art','e'*64,True)
   verdict=film.stamp(None,None,a,'approve','S02-03',dict(timing),'film-art','e'*64,True)
   assert verdict['clip_frame']==23 and verdict['reviewed_frames']==[0,96]
