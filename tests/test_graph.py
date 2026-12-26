"""Run with python tests/test_graph.py. Uses only disposable project directories."""
import json
from pathlib import Path
import multiprocessing
import socket
import os
import subprocess
import sys
import asyncio
from test_ui import start_server
import tempfile
import unittest
import wave
import base64
import hashlib
import av
from PIL import Image
from jsonschema import Draft202012Validator

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


BASE = Path(__file__).resolve().parents[1]
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAECAIAAAA1REndAAAAFUlEQVR4nGP8//8/AyHARFAFVRUBALc9AwWd8diGAAAAAElFTkSuQmCC"
)

EXPECTED_TOOLS = {
    'studio_workbench_open',
    'studio_project_list',
    'studio_reference_preview', 'studio_reference_register',
    'studio_card_preview',
    'studio_task_link_native_source',
    'studio_project_get',
    'studio_review_list', 'studio_plan_get', 'studio_plan_revise', 'studio_plan_extract_pipeline',
    'studio_pipeline_get', 'studio_pipeline_update', 'studio_check_invalidate',
    'studio_project_init', 'studio_source_register',
    'studio_task_create',
    'studio_task_get',
    'studio_task_check_run',
    'studio_task_check_get',
    'studio_task_pull_inputs',
    'studio_task_review',
    'studio_task_validate',
    'studio_task_publish',
    'studio_task_register_source',
    'studio_task_read_source',
    'studio_task_update_source',
    'studio_task_stage_output',
    'studio_task_attach_evidence',
    'studio_artifact_export',
    'studio_artifact_read',
    'studio_artifact_preview',
    'studio_editable_preview',
    'studio_video_candidates',
    'studio_preview_media_read',
    'studio_service_list',
    'studio_credential_begin',
    'studio_credential_save',
    'studio_service_manage',
    'studio_service_worktree', 'studio_service_worktrees',
    'studio_service_bind',
    'studio_service_dispatch',
}


class GraphTest(unittest.IsolatedAsyncioTestCase):
    async def call(self, tool, **args):
        result = await self.session.call_tool(tool, args)
        self.assertFalse(result.isError, result.content)
        return json.loads(result.content[0].text)

    async def refused(self, tool, **args):
        response = await self.session.call_tool(tool, args)
        self.assertTrue(response.isError, response.content)

    def local_review(self, project, step, task_id, action):
        # Exercise the actual local authority in this disposable project without a TTY.
        subprocess.run([sys.executable, "-c",
                        "import sys; from application.tasks.lifecycle import change; "
                        "p,s,t,a=sys.argv[1:]; change(p,int(s),a,task_id=t,local_review_note='fixture local decision')",
                        project, str(step), task_id, action],
                       cwd=BASE / 'mcp', env={**os.environ, 'STUDIO_CONFIG': str(self.config)}, check=True)

    async def exercise(self, directory, scratch, name, template, enabled, size, *, agent_test=False):
        key = name
        created = await self.call(
            'studio_project_init',
            name=name,
            root=directory.as_posix(),
            template=template,
            enabled=enabled,
            description=key,
        )
        self.assertEqual(created['project'], key)
        folder = directory / name
        self.assertEqual({p.name for p in folder.iterdir()}, {".git", "project.json"})
        manifest = json.loads((folder / "project.json").read_text(encoding="utf8"))
        self.assertEqual(manifest["pipeline"], await self.call("studio_pipeline_get", pipeline=template, source=True))
        if agent_test:
            for a in manifest["pipeline"]["assetTypes"]:
                for cp in a["checkpoints"]:
                    for c in cp["validation"]["criteria"]:
                        if c.get("reviewer") == "human":
                            c["reviewer"] = "agent"
            for delivery in manifest["pipeline"]["deliverables"]:
                delivery["finalReviewer"] = "agent"
        self.assertEqual(manifest["tasks"], [])
        self.assertEqual(manifest["invalidations"], [])
        self.assertEqual(manifest["references"], [])
        self.assertEqual(manifest['enabled'], enabled)
        refdir=folder/'References'
        if template == "metahuman":
            manifest["services"]["preview_image_source"] = "local-image"
        manifest['sources']={'1':['Source/ghost.txt']}
        (folder/'project.json').write_text(json.dumps(manifest),encoding='utf8')
        registered = await self.call('studio_reference_register', project=key, reference_id='R-brief',
                                     title='Original brief', target_name='brief.txt', content='original')
        self.assertEqual(registered['path'], 'References/brief.txt')
        self.assertEqual(registered['sha256'], hashlib.sha256(b'original').hexdigest())
        await self.refused('studio_reference_register', project=key, reference_id='R-brief',
                           title='Original brief', target_name='brief.txt', content='changed')
        view = await self.call('studio_workbench_open', project=key)
        self.assertNotIn('sources',view)
        for field, value in (("scope", {}), ("shot_inputs", [])):
            await self.refused("studio_task_create", project=key, target_id=view["targets"][0]["id"],
                               issue="obsolete arguments", **{field: value})
        self.assertEqual(json.loads((folder / "project.json").read_text(encoding="utf8"))["tasks"], [])
        self.assertEqual([r['id'] for r in view['references']],['R-brief'])
        self.assertEqual((await self.call('studio_reference_preview',project=key,reference_id='R-brief'))['text'],'original')
        invalid=await self.session.call_tool('studio_task_create',{'project':key,'target_id':view['targets'][0]['id'],'issue':'invalid','reference_ids':['R-missing']})
        self.assertTrue(invalid.isError)
        self.assertEqual(view['description'], key)
        self.assertEqual(Path(view['directory']), folder)
        self.assertNotIn('steps', view)
        self.assertIn('types', view)
        self.assertEqual(len(view['deliverables']), size)
        self.assertEqual(view['tasks'], [])
        editable_types = view['types']['editableTypes']
        artifact_types = view['types']['artifactTypes']
        for item in editable_types.values():
            self.assertIn('editorView', item)
        for item in artifact_types.values():
            self.assertIn('artifactView', item)
        published = {}
        for step, node in enumerate((t for t in view['targets'] if t['deliverableId']), 1):
            if agent_test:
                self.assertEqual(node["finalReviewer"], "agent")
                self.assertFalse(any(c.get("reviewer") == "human" for c in node["checks"]))
            extra = {}
            if template == 'video':
                kind = node['assetTypeId']
                file_id = kind + '-demo'
                filename = 'Source/' + file_id + editable_types[node['editable'][0]]['extensions'][0]
                (folder / 'Source').mkdir(exist_ok=True)
                if not (folder / filename).exists():
                    (folder / filename).write_bytes(b'fixture')
                    await self.call('studio_source_register', project=key, asset_type_id=kind,
                                    file_id=file_id, path=filename)
                extra['file_id'] = file_id
                if node['id'] == 'shot':
                    extra['input_task_ids'] = [published['previs'], published['key']]
                if node['id'] == 'edit':
                    extra['input_task_ids'] = [published['shot'], published['sfx']]
            task = await self.call(
                'studio_task_create',
                project=key,
                target_id=node['id'],
                issue=node['title'], reference_ids=['R-brief'] if step==1 else [], **extra,
            )
            self.assertEqual(task['deliverableId'], node['id'])
            summary = await self.call('studio_task_get', project=key, task_id=task['id'])
            self.assertEqual(summary['inputs'], task['inputs'])
            self.assertIsNone(summary['validation'])
            self.assertNotIn('library', summary)
            required = {published[ref] for ref in node['requires']}
            if template == 'video':
                self.assertEqual(task['fileId'], file_id)
                self.assertNotIn('assetId', task)
                required = set(extra.get('input_task_ids', []))
            self.assertEqual(set(task['inputs'].values()), required)
            work = folder / 'Tasks' / task['id']
            if step == 1:
                pin,=task['reference_inputs']
                self.assertEqual((work/pin['input_path']).read_bytes(), b'original')
                (refdir/'brief.txt').write_bytes(b'new reference')
                self.assertEqual(subprocess.check_output(['git','show',pin['gitCommit']+':'+pin['path']],cwd=folder,env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}),b'original')
                (work/pin['input_path']).unlink()
                await self.call('studio_task_pull_inputs',project=key,task_id=task['id'])
                self.assertEqual((work/pin['input_path']).read_bytes(),b'original')
                await self.call('studio_task_pull_inputs',project=key,task_id=task['id'])
                (work/pin['input_path']).write_bytes(b'damaged')
                denied = await self.session.call_tool('studio_task_pull_inputs',{'project':key,'task_id':task['id']})
                self.assertTrue(denied.isError)
                bad=await self.session.call_tool('studio_task_validate',dict(project=key,task_id=task['id'],decision='pass',note='fixture',results={}))
                self.assertTrue(bad.isError)
                self.assertIn('输入副本',bad.content[0].text)
                (work/pin['input_path']).write_bytes(b'original')
            if required:
                await self.call(
                    'studio_task_pull_inputs',
                    project=key,
                    task_id=task['id'],
                )
                copied_dirs = {p.name for p in (work / 'Inputs').iterdir() if p.is_dir()}
                self.assertEqual(copied_dirs, required)

            src_ext = editable_types[node['editable'][0]]['extensions'][0]
            if node["id"] == "views":
                src_ext = ".png"
            src_file = scratch / f'{task["id"]}-src{src_ext}'
            src_file.write_bytes(PNG_BYTES if src_ext == '.png' else ('editable-' + task['id']).encode('utf8'))
            register = self.refused if template == 'video' else self.call
            await register(
                'studio_task_register_source',
                project=key,
                task_id=task['id'],
                source_path=str(src_file),
                target_name='Turnaround.png' if node['id']=='views' else 'work' + src_ext,
            )

            if node["id"] == "views":
                pair = dict(project=key, task_id=task["id"], source_path=str(src_file))
                await self.call("studio_task_attach_evidence", **pair, target_name="Turnaround.png")
                frame = await self.session.call_tool("studio_editable_preview",dict(
                    project=key,task_id=task["id"],checkpoint_id="likeness",view_id="turnaround_overlay"))
                self.assertFalse(frame.isError,frame.content)
            if node["id"] == "model":
                proof = scratch / "native-fixture.png"
                proof.write_bytes(PNG_BYTES)
                for cp in node["checkpoints"]:
                    for view in node["checkpointGuidance"][cp["checkpointId"]]["evidenceViews"]:
                        binding = view.get("artifactPreview") or {}
                        if binding.get("requiredOnPass") and binding["layout"] == "file":
                            for name in binding["params"].values():
                                await self.call("studio_task_attach_evidence", project=key, task_id=task["id"],
                                                source_path=str(proof), target_name=name)
            measurements = {}
            for art_id in node['exports']:
                art_cfg = artifact_types[art_id]
                art_ext = art_cfg['extensions'][0] if art_cfg.get('extensions') else '.bin'
                count = 2 if art_cfg['shape'] == 'pair' else 1
                for idx in range(count):
                    out_file = scratch / f'{task["id"]}-{art_id}-{idx + 1}{art_ext}'
                    out_file.write_bytes(PNG_BYTES if art_ext == '.png' else f'{task["id"]}-{idx + 1}'.encode('utf8'))
                    if art_id == 'audio_track':
                        with wave.open(str(out_file), 'wb') as audio:
                            audio.setparams((1, 2, 16000, 0, 'NONE', ''))
                            audio.writeframes(b'\x00\x01\x00\xff' * 8000)
                    if template == 'video' and art_id in ('image_single', 'video_clip'):
                        field = 'image' if art_id == 'image_single' else 'video'
                        measurements[field] = f'Output/{art_id}/item_{idx + 1}{art_ext}'
                        picture = Image.new('RGB', (160, 80))
                        picture.paste('white', (0, 0, 80, 80))
                        if field == 'image':
                            picture.save(out_file)
                        else:
                            with av.open(str(out_file), 'w') as movie:
                                stream = movie.add_stream('mpeg4', rate=24)
                                stream.width, stream.height = picture.size
                                for _ in range(3):
                                    movie.mux(stream.encode(av.VideoFrame.from_image(picture)))
                                movie.mux(stream.encode())
                    if (art_id == 'audio_track' and node['id'] != 'sfx') or (template == 'video' and art_id == 'video_clip'):
                        args = dict(project=key, task_id=task['id'], asset_kind=art_id, target_name="item_1" + art_ext)
                        await self.refused("studio_task_stage_output", **args, content_base64="ZmFrZQ==")
                        data = out_file.read_bytes()
                        digest = hashlib.sha256(data).hexdigest()
                        if node["id"] == "music" or art_id == "video_clip":
                            split = len(data) // 2
                            for start in (0, 0, split):
                                segment = data[:split] if not start else data[split:]
                                staged = await self.call("studio_task_stage_output", **args,
                                    content_base64=base64.b64encode(segment).decode(),
                                    upload_chunk=dict(offset=start, total=len(data), sha256=digest))
                                if not start:
                                    self.assertEqual(staged["next_offset"], split)
                                    self.assertNotIn("path", staged)
                        else:
                            staged = await self.call("studio_task_stage_output", **args,
                                content_base64=base64.b64encode(data).decode())
                        self.assertEqual(staged["sha256"], digest)
                        continue
                    await self.call(
                        'studio_task_stage_output',
                        project=key,
                        task_id=task['id'],
                        asset_kind=art_id,
                        source_path=str(out_file),
                        target_name=f'item_{idx + 1}{art_ext}',
                    )

            ev_file = scratch / f'{task["id"]}-ev.txt'
            ev_file.write_text(key, encoding='utf8')
            await self.call(
                'studio_task_attach_evidence',
                project=key,
                task_id=task['id'],
                source_path=str(ev_file),
                target_name='review.txt',
            )

            if template == 'video' or node['id'] == 'views':
                ident = dict(project=key, task_id=task['id'])
                if measurements:
                    await self.refused('studio_task_validate', decision='pass', note='fixture', results={}, **ident)
                    report = await self.call('studio_task_check_run', inputs=measurements, **ident)
                    self.assertIn('passed', [r['status'] for r in report['results'].values()])
                for check in node['checks']:
                    if check.get('reviewer') == 'human':
                        await self.refused('studio_task_validate', decision='pass', note='fixture', results={}, **ident)
                        handoff = (await self.call('studio_task_check_get', **ident))['humanHandoff']
                        self.assertIn(check['id'], handoff['checkIds'])
                        self.assertEqual(handoff['argv'][-3:], [key, task['id'], 'check'])
                        subprocess.run([sys.executable, '-c',
                            "import sys,json; from application.tasks.checks import record_human; "
                            "record_human(sys.argv[1],sys.argv[2],json.loads(sys.argv[3]),True,'fixture',['Evidence/review.txt'])",
                            key, task['id'], json.dumps(check)], cwd=BASE / 'mcp',
                            env={**os.environ, 'STUDIO_CONFIG': str(self.config)}, check=True)
            if template == 'video' and node['id'] == 'voice':
                audio_file, = (work/'Output/audio_track').glob('*.wav')
                real = audio_file.read_bytes()
                audio_file.write_bytes((folder/'Tasks'/published['shot']/'Output/video_clip/item_1.mp4').read_bytes())
                await self.refused('studio_task_validate', decision='pass', note='fixture', results={}, **ident)
                audio_file.write_bytes(real)
            ident = dict(project=key, task_id=task['id'])
            approve = dict(decision='approve', note='ok', **ident)
            await self.refused('studio_task_review', **approve)
            await self.refused('studio_task_publish', **ident)
            current = await self.call('studio_task_get', **ident)
            def validation(outcome='pass'):
                return dict(decision=outcome, note='fixture checks',
                            results={c['id']: dict(outcome=outcome, reason='fixture evidence examined '+c['text'],
                                                  evidence=['Evidence/review.txt']) for c in current['criteria']
                                     if c.get('mode') != 'automatic' and c.get('reviewer') != 'human'}, **ident)
            if step == 1:
                if template == 'video':
                    duplicate = validation()
                    for item in duplicate['results'].values():
                        item['reason'] = 'all pass'
                    await self.refused('studio_task_validate', **duplicate)
                wrong = validation()
                next(iter(wrong['results'].values()))['evidence'] = ['Output/fake.png']
                await self.refused('studio_task_validate', **wrong)
                wrong = validation(); wrong['results'].pop(next(iter(wrong['results'])))
                await self.refused('studio_task_validate', **wrong)
                returned = await self.call('studio_task_validate', **validation('fail'))
                self.assertEqual(returned['state'],'已退回')
                await self.refused('studio_task_review', **approve)
                await self.refused('studio_task_validate', submission_id='obsolete', **validation())
            validated = await self.call('studio_task_validate', **validation())
            self.assertEqual(validated['state'], '待终审')
            verdict = validated['validation']
            artifact = next((f for f in verdict['files'] if f['path'].startswith('Output/')), None)
            if artifact:
                block = await self.call('studio_artifact_read', validation_id=verdict['id'],
                                        path=artifact['path'], **ident)
                self.assertEqual(block['gitCommit'], artifact['gitCommit'])
                self.assertEqual(block['planCommit'], verdict['planCommit'])
                self.assertEqual(block['checkpointIds'], verdict['checkpointIds'])
                self.assertEqual(base64.b64decode(block['content_base64']),
                                 (work / artifact['path']).read_bytes()[:256 * 1024])
            resumed = await self.call('studio_task_get', **ident)
            self.assertEqual(resumed['validation']['id'], verdict['id'])
            self.assertEqual(resumed['validation']['criteria'], current['criteria'])
            self.assertNotIn('files', resumed['validation'])
            if step == 1:
                self.assertNotEqual(returned['validation']['id'], verdict['id'])
                await self.refused('studio_task_review', validation_id=returned['validation']['id'], **approve)
            approve['validation_id'] = verdict['id']
            ident['validation_id'] = verdict['id']
            await self.refused('studio_task_publish', **ident)
            if node['finalReviewer'] == 'human':
                await self.refused('studio_task_review', **approve)
                self.local_review(key,step,task['id'],'approve')
                result = await self.call('studio_task_publish', **ident)
            else:
                approved = await self.call('studio_task_review', **approve)
                self.assertEqual(approved['state'], '已通过')
                self.assertEqual(approved['review_note'], 'ok')
                result = await self.call('studio_task_publish', **ident)
            self.assertEqual(result['state'], '已发布')
            self.assertEqual(result['version'], 1)
            published[node['id']] = task['id']

        final = await self.call('studio_project_get', project=key)
        self.assertIn('types', final)
        self.assertEqual({t['id'] for t in final['tasks']}, set(published.values()))
        return final['tasks']

    async def check_service_api(self, schemas):
        name = "studio_service_manage"
        schema = schemas[name]
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        for definition in ("AgentService", "OperationService", "QueuedService", "VideoRuntime",
                           "NetworkEndpoint", "ProgramEndpoint", "AgentEndpoint",
                           "LocalCredential", "EnvironmentCredential"):
            self.assertFalse(schema["$defs"][definition]["additionalProperties"])
        marker = "dummy-plaintext-never-echo"
        api = dict(name="Sample", kind="api", address="https://example.org")
        key = "temporary"
        runtime = dict(uploadEndpoint="upload", usdCentsPerSecond=10, maxCostCents=70)
        queued = dict(name="Test", operation="fal.queue.video", model="model", capability="video/generate_video",
                      endpoint=key, runtime=runtime)
        self.assertTrue(validator.is_valid(dict(action="service", key=key, data=queued)))
        for action, data in [
            ("endpoint", None), ("endpoint", json.dumps(api)), ("credential", api),
            ("endpoint", dict(api, apiKey=marker)), ("credential", dict(kind="env", name="Wrong")),
            ("credential", dict(kind="dpapi", name="Test", ref=marker)),
            ("service", dict(queued, runtime=dict(runtime, maxCostCents=True))),
            ("service", dict(queued, runtime=dict(runtime, apiKey=marker))),
            ("service", dict(queued, schema={"type": "object"})),
            ("remove_service", {}), ("disable", dict(apiKey=marker)),
        ]:
            args = dict(action=action, key=key, data=data)
            self.assertFalse(validator.is_valid(args), action)
            result = await self.session.call_tool(name, args)
            self.assertTrue(result.isError)
            self.assertNotIn(marker, str(result.content))
        result = await self.session.call_tool("studio_credential_save", {"ticket": marker, "value": marker})
        self.assertTrue(result.isError)
        self.assertNotIn(marker, str(result.content))
        await self.refused(name, action="endpoint", key=key)
        self.assertNotIn(key, (await self.call("studio_service_list"))["endpoints"])
        await self.call(name, action="endpoint", key=key, data=api)
        unit = dict(name="Sample", endpoint=key, capability="generate_image",
                    operation="POST /image", schema={"type": "object", "additionalProperties": False})
        result = await self.call(name, action="service", key=key, data=unit)
        self.assertEqual(result["services"][key]["schema"], unit["schema"])
        for action in ("disable", "enable"):
            result = await self.call(name, action=action, key=key)
            self.assertEqual(result["services"][key]["enabled"], action == "enable")
        await self.refused(name, action="remove_endpoint", key=key)
        await self.call(name, action="remove_service", key=key)
        await self.call(name, action="remove_endpoint", key=key)
        binding = dict(project="demo", slot="generate_video", service_key="cloud")
        validator = Draft202012Validator(schemas["studio_service_bind"])
        self.assertTrue(validator.is_valid(binding))
        self.assertFalse(validator.is_valid(dict(binding, request_id="a" * 32)))
        self.assertTrue(validator.is_valid(dict(binding, task_id="T-" + "a"*16, request_id="a"*32,
                                                plan_sha256="b"*64, max_cost_cents=70)))

    async def test_all_deliverables(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            first, second, scratch, exported = base / 'a', base / 'b', base / 'scratch', base / 'export'
            for folder in (first, second, scratch):
                folder.mkdir()
            config = self.config = base / 'roots.json'
            config.write_text(
                json.dumps(
                    {
                        'previewProviders': {'local-image':dict(renderer='image',slots=['preview_image_source'])},
                        'review_policy': {'default': 'auto'}, 'roots': [
                            dict(path=str(first), default='metahuman'),
                            dict(path=str(second), default='video'),
                        ]
                    }
                ),
                encoding='utf8',
            )
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            proc = multiprocessing.get_context('spawn').Process(
                target=start_server, args=(BASE / 'mcp/server.py', config, port, 0))
            proc.start()
            self.addCleanup(proc.join, 10)
            self.addCleanup(proc.terminate)
            for _ in range(200):
                self.assertTrue(proc.is_alive())
                try:
                    _, writer = await asyncio.open_connection('127.0.0.1', port)
                except OSError:
                    await asyncio.sleep(0.05)
                    continue
                writer.close()
                await writer.wait_closed()
                break
            else:
                self.fail('Test MCP did not listen')
            url = f'http://127.0.0.1:{port}/mcp'
            async with streamable_http_client(url) as (rd, wr, _), ClientSession(rd, wr) as session:
                self.session = session
                await session.initialize()
                spec = await self.call("studio_pipeline_get", pipeline="metahuman")
                self.assertEqual([a["assetTypeId"] for a in spec["assetTypes"]],["turnaround","aligned_model","character"])
                self.assertEqual(spec["targets"][2]["requires"], [])
                self.assertEqual(spec["deliverables"][2]["prerequisiteCheckpointIds"], ["appearance"])
                self.assertLess(spec["checkpointOrder"].index("alignment"), spec["checkpointOrder"].index("facial_trace"))
                raw = await self.call("studio_pipeline_get", pipeline="metahuman", source=True)
                self.assertNotIn("targets", raw)
                self.assertNotIn("contract", raw["assetTypes"][0])
                await self.refused("studio_pipeline_update", pipeline="video", template=raw)
                await self.refused("studio_pipeline_update", pipeline="metahuman", template=spec)
                tools = await session.list_tools()
                self.assertEqual({t.name for t in tools.tools}, EXPECTED_TOOLS)
                schemas = {t.name: t.inputSchema for t in tools.tools}
                worktree = schemas["studio_service_worktree"]
                self.assertEqual(set(worktree["required"]), {"project", "task_id", "worktree_id", "action"})
                self.assertFalse(worktree["additionalProperties"])
                self.assertEqual(worktree["properties"]["action"]["enum"], ["remove", "restore"])
                self.assertNotIn("path", worktree["properties"])
                update = schemas["studio_pipeline_update"]
                self.assertEqual(update["$defs"]["Pipeline"]["properties"]["version"]["const"], 8)
                create = schemas["studio_task_create"]["properties"]
                self.assertFalse({"scope", "shot_inputs", "asset_id", "workspace"} & create.keys())
                self.assertFalse({"file_id", "asset_id"} & schemas["studio_editable_preview"]["properties"].keys())
                self.assertNotIn("studio_asset_register", schemas)
                self.assertNotIn("asset_id", schemas["studio_check_invalidate"]["properties"])
                self.assertTrue({"file_id", "input_task_ids", "source_commit"} <= create.keys())
                for tool in tools.tools:
                    if tool.name.startswith("studio_credential_"):
                        self.assertEqual(tool.meta["ui"]["visibility"], ["app"])
                    elif not tool.annotations.readOnlyHint:
                        self.assertEqual(tool.meta["ui"]["visibility"], ["model"])
                await self.check_service_api(schemas)

                async def endpoint(action, **data):
                    return await self.call("studio_service_manage", action=action, key="test-api",
                                           **({"data": data} if data else {}))
                added = await endpoint("endpoint", name="Cloud", kind="api", address="https://example.org")
                self.assertEqual(added["endpoints"]["test-api"]["name"], "Cloud")
                await endpoint("endpoint", name="Edited", kind="api", address="https://example.org/v1")
                current = await self.call("studio_service_list")
                self.assertEqual(current["endpoints"]["test-api"]["address"], "https://example.org/v1")
                if os.name == "nt":
                    await self.call("studio_service_manage", action="credential", key="main",
                                    data=dict(name="Primary", kind="dpapi"))
                    await endpoint("endpoint", name="Edited", kind="api", address="https://example.org/v1",
                                   credential="main")
                    target = dict(credential="main", endpoint="test-api")
                    self.assertEqual(await self.call("studio_workbench_open", credential_form=target),
                                     {"credential_form": target})
                    await self.refused("studio_workbench_open", project="demo", credential_form=target)
                    await self.refused("studio_workbench_open", credential_form=dict(target, endpoint="unrelated"))
                    await self.refused("studio_workbench_open", credential_form=dict(target, apiKey="dummy"))
                    challenge = await self.call("studio_credential_begin", **target)
                    encrypted = json.loads(subprocess.check_output(
                        ["node", str(BASE / "tests/credential_form.mjs")], input=json.dumps(challenge).encode()))
                    self.assertEqual(await self.call("studio_credential_save", **encrypted), {"saved": True})
                    await self.refused("studio_credential_save", **encrypted)
                    updated = await self.call("studio_service_list")
                    self.assertTrue(updated["credentials"]["main"]["configured"])
                    self.assertNotIn("dummy-credential-for-interop", json.dumps(updated))
                    await endpoint("endpoint", name="Edited", kind="api", address="https://example.org/v1")
                    await self.call("studio_service_manage", action="remove_credential", key="main")
                self.assertNotIn("test-api", (await endpoint("remove_endpoint"))["endpoints"])
                resources = await session.list_resources()
                self.assertEqual([str(r.uri) for r in resources.resources], ['ui://studio/workbench.html'])

                resource = await session.read_resource(resources.resources[0].uri)
                self.assertIn('image_pair_compare', resource.contents[0].text)
                self.assertNotIn('/* STUDIO_APP */', resource.contents[0].text)

                film = await self.exercise(first, scratch, 'demo', 'video', [], 15)
                await self.exercise(second, scratch, 'optional', 'metahuman', ['packaging'], 5)
                await self.exercise(first, scratch, 'normal', 'metahuman', [], 4)

                bake = await self.call("studio_task_create", project="normal", target_id="type:character",
                                       target_goal_ids=["face_texture_bake"], issue="Test check tools")
                params = dict(project="normal", task_id=bake["id"])
                status = await self.call("studio_task_check_get", **params)
                self.assertEqual(status["results"]["bake_image_spec"]["status"], "pending")
                report = await self.call("studio_task_check_run", **params, inputs={"image": "Source/missing.png"},
                                         check_ids=["bake_image_spec"])
                self.assertEqual(report["results"]["bake_image_spec"]["status"], "error")
                await self.refused("studio_task_validate", decision="pass", note="test", results={}, **params)

                assessment = await self.call("studio_task_create", project="normal", target_id="type:aligned_model",
                                             target_goal_ids=["hairless"], issue="Review 3D head and hair")
                ident = {"project":"normal", "task_id":assessment["id"]}
                await self.call("studio_task_attach_evidence", **ident, target_name="proof.md", content="hair visible")
                result = await self.call("studio_task_validate", **ident,
                                         decision="fail", note="review", results={key:dict(
                                             outcome="fail", reason=key+" hair visible", evidence=["Evidence/proof.md"])
                                             for key in ("model_parts_3d", "model_join_3d")})
                self.assertEqual(result["state"], "已退回")
                await self.refused("studio_task_publish", **ident)
                for status in ("failed","stale"):
                    if status=="stale":
                        await self.call("studio_check_invalidate", project="normal", asset_type_id="aligned_model",
                                        check_ids=["model_parts_3d","model_join_3d"], reason="source updated")
                    view = await self.call("studio_project_get", project="normal")
                    states = next(r for r in view["progress"] if r["assetTypeId"] == "aligned_model" and "fileId" not in r)["goalStatuses"]
                    self.assertEqual(states["hairless"]["status"], status)
                    self.assertEqual(next(r for r in view["progress"] if r["assetTypeId"] == "turnaround" and "fileId" not in r)["goalStatuses"]["likeness"]["status"], "passed")

                export_res = await self.call('studio_artifact_export', project='demo', target_dir=str(exported), deliverable_id='outline')
                self.assertEqual(export_res['count'], 1)
                self.assertTrue((exported / 'export-manifest.json').is_file())

                foreign = next(t for t in film if t['step'] == 1)
                wrong = await session.call_tool(
                    'studio_artifact_preview',
                    {'project': 'optional', 'task_id': foreign['id'], 'path': foreign['files'][0]['path']},
                )
                self.assertTrue(wrong.isError)
                self.assertIn('找不到当前项目的任务', wrong.content[0].text)

                (first / 'broken').mkdir()
                (first / 'broken' / 'project.json').write_text('{', encoding='utf8')
                home = await self.call('studio_project_list')
                self.assertEqual(set(home['projects']), {'normal', 'demo', 'optional'})
                self.assertIn('broken', home['errors'])
                self.assertIn("JSON 语法错误", home["errors"]["broken"])
                broken = first / "broken" / "project.json"
                invalid = json.loads((first / "demo" / "project.json").read_text(encoding="utf8"))
                del invalid["tasks"][0]["state"]
                broken.write_text(json.dumps(invalid), encoding="utf8")
                before = broken.read_bytes()
                refused = await self.session.call_tool("studio_task_create", {
                    "project": "broken", "target_id": "outline", "issue": "必须在写入前拒绝",
                })
                self.assertTrue(refused.isError)
                for detail in ("协议不符", "broken/project.json", "tasks.0.state", "缺少必填字段", "Agent"):
                    self.assertIn(detail, refused.content[0].text)
                self.assertEqual(broken.read_bytes(), before)
                self.assertFalse((broken.parent / "Tasks").exists())
                self.assertNotIn('types', home)
                self.assertEqual(set(home["pipelines"]), {"metahuman", "video"})
                self.assertEqual((await self.call("studio_project_get", project="demo"))["pipeline"],"video")
                old_project = await self.session.call_tool("studio_project_get", {"project":"nano/demo"})
                self.assertTrue(old_project.isError)
                old_flow = await self.session.call_tool("studio_project_init", {
                    "name":"obsolete", "template":"nano", "root":first.as_posix(),
                })
                self.assertTrue(old_flow.isError)
                old_root = await self.session.call_tool("studio_project_init", {
                    "name":"obsolete", "template":"video", "prefix":"nano/",
                })
                self.assertTrue(old_root.isError)
                self.assertFalse((first/"obsolete").exists())
                self.assertFalse((second/"obsolete").exists())
                await self.exercise(second, scratch, 'agent-test', 'video', [], 15, agent_test=True)
                duplicate = second/"DEMO"
                duplicate.mkdir()
                (duplicate/"project.json").write_text(json.dumps({"name":"DEMO","pipeline":"video"}))
                ambiguous = await self.call("studio_project_list")
                self.assertNotIn("demo", ambiguous["projects"])
                self.assertNotIn("DEMO", ambiguous["projects"])
                self.assertIn("同名",ambiguous["errors"]["demo"])
                self.assertTrue((await self.session.call_tool("studio_project_get",{"project":"demo"})).isError)


if __name__ == '__main__':
    unittest.main(verbosity=2)
