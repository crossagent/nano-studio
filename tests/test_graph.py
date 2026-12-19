"""Run with python tests/test_graph.py. Uses only disposable project directories."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


BASE = Path(__file__).resolve().parents[1]

EXPECTED_TOOLS = {
    'studio_workbench_open',
    'studio_project_list',
    'studio_project_get',
    'studio_project_init',
    'studio_task_create',
    'studio_task_pull_inputs',
    'studio_task_submit',
    'studio_task_review',
    'studio_task_publish',
    'studio_task_register_source',
    'studio_task_stage_output',
    'studio_task_attach_evidence',
    'studio_artifact_export',
    'studio_artifact_preview',
    'studio_service_list',
    'studio_service_manage',
    'studio_service_bind',
    'studio_service_dispatch',
}


class GraphTest(unittest.IsolatedAsyncioTestCase):
    async def call(self, tool, **args):
        result = await self.session.call_tool(tool, args)
        self.assertFalse(result.isError, result.content)
        return json.loads(result.content[0].text)

    async def exercise(self, directory, scratch, name, prefix, template, enabled, size):
        key = prefix + name
        created = await self.call(
            'studio_project_init',
            name=name,
            prefix=prefix,
            template=template,
            enabled=enabled,
            description=key,
        )
        self.assertEqual(created['project'], key)
        folder = directory / name
        self.assertEqual([p.name for p in folder.iterdir()], ['project.json'])
        manifest = json.loads((folder / 'project.json').read_text(encoding='utf8'))
        self.assertEqual(manifest['pipeline'], template)
        self.assertEqual(manifest['enabled'], enabled)
        view = await self.call('studio_workbench_open', project=key)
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
            task = await self.call(
                'studio_task_create',
                project=key,
                step=step,
                issue=node['title'], **extra,
            )
            self.assertEqual(task['checkpoint'], node['id'])
            required = {published[ref] for ref in node['requires']}
            self.assertEqual(set(task['inputs'].values()), required)
            work = folder / 'Pipeline' / task['id']
            if required:
                await self.call(
                    'studio_task_pull_inputs',
                    project=key,
                    step=step,
                    task_id=task['id'],
                )
                copied = {f.read_text(encoding='utf8') for f in (work / 'Inputs').rglob('item.txt')}
                self.assertEqual(copied, required)

            src_file = scratch / f'{task["id"]}-src.txt'
            out_file = scratch / f'{task["id"]}-out.txt'
            ev_file = scratch / f'{task["id"]}-ev.txt'
            src_file.write_text('editable-' + task['id'], encoding='utf8')
            out_file.write_text(task['id'], encoding='utf8')
            ev_file.write_text(key, encoding='utf8')

            await self.call(
                'studio_task_register_source',
                project=key,
                task_id=task['id'],
                source_path=str(src_file),
                target_name='work.txt',
            )
            await self.call(
                'studio_task_stage_output',
                project=key,
                task_id=task['id'],
                asset_kind='text',
                source_path=str(out_file),
                target_name='item.txt',
            )
            await self.call(
                'studio_task_attach_evidence',
                project=key,
                task_id=task['id'],
                source_path=str(ev_file),
                target_name='review.txt',
            )

            submitted = await self.call('studio_task_submit', project=key, step=step, task_id=task['id'])
            self.assertEqual(submitted['state'], '待验收')
            approved = await self.call(
                'studio_task_review',
                project=key,
                step=step,
                task_id=task['id'],
                decision='approve',
                note='ok',
            )
            self.assertEqual(approved['state'], '已通过')
            self.assertEqual(approved['review_note'], 'ok')
            result = await self.call('studio_task_publish', project=key, step=step, task_id=task['id'])
            self.assertEqual(result['state'], '已发布')
            self.assertEqual(result['version'], 1)
            published[node['id']] = task['id']

        final = await self.call('studio_project_get', project=key)
        self.assertEqual({t['id'] for t in final['tasks']}, set(published.values()))
        return final['tasks']

    async def test_all_32_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            first, second, scratch, exported = base / 'a', base / 'b', base / 'scratch', base / 'export'
            scratch.mkdir()
            config = base / 'roots.json'
            config.write_text(
                json.dumps(
                    {
                        'review_policy': {'default': 'auto'}, 'roots': [
                            dict(prefix='', path=str(first), default='metahuman'),
                            dict(prefix='alt/', path=str(second), default='nano'),
                        ]
                    }
                ),
                encoding='utf8',
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=['-B', str(BASE / 'mcp' / 'server.py')],
                env={'STUDIO_CONFIG': str(config)},
            )
            async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as session:
                self.session = session
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual({t.name for t in tools.tools}, EXPECTED_TOOLS)
                resources = await session.list_resources()
                self.assertEqual([str(r.uri) for r in resources.resources], ['ui://studio/workbench.html'])

                film = await self.exercise(first, scratch, 'demo', '', 'nano', [], 15)
                await self.exercise(second, scratch, 'demo', 'alt/', 'metahuman', ['packaging'], 9)
                await self.exercise(first, scratch, 'normal', '', 'metahuman', [], 8)

                export_res = await self.call('studio_artifact_export', project='demo', target_dir=str(exported), step=1)
                self.assertEqual(export_res['count'], 1)
                self.assertTrue((exported / 'export-manifest.json').is_file())

                foreign = next(t for t in film if t['step'] == 1)
                wrong = await session.call_tool(
                    'studio_artifact_preview',
                    {'project': 'alt/demo', 'task_id': foreign['id'], 'key': foreign['files'][0]['key']},
                )
                self.assertTrue(wrong.isError)
                self.assertIn('文件不属于此任务', wrong.content[0].text)

                (first / 'broken').mkdir()
                (first / 'broken' / 'project.json').write_text('{', encoding='utf8')
                home = await self.call('studio_project_list')
                self.assertEqual(set(home['projects']), {'normal', 'demo', 'alt/demo'})
                self.assertIn('broken', home['errors'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
