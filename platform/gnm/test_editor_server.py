"""Synthetic MCP editor tests, no media, no original task data."""
import json
from pathlib import Path
import tempfile,unittest
from editor_server import Editor,make_server

def fixture():
    points=[{"id":i,"vertex":1000+i,"region":"test-region","state":"candidate","xy":[10.0,20.0],"display":[10.0,20.0],"reprojected":[10.0,20.0],"weight":1} for i in range(729)]
    return {"schema":"GNM-GLR-click-review-v1","model":"test","source":"synthetic","point_count":729,"model_fingerprint":{"glr_metadata_sha256":"x","gnm_head_sha256":"y"},"tiers":{"compact":[0,1],"professional":[0,1,2],"full":list(range(729))},"images":[{"id":"a","kind":"photo","sha256":"a","original_wh":[100,100],"points":points},{"id":"b","kind":"photo","sha256":"b","original_wh":[100,100],"points":points}]}
class TestEditor(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.ed=Editor(self.root)
        (self.root/'doc.json').write_text(json.dumps(fixture()));self.ed.open('doc.json')
    def tearDown(self):self.tmp.cleanup()
    def test_mapping_and_provenance(self):
        self.assertEqual(len(self.ed.point(1)),2)
        self.ed.decision('a',1,'corrected',[22.,23.])
        self.assertEqual(self.ed.point(1)[0]['original_xy'],[22,23])
        self.assertFalse(self.ed.payload()['observations'][0]['points'][1]['reviewed'])
        self.assertEqual(self.ed.open('doc.json')['decisions'],1)
        self.ed.write_new('review.json',json.dumps(self.ed.payload()))
        self.ed.import_review('review.json')
        self.assertEqual(self.ed.payload()['changes'][0]['provenance'],'agent_proposal')
    def test_paths_and_fresh_output(self):
        with self.assertRaises(ValueError):self.ed.path('../outside.json')
        with self.assertRaises(ValueError):self.ed.write_new('doc.json','no')
        with self.assertRaises(ValueError):self.ed.decision('a',1,'corrected',[101,0])
    def test_reject_mismatch_preserve(self):
        self.ed.decision('a',1,'corrected',[22,23])
        j=self.ed.payload();j['changes'][0]['vertex']=999
        with self.assertRaises(ValueError):self.ed.import_payload(j)
        self.assertEqual(self.ed.point(1)[0]['original_xy'],[22,23])
    def test_server_constructs(self):
        self.assertIsNotNone(make_server(self.root))
if __name__=='__main__':unittest.main()
