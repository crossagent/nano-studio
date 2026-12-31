import base64,json,tempfile,unittest
from pathlib import Path
from editor_server import Editor
from test_editor_server import fixture
class TestFinalEditor(unittest.TestCase):
    def test_projection_binding_and_template(self):
        d=fixture()
        d['projection_stage']='blender_final';d['projection_fingerprint']={'blender_sha256':'a'*64,'projection_npz_sha256':'b'*64,'fixed_material_source':'gray'}
        v=base64.b64encode(bytes(17821*12)).decode()
        d['mesh_viewer']={'vertex_count':17821,'triangle_count':35324,'triangles':base64.b64encode(bytes(35324*6)).decode(),'frames':{k:{'vertices':v,'normals':v} for k in ('neutral','a','b')}}
        for i in d['images']:
            for p in i['points']:p['reprojection_display']=p['display']
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);(root/'d.json').write_text(json.dumps(d),'utf8');e=Editor(root);e.open('d.json')
            self.assertIn('meshCanvas',e.html())
            e.decision('a',1,'corrected',[12,13]);r=e.payload()
            self.assertEqual(r['changes'][0]['model_projection_xy'],[10,20])
            self.assertEqual(r['changes'][0]['provenance'],'agent_proposal')
            e.import_payload(r)
            r['changes'][0]['model_projection_xy']=[2,3]
            with self.assertRaises(ValueError):e.import_payload(r)
            r=e.payload();r['projection_fingerprint']=dict(r['projection_fingerprint']);r['projection_fingerprint']['blender_sha256']='c'*64
            with self.assertRaises(ValueError):e.import_payload(r)
if __name__=='__main__':unittest.main()
