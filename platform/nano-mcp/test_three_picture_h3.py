import json,unittest
from pathlib import Path
import three_picture_h3 as three

class ThreePictureTest(unittest.TestCase):
 def test_pinned_full_graph(self):
  f=Path(__file__).parents[1]/'comfyui'/'workflows'/'minimax-h3-previs-firstframe.api.json'
  orig=json.loads(f.read_text(encoding='utf8'))
  names=dict(f0='f0.png',identity_a='a.png',identity_b='b.png',guide='guide.mp4')
  g=three.graph_for(orig,names,'Synthetic marker',42,'pilot-unittest')
  self.assertEqual(set(g)-set(orig),{'26','27'})
  self.assertEqual([g['5']['inputs'][f'ref_images.ref_image_{i}'] for i in range(3)],[['19',0],['26',0],['27',0]])
  self.assertEqual(g['25']['inputs']['image'],['19',0])
  self.assertEqual(g['25']['inputs']['frame_idx'],0)
  self.assertEqual(g['23']['inputs']['length'],73)
  self.assertEqual(g['5']['inputs']['length'],73)
  self.assertEqual(g['22']['inputs']['file'],'guide.mp4')
  self.assertNotIn('26',orig)
  self.assertEqual(g['6'],orig['6'])
 def test_real_dynamic_shape(self):
  def opt(prefix,field,n):
   return ['COMFY_AUTOGROW_V3',dict(prefix=prefix,max=n,template={'input':{'required':{field:['IMAGE',{}]}}})]
  fixture={'MiniMaxH3ReferenceToVideo':{'input':{'optional':{
   'ref_images':opt('ref_image_','ref_image',9),
   'ref_videos':opt('ref_video_','ref_video',3)}}},
   'LoadImage':{'input':{'required':{'image':[[],{}]}}},
   'LoadVideo':{'input':{'required':{'file':['COMBO',{'options':[]}]}}}}
  class Adapter:
   COMFY='loopback'
   def call(s,base,path):return fixture
  three.ensure_schema(Adapter())
  options=fixture['MiniMaxH3ReferenceToVideo']['input']['optional']
  im=options['ref_images'][1]; vd=options['ref_videos'][1]
  im['max']=2
  with self.assertRaises(ValueError):three.ensure_schema(Adapter())
  im['max']=9
  for v in (im,vd):
   v['template'].update(prefix=v.pop('prefix'),max=v.pop('max'),min=0)
  three.ensure_schema(Adapter())
  im['template']['prefix']='wrong_'
  with self.assertRaises(ValueError):three.ensure_schema(Adapter())
  im['template']['prefix']='ref_image_'
  im['template']['max']=2
  with self.assertRaises(ValueError):three.ensure_schema(Adapter())
  im['template']['max']=9
  vd['template']['max']=0
  with self.assertRaises(ValueError):three.ensure_schema(Adapter())
  vd['template']['max']=3
  im['max']=10
  with self.assertRaises(ValueError):three.ensure_schema(Adapter())
 def test_cabin_is_only_short_pilot(self):
  with self.assertRaises(ValueError):three.official({'shots':[]},'S02-03')
  self.assertEqual(three.official({'shots':[],'cockpit_dialogue':'fixture'},'S02-03')['frames'],72)

class ThreePicturePublicRouting(unittest.IsolatedAsyncioTestCase):
 async def test_mcp_registered_tool_calls_pilot_routes(self):
  from contextlib import nullcontext
  from unittest.mock import patch
  import nano_v2 as server
  calls=[]
  def device_mock(*args):
   operation=args[-3];calls.append((args[-1],operation))
   return {'state':operation,'preview_only':True}
  def register_mock(*args):
   if args[-1] not in three.PROFILES:raise AssertionError('lost pilot profile')
   calls.append((args[-1],'register_h3'));return {'id':'synthetic-test-id','preview_only':True}
  common=dict(category='shot',source_key=three.PROFILE,shot_id='S02-03',confirmed=True)
  with patch.multiple(server,connect=lambda:nullcontext(None),
       get_settings=lambda _:{'output':'mock','comfy':'mock'},approved_output=lambda *_a,**_kw:None,
       formal_written=lambda :{'sha256':'b'*64}),patch.object(server.h3,'adapter',return_value=None),patch.object(server.h3,'register',side_effect=register_mock),patch.object(three,'state',side_effect=device_mock):
   for profile in three.PROFILES:
    for op in ('h3_status','h3_prepare','h3_collect','register_h3'):
     await server.mcp.call_tool('nano_artifact_edit',{**common,'source_key':profile,'operation':op})
   with self.assertRaises(Exception):
    await server.mcp.call_tool('nano_artifact_edit',{**common,'operation':'register_h3','confirmed':False})
   with self.assertRaises(Exception):
    await server.mcp.call_tool('nano_artifact_edit',{**common,'operation':'register_h3','category':'edit'})
  self.assertEqual(calls,[(profile,op) for profile in three.PROFILES for op in ('h3_status','h3_prepare','h3_collect','register_h3')])

class ThreePictureHistory(unittest.TestCase):
 def test_exact_preview_is_ignored_and_only_generated_output_selected(self):
  graph={'22':{'inputs':{'file':'sealed-guide.mp4'}},'14':{'inputs':{'filename_prefix':'studio/pilot-proof'}}}
  guide={'filename':'sealed-guide.mp4','subfolder':'','type':'input','metadata':{}}
  video={'filename':'pilot-proof_00001_.mp4','subfolder':'studio','type':'output','metadata':{}}
  ui=lambda a:{'images':[a],'animated':[True]}
  self.assertIs(three.output_receipt({'22':ui(guide),'14':ui(video)},graph),video)
  self.assertIs(three.output_receipt({'14':ui(video)},graph),video)
  for invalid in ({'22':ui(guide)},
      {'22':ui(dict(guide,type='output')),'14':ui(video)},
      {'22':ui(dict(guide,filename='wrong.mp4')),'14':ui(video)},
      {'22':ui(dict(guide,subfolder='other')),'14':ui(video)},
      {'14':ui(guide)}, {'14':ui(dict(video,subfolder='studio/other'))},
      {'14':ui(dict(video,filename='other_00001_.mp4'))},
      {'14':{'images':[video,video]}}, {'14':ui(video),'27':ui(guide)}):
   with self.assertRaises(ValueError):three.output_receipt(invalid,graph)

class FourSecondPilot(unittest.TestCase):
 def test_configuration_and_carrier_are_distinct(self):
  self.assertEqual(three.spec(three.CAB4)[2:],(96,107,'film_cab4'))
  self.assertEqual(three.spec(three.PROFILE)[2:],(72,73,'film_pilot'))
  f=Path(__file__).parents[1]/'comfyui'/'workflows'/'minimax-h3-previs-firstframe.api.json'
  canonical=json.loads(f.read_text(encoding='utf8'))
  names=dict(f0='zero.png',identity_a='first.png',identity_b='second.png',guide='guide.mp4')
  for profile,frames in ((three.CAB4,107),(three.PROFILE,73)):
   x=three.graph_for(canonical,names,'fixture',1703,'isolated-task',three.spec(profile)[3])
   self.assertEqual((x['5']['inputs']['length'],x['23']['inputs']['length']),(frames,frames))
   self.assertEqual((x['5']['inputs']['width'],x['5']['inputs']['height']),(608,256))
  with self.assertRaises(ValueError):three.graph_for(canonical,names,'fixture',1703,'isolated-task',96)
  with self.assertRaises(ValueError):three.official({'cockpit_dialogue':'ready','shots':[{'id':'S01-030','frames':96}]},'S01-030',three.CAB4)
  self.assertEqual(three.official({'cockpit_dialogue':'fixture'},'S02-03',three.CAB4)['out_frame_exclusive'],96)
