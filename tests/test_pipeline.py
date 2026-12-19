import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import json
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mcp'))
with tempfile.TemporaryDirectory() as td:
    cfg = Path(td)/'config.json'
    cfg.write_text(json.dumps({'roots':[{'prefix':'','path':td,'default':'metahuman'}]}))
    with patch.dict(os.environ,STUDIO_CONFIG=str(cfg)):
        import pipeline as p
        import project



class PipelineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        roots = {'': (self.base, 'metahuman'), 'alt/': (self.base.parent/(self.base.name+'-alt'), 'nano')}
        patcher = patch.dict(project.ROOTS, roots, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        p.create('甲', 'metahuman')
        p.create('乙', 'metahuman', enabled=['packaging'])

    def candidate(self, step=1):
        task = p.change('甲', step, 'create', '核对轮廓')
        d = p.root('甲') / 'Pipeline' / task['id']
        (d/'Output'/'Mesh').mkdir()
        (d/'Output'/'Mesh'/'a.obj').write_bytes(b'mesh')
        (d/'Evidence'/'proof.png').write_bytes(b'\x89PNG\r\n\x1a\n')
        return task['id'], d

    def test_folder_discovery(self):
        folder = self.base / '直接创建'
        folder.mkdir()
        (folder / '子目录').mkdir()
        (self.base / '说明.txt').touch()
        self.assertIn(folder.name,p.catalog()['errors'])
        p.jwrite(folder/'project.json',dict(name='直接创建',pipeline='metahuman'))
        self.assertEqual(len(p.view(folder.name)['checkpoints']),8)
        folder.rename(self.base / '改名')
        self.assertIn('改名', p.catalog()['projects'])
        self.assertRaises(ValueError, p.view, folder.name)

    def test_scope(self):
        self.assertEqual(len(p.view('甲')['checkpoints']), 8)
        self.assertEqual(len(p.view('乙')['checkpoints']), 9)
        for name in ('../x', '', 'a/b', 'x:y'):
            self.assertRaises(ValueError, p.create, name, 'nano')
        i, d = self.candidate(2)
        self.assertRaises(ValueError, p.change, '乙', 2, 'submit', task_id=i)
        self.assertRaises(ValueError, p.change, '甲', 2, 'submit', task_id=i)
        self.assertEqual(p.view('乙')['tasks'], [])

    def test_release(self):
        i, d = self.candidate()
        def act(action):
            return p.change('甲', 1, action, task_id=i)
        self.assertRaises(ValueError, act, 'publish')
        act('submit')
        act('reject')
        t = act('submit')
        key = next(a['key'] for a in t['files'] if a['path'].startswith('Evidence/'))
        self.assertIn('image/png', p.preview('甲', i, key)['image'])
        self.assertRaises(ValueError, p.preview, '乙', i, key)
        act('approve')
        self.assertIsNone(p.view('甲')['inputs'][1]['1'])
        (d/'Output'/'Mesh'/'a.obj').write_bytes(b'new')
        old = act('publish')
        obj = next(a['key'] for a in old['files'] if a['kind']=='Mesh')
        self.assertEqual((p.root('甲')/'Objects'/obj).read_bytes(), b'mesh')
        child, folder = self.candidate(2)
        p.change('甲',2,'prepare',task_id=child)
        self.assertEqual((folder/'Inputs'/i/'Mesh'/'a.obj').read_bytes(), b'mesh')
        self.assertEqual(p.change('甲',2,'submit',task_id=child)['inputs']['1'], i)
        p.change('甲',2,'approve',task_id=child)
        i, _ = self.candidate()
        act('submit')
        act('approve')
        self.assertEqual(act('publish')['version'], 2)
        self.assertEqual(p.view('甲')['inputs'][1]['1'], i)
        self.assertRaises(ValueError, p.change, '甲',2,'publish',task_id=child)
        self.assertEqual(len(list((p.root('甲')/'Objects').iterdir())), 2)

    def test_independent_template_and_root(self):
        p.create('视频','nano')
        self.assertEqual(len(p.view('视频')['checkpoints']),15)
        self.assertEqual(p.catalog()['projects']['视频']['pipeline'],'nano')
        self.assertRaises(ValueError,p.create,'错误','nano',enabled=['packaging'])
        self.assertRaises(ValueError,p.root,'alt/../甲')
        self.assertRaises(ValueError,p.create,'错误','nano','bad/')

    def test_tampering(self):
        i,d = self.candidate()
        t = p.change('甲',1,'submit',task_id=i)
        key = t['files'][0]['key']
        (p.root('甲')/'Objects'/key).write_bytes(b'corrupt')
        self.assertRaises(ValueError,p.change,'甲',1,'approve',task_id=i)
        self.assertRaises(ValueError,p.preview,'甲',i,key)
        t['id'] = '../fake'
        p.jwrite(d/'task.json',t)
        self.assertRaises(ValueError,p.view,'甲')

    def test_new_pipeline(self):
        spec = p.specification('nano')
        spec.update(id='third',checkpoints=spec['checkpoints'][:1])
        directory = self.base/'specs'
        directory.mkdir()
        with patch.object(p,'DEFINITIONS',directory):
            p.jwrite(directory/'third.json',spec)
            p.create('demo','third')
            self.assertEqual(p.view('demo')['pipeline'],'third')
            spec['checkpoints'][0]['requires']=['unknown']
            p.jwrite(directory/'third.json',spec)
            self.assertRaises(ValueError,p.view,'demo')
