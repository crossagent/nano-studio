import json,tempfile,types,unittest,uuid
from pathlib import Path
from unittest.mock import patch
import reel_audition as audition

class AuditionIntent(unittest.TestCase):
 def test_current_film_picture_reel_reuses_same_strict_gate(self):
  with tempfile.TemporaryDirectory() as tmp:
   src=Path(tmp); marker='a'*64
   asset_id=uuid.uuid5(uuid.NAMESPACE_URL,'nano-reel:'+marker).hex
   shots=[dict(id='example',candidate_id='a',sha256='b'*64,clip_in_frame=0,clip_out_frame_exclusive=528,
               motion_review_id='m',film_art_review_id='f',film_reference_sha256='c'*64)]
   a=dict(id=asset_id,category='edit',purpose='production',dialogue_status='dialogue-unverified-cut',
          dimensions=[608,256],duration=22,fps={'numerator':24,'denominator':1},scene='act01/reel01',frame_count=528,sha256='f'*64,relative_path='preview.mp4',delivery_intent='film-picture-review',
          reel_recipe_sha256=marker,shots=shots)
   (src/'manifest.json').write_text(json.dumps(a),encoding='utf8')
   (src/'preview.mp4').touch()
   story=types.SimpleNamespace(lookup=lambda *x:{'output':src},get=lambda *x:a)
   def check(*args,**kw):
    self.assertEqual(kw,dict(project_root=src,delivery_intent='film-picture-review'))
    return dict(can_render=True,shots=[{**shots[0],'film_art_review_id':'latest'}]),None,None
   with patch.object(audition.reel,'plan',side_effect=check):
    with self.assertRaisesRegex(ValueError,'approvals have changed'):
     audition.details(None,story,[],{},Path,lambda p,*_:p,None,'fixture',src,asset_id,a['sha256'],{})
   a['dimensions']=[1024,576]
   with self.assertRaisesRegex(ValueError,'608x256'):
    audition.details(None,story,[],{},Path,lambda p,*_:p,None,'fixture',src,asset_id,a['sha256'],{})
   a['dimensions']=[608,256]
   a['reel_recipe_sha256']='0'*64
   with patch.object(audition.reel,'plan') as check:
    with self.assertRaisesRegex(ValueError,'immutable'):
     audition.details(None,story,[],{},Path,lambda p,*_:p,None,'fixture',src,asset_id,a['sha256'],{})
    check.assert_not_called()

 def test_each_actual_frame_has_formal_dimensions_and_sar(self):
  track='  Stream #0:0: Video: h264\nStream mapping:\n'
  log=track+''.join(f'[Parsed_showinfo] n:{i} pts:{i} pts_time:{i/24:.6f} sar:1/1 s:608x256\n' for i in range(528))
  audition.verify_video_clock(log)
  for defective in (log.replace('s:608x256','s:1024x576',1), log.replace('sar:1/1','sar:2/1',1),
                    log.replace('pts_time:0.041667','pts_time:0.111111',1),
                    log.replace(track,track.replace('Stream mapping:', '  Stream #0:1: Video: h264\nStream mapping:'))):
   with self.assertRaises(ValueError):audition.verify_video_clock(defective)
