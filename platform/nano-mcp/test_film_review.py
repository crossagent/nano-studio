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
class CabinFourPictureReview(unittest.TestCase):
 def test_full_cut_can_be_approved_but_preview_flag_is_not_rewritten(self):
  import uuid
  env=Fixture(); ref='b'*64; doc={'sha256':'a'*64,'cockpit_dialogue':'Fixture'}
  cabin=env.map['candidate-4']; shot=cabin['shots'][0];shot.update(clip_in_frame=0,clip_out_frame_exclusive=96)
  h=cabin['h3_provenance'];h.update(source_profile='film-three-picture-cockpit-4s',preview_only=True,
       tail_trim_frames=11,prompt_id=str(uuid.uuid4()),raw_decoded=dict(frames=107,width=608,height=256,fps=24,audio=True),
       ordered_picture_sha256=['1'*64,'2'*64,'3'*64],first_frame_sha256='1'*64,white_model_sha256='8'*64,
       executed_graph_sha256='9'*64,pilot_input_approval_sha256='f'*64,pilot_prompt_sha256='7'*64,workflow_sha256='6'*64,
       eligible_for_reel=False,raw_path='synthetic/file.mp4')
  lock={**h,'source_sha256':cabin['source_sha256'],'conformed_candidate_id':cabin['id'],'conformed_sha256':cabin['sha256']}
  self.assertTrue(film.exact_cockpit_four_second(cabin,lock))
  for field in ('pilot_prompt_sha256','workflow_sha256','executed_graph_sha256','raw_sha256','pilot_input_approval_sha256','eligible_for_reel','raw_path'):
   self.assertFalse(film.exact_cockpit_four_second({**cabin,'h3_provenance':{**h,field:'0'*64}},lock))
  self.assertFalse(film.exact_cockpit_four_second(cabin,None))
  self.assertFalse(film.exact_cockpit_four_second({**cabin,'sha256':'0'*64},lock))
  self.assertFalse(film.exact_cockpit_four_second({**cabin,'id':'0'*32},lock))
  self.assertFalse(film.exact_cockpit_four_second({**cabin,'duration':3}))
  self.assertFalse(film.exact_cockpit_four_second({**cabin,'h3_provenance':{**h,'source_profile':'film-three-picture-pilot'}}))
  with patch.object(reel,'FORMAL_SHA',doc['sha256']),patch.object(film,'metadata',return_value={'sha256':ref}),patch.object(film,'reference',return_value=(ref,b'fixture')),patch.object(film,'registered_cockpit_lock',return_value=lock):
   args=(None,env,env.refs(),doc,Path,lambda p,*_:p,'origin','dialogue-unverified-cut',None,'',Path('.'))
   self.assertFalse(reel.plan(*args,'film-picture-review')[0]['can_render'])
   with self.assertRaises(ValueError):reel.plan(*args) # no silent replacement in old draft scope
   pos=dict(clip_frame=23,clip_seconds=23/24)
   self.assertEqual(film.stamp(None,None,cabin,'approve','S02-03',pos,'film-art',ref,True,lock)['reviewed_frames'],[0,96])
   for item in env.map.values():
    slot=item['shots'][0]
    for dim in film.DIMENSIONS:
     item['history'].insert(0,dict(id=dim,shot=slot['id'],sha=item['sha256'],action='approve',review_dimension=dim,
          reviewed_frames=[0,slot['frames']],look_reference_sha256=ref if dim=='film-art' else None))
   p=reel.plan(*args,'film-picture-review')[0]; self.assertTrue(p['can_render'])
   self.assertFalse(p['can_adopt']);self.assertTrue(h['preview_only'])
   self.assertFalse(reel.plan(*args[:7],'approved-original-dialogue',*args[8:],'film-picture-review')[0]['can_render'])
   cabin['history'].insert(0,dict(cabin['history'][0],action='return'))
   self.assertFalse(reel.plan(*args,'film-picture-review')[0]['can_render'])
