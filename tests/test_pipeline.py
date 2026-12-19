import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hashlib
import json
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mcp'))
with tempfile.TemporaryDirectory() as td:
    cfg = Path(td)/'config.json'
    cfg.write_text(json.dumps({'roots':[{'prefix':'','path':td,'default':'metahuman'}]}))
    with patch.dict(os.environ,STUDIO_CONFIG=str(cfg)):
        from core import pipeline as p
        from core import project



class PipelineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        roots = {'': (self.base, 'metahuman'), 'alt/': (self.base.parent/(self.base.name+'-alt'), 'nano')}
        patcher = patch.dict(project.ROOTS, roots, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        reviewer=patch.object(p,'review_policy',return_value='auto')
        reviewer.start()
        self.addCleanup(reviewer.stop)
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

    def test_production_review_gate_rejects_api(self):
        i,d=self.candidate()
        p.change('甲',1,'submit',task_id=i)
        with patch.object(p,'review_policy',return_value='local_operator'):
            old=(d/'task.json').read_bytes()
            with self.assertRaisesRegex(ValueError,'MCP/API'):
                p.change('甲',1,'approve',task_id=i)
            with self.assertRaisesRegex(ValueError,'MCP/API'):
                p.change('甲',1,'reject',task_id=i)
            self.assertEqual((d/'task.json').read_bytes(),old)
            with self.assertRaisesRegex(ValueError,'说明'):
                p.change('甲',1,'approve',task_id=i,local_review_note='')
            approved=p.change('甲',1,'approve',task_id=i,local_review_note='检查证据')
            self.assertEqual(approved['reviews'][-1]['mode'],'local_operator')
            with self.assertRaisesRegex(ValueError,'MCP/API'):
                p.change('甲',1,'publish',task_id=i)
            published=p.change('甲',1,'publish',task_id=i,local_review_note='确认为可用版本')
            self.assertEqual(published['state'],'已发布')
            self.assertFalse((p.root('甲')/'.studio-task-write.lock').exists())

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

    def test_cannot_submit_without_intact_extracted_inputs(self):
        upstream,_=self.candidate()
        for action in ('submit','approve','publish'):
            p.change('甲',1,action,task_id=upstream)
        child,folder=self.candidate(2)
        with self.assertRaisesRegex(ValueError,'实际提取'):
            p.change('甲',2,'submit',task_id=child)
        p.change('甲',2,'prepare',task_id=child)
        f=folder/'Inputs'/upstream/'Mesh'/'a.obj'
        f.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'副本已修改'):
            p.change('甲',2,'submit',task_id=child)
        f.unlink()
        with self.assertRaisesRegex(ValueError,'缺少已提取'):
            p.change('甲',2,'submit',task_id=child)
        p.change('甲',2,'prepare',task_id=child)
        self.assertEqual(p.change('甲',2,'submit',task_id=child)['state'],'待验收')

    def test_shot_identity_and_ordered_assembly(self):
        p.create('film','nano')
        scope=dict(act='act01',scene='scene01',shot_table='script',shot_table_version='v001')
        s030,s040=(dict(scope,shot=x) for x in ('030','040'))

        def draft(step,**kw):
            t=p.change('film',step,'create',' fixture ',**kw)
            d=p.root('film')/'Pipeline'/t['id']
            (d/'Output'/'Fixture').mkdir()
            (d/'Output'/'Fixture'/'deliverable.txt').write_text(t['id'])
            (d/'Evidence'/'e.txt').write_text('fixture-evidence')
            return t

        def action(t,name,**kw):
            return p.change('film',t['step'],name,task_id=t['id'],**kw)

        def release(step,**kw):
            t=draft(step,**kw)
            if t['inputs']: action(t,'prepare')
            for a in ('submit','approve','publish'):
                t=action(t,a)
            return t

        release(1)
        release(2,scope=scope)
        with self.assertRaisesRegex(ValueError,'明确提供范围'):
            draft(7)
        board030=release(7,scope=s030)
        board040=release(7,scope=s040)
        self.assertEqual(draft(8,scope=s030)['inputs']['7'],board030['id'])
        self.assertEqual(draft(8,scope=s040)['inputs']['7'],board040['id'])
        self.assertIsNone(draft(8,scope=dict(s030,shot_table_version='v002'))['inputs']['7'])
        release(8,scope=s030)
        with self.assertRaisesRegex(ValueError,'对应范围'):
            action(draft(10,scope=s040),'prepare')
        release(8,scope=s040)
        k030=release(9,scope=s030)
        k040=release(9,scope=s040)
        self.assertNotEqual(k030['id'],k040['id'])
        missing=draft(10,scope=dict(s030,shot='060'))
        self.assertEqual(missing['inputs'],{'8':None,'9':None})
        shot030=release(10,scope=s030)
        draft040=draft(10,scope=s040)
        action(draft040,'prepare')
        action(draft040,'submit')
        release(9,scope=s040)
        with self.assertRaisesRegex(ValueError,'版本已更新'):
            action(draft040,'approve')
        shot040=release(10,scope=s040)
        with self.assertRaisesRegex(ValueError,'显式选择'):
            draft(14)
        edit=draft(14,shot_inputs=[shot040['id'],shot030['id']])
        self.assertEqual(list(edit['inputs'].values()),[shot040['id'],shot030['id']])
        action(edit,'prepare')
        action(edit,'submit')
        action(edit,'approve')
        release(10,scope=s030)
        with self.assertRaisesRegex(ValueError,'已过期'):
            action(edit,'publish')

    def test_legacy_adopted_text_is_read_only_and_not_guessed(self):
        p.create('starcraft','nano')
        root=p.root('starcraft')
        path=root/'assets/storyboards/act-01-storyboard-script.md'
        path.parent.mkdir(parents=True)
        path.write_text('未经核验的文字分镜',encoding='utf8')
        self.assertEqual(p.view('starcraft')['adoptedSources'],[])
        original='正式采用 v1\n镜号 030'
        path.write_bytes(original.encode('utf-8'))
        cfg=self.base/'studio.adopted.local.json'
        p.jwrite(cfg,{'projects':{'starcraft':{'marker_sources':[dict(
            path=path.relative_to(root).as_posix(),marker='正式采用 v1',id='fixture-text',
            title='fixture',version='v1',scope={},sha256=hashlib.sha256(path.read_bytes()).hexdigest())]}}})
        mount=patch('legacy_assets.mounts_path',return_value=cfg)
        mount.start()
        self.addCleanup(mount.stop)
        a,=p.view('starcraft')['adoptedSources']
        self.assertNotIn('text',a)
        self.assertEqual(p.preview('starcraft',a['id'],a['sha256'])['text'],original)
        self.assertFalse((root/'Pipeline').exists())
        path.write_text(original+' updated',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'已变更'):
            p.preview('starcraft',a['id'],a['sha256'])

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
