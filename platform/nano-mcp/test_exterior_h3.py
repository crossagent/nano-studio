import json,unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import patch
import exterior_h3 as exterior

class ExteriorGuards(unittest.IsolatedAsyncioTestCase):
 def test_each_actual_scope_uses_single_image_and_exact_model_grid(self):
  f=Path(__file__).parents[1]/'comfyui'/'workflows'/'minimax-h3-previs-firstframe.api.json'
  canonical=json.loads(f.read_text(encoding='utf8'))
  self.assertEqual(list(exterior.SLOTS.values()),[(0,144,158),(144,228,90),(228,300,73),(300,432,141)])
  for _,_,frames in exterior.SLOTS.values():
   tiny=exterior.compile_graph(canonical,{'f0':'locked.png','guide':'locked.mp4'},'fixture',103,'qa-no-job',frames)
   self.assertEqual((tiny['5']['inputs']['length'],tiny['23']['inputs']['length']),(frames,frames))
   self.assertEqual(tiny['25']['inputs']['image'],['19',0])
   self.assertNotIn('ref_images.ref_image_1',tiny['5']['inputs'])
   self.assertEqual(set(canonical),set(tiny))
   self.assertEqual((frames-5)%17,0)
  with self.assertRaises(ValueError):exterior.compile_graph(canonical,{},'fixture',0,'invalid',107)
  with self.assertRaises(ValueError):exterior.task_for('S02-03')

 async def test_Public_mcp_scope_registration_requires_confirm(self):
  import nano_v2 as n
  seen=[]
  def test_register(*a):
   seen.append(a[-1])
   return {'valid_mock':True}
  with patch.multiple(n,connect=lambda:nullcontext(None),get_settings=lambda x:{'output':'mock','comfy':'mock'},
                       approved_output=lambda *a,**k:None,formal_written=lambda:{'sha256':'b'*64}),patch.object(n.h3,'register',side_effect=test_register):
   args=dict(category='shot',source_key=exterior.PROFILE,shot_id='S01-040',operation='register_h3',confirmed=True)
   await n.mcp.call_tool('nano_artifact_edit',args)
   with self.assertRaises(Exception):await n.mcp.call_tool('nano_artifact_edit',{**args,'confirmed':False})
  self.assertEqual(seen,[exterior.PROFILE])
