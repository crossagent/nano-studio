"""Run with python tests/test_graph.py. Uses only disposable project directories."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


BASE = Path(__file__).resolve().parents[1]


class GraphTest(unittest.IsolatedAsyncioTestCase):
    async def call(self, tool, **args):
        result = await self.session.call_tool(tool, args)
        self.assertFalse(result.isError, result.content)
        return json.loads(result.content[0].text)

    async def exercise(self, directory, name, prefix, template, enabled, size):
        key = prefix + name
        created = await self.call('studio_project', name=name, prefix=prefix,
                                  template=template, enabled=enabled, description=key)
        self.assertEqual(created['project'], key)
        folder = directory / name
        self.assertEqual([p.name for p in folder.iterdir()], ['project.json'])
        manifest = json.loads((folder/'project.json').read_text(encoding='utf8'))
        self.assertEqual(manifest['pipeline'], template)
        self.assertEqual(manifest['enabled'], enabled)
        view = await self.call('studio_open', project=key)
        self.assertEqual(view['description'], key)
        self.assertEqual(Path(view['directory']), folder)
        self.assertNotIn('steps', view)
        self.assertEqual(len(view['checkpoints']), size)
        self.assertEqual(view['tasks'], [])
        published = {}
        for step, node in enumerate(view['checkpoints'], 1):
            scope = dict(act='act01', scene='scene01', shot_table='script', shot_table_version='v001')
            mode = node.get('scope')
            extra = {'scope':scope} if mode == 'table' else (
                {'scope':dict(scope,shot='010')} if mode == 'shot' else
                {'shot_inputs':[published['shot']]} if mode == 'assembly' else {})
            task = await self.call('studio_task', project=key, step=step,
                                   action='create', issue=node['title'], **extra)
            self.assertEqual(task['checkpoint'], node['id'])
            required = {published[ref] for ref in node['requires']}
            self.assertEqual(set(task['inputs'].values()), required)
            args = dict(project=key, step=step, task_id=task['id'])
            work = folder/'Pipeline'/task['id']
            if required:
                await self.call('studio_task', action='prepare', **args)
                copied = {f.read_text(encoding='utf8') for f in (work/'Inputs').rglob('item.txt')}
                self.assertEqual(copied, required)
            out = work/'Output'/'text'
            out.mkdir()
            (out/'item.txt').write_text(task['id'], encoding='utf8')
            (work/'Evidence'/'review.txt').write_text(key, encoding='utf8')
            for action, state in [('submit', '待验收'), ('approve', '已通过'), ('publish', '已发布')]:
                result = await self.call('studio_task', action=action, **args)
                self.assertEqual(result['state'], state)
            self.assertEqual(result['version'], 1)
            published[node['id']] = task['id']
        final = await self.call('studio_list', project=key)
        self.assertEqual({t['id'] for t in final['tasks']}, set(published.values()))
        return final['tasks']

    async def test_all_32_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            first, second = base/'a', base/'b'
            config = base/'roots.json'
            config.write_text(json.dumps({'roots': [
                dict(prefix='', path=str(first), default='metahuman'),
                dict(prefix='alt/', path=str(second), default='nano')
            ], 'review_policy':{'default':'auto'}}), encoding='utf8')
            params = StdioServerParameters(command=sys.executable,
                                           args=['-B', str(BASE/'mcp'/'server.py')],
                                           env={'STUDIO_CONFIG': str(config)})
            async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as session:
                self.session = session
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual({t.name for t in tools.tools},
                                 {'studio_open','studio_list','studio_project','studio_task','studio_preview','studio_services','studio_dispatch'})
                resources = await session.list_resources()
                self.assertEqual([str(r.uri) for r in resources.resources], ['ui://studio/workbench.html'])
                film = await self.exercise(first, 'demo', '', 'nano', [], 15)
                await self.exercise(second, 'demo', 'alt/', 'metahuman', ['packaging'], 9)
                await self.exercise(first, 'normal', '', 'metahuman', [], 8)
                foreign = next(t for t in film if t['step'] == 1)
                wrong = await session.call_tool('studio_preview', {
                    'project': 'alt/demo', 'task_id': foreign['id'], 'key': foreign['files'][0]['key']
                })
                self.assertTrue(wrong.isError)
                self.assertIn('文件不属于此任务', wrong.content[0].text)
                (first/'broken').mkdir()
                (first/'broken'/'project.json').write_text('{', encoding='utf8')
                home = await self.call('studio_list')
                self.assertEqual(set(home['projects']), {'normal', 'demo', 'alt/demo'})
                self.assertIn('broken', home['errors'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
