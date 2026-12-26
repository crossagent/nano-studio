// Component fixtures run in Node without an MCP host or an application global.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const ui = new URL('../mcp/ui/', import.meta.url);
const load = (path, entry = 'render') =>
  vm.runInNewContext(readFileSync(new URL(path, ui), 'utf8') + '\n' + entry, {});
function element(tag) {
  return {
    tag,
    children: [],
    style: {},
    dataset: {},
    value: '',
    clientWidth: 720,
    clientHeight: 600,
    append(n) {
      if (n && typeof n === 'object') n.parentElement = this;
      this.children.push(n);
    },
    replaceChildren() {
      this.children = [];
    },
    setAttribute(k, v) {
      this[k] = v;
    },
    removeAttribute(k) {
      delete this[k];
    },
  };
}
function add(parent, tag, textContent, className) {
  const n = Object.assign(element(tag), { textContent, className });
  parent.append(n);
  return n;
}
function click(parent, label, onclick) {
  return Object.assign(add(parent, 'button', label), { onclick });
}
function all(n) {
  return [n, ...n.children.flatMap(all)];
}
const byLabel = (container, text) => all(container).find((n) => n.textContent === text);

for (const folder of ['editors', 'views', 'previews']) {
  const directory = new URL(folder + '/', ui);
  for (const item of readdirSync(directory, { withFileTypes: true }).filter((entry) =>
    entry.isDirectory(),
  )) {
    test(folder + '/' + item.name + ' works without application globals', () => {
      const render = load(folder + '/' + item.name + '/render.js');
      const container = element('section');
      render(
        container,
        { typeId: 'demo', label: 'Fixture', shape: 'single', files: [], props: {}, sources: [] },
        { add, click, shell: (tags) => add(container, 'article', tags.join(' ')) },
      );
      assert.ok(container.children.length);
    });
  }
}

test('explicit input slots link to the selected publication in task order', () => {
  const db = {
    tasks: [{id:'task-A', deliverableId:'previs', version:3, files:[]}],
    targets: [{id:'previs', title:'白模'}],
  };
  const refs = vm.runInNewContext(readFileSync(new URL('assets.js', ui), 'utf8') + '\nrefs', {add, db});
  const card = element('section');
  refs(card, {'input:0':'task-A', 'input:1':'missing'});
  assert.ok(byLabel(card,'输入 1 · 白模 · v3 · task-A'));
  assert.ok(byLabel(card,'输入 2 · 未找到上游任务 · missing'));
});

test('image_pair_compare loads two previews and switches to a working opacity slider', async () => {
  const render = load('views/image_pair_compare/render.js');
  const container = element('section');
  const files = [{ path: 'a.png' }, { path: 'b.png' }];
  render(
    container,
    { typeId: 'example', label: 'Example', shape: 'pair', files, props: { labels: ['A', 'B'] } },
    {
      add,
      click,
      file: (p, f) => add(p, 'details', f.path),
      preview: async (f) => ({ image: 'preview:' + f.path }),
    },
  );
  await byLabel(container, '加载双图对比').onclick();
  assert.deepEqual(
    all(container)
      .filter((n) => n.tag === 'img')
      .map((n) => n.alt),
    ['A', 'B'],
  );
  byLabel(container, '叠图对比').onclick();
  const slider = all(container).find((n) => n.type === 'range');
  slider.value = '75';
  slider.oninput();
  assert.equal(all(container).find((n) => n.className === 'top').style.opacity, '0.75');
});

test('previews/image_preview renders empty state, inline image and stage zoom toggle', () => {
  const render = load('previews/image_preview/render.js');
  const empty = element('section');
  render(empty, { protocolId: 'image_preview', mode: 'inline', props: {} }, { add, click });
  assert.ok(all(empty).some((n) => /尚未加载/.test(n.textContent || '')));

  const stage = element('section');
  render(
    stage,
    {
      protocolId: 'viewport_3d_preview',
      mode: 'stage',
      source: 'Source/head.blend',
      payload: { image: 'data:image/webp;base64,AA==', provider: 'local-blender', sha256: '0123456789abcdef', params: { yaw: 45 } },
      props: {},
    },
    { add, click },
  );
  const img = all(stage).find((n) => n.tag === 'img');
  assert.equal(img.src, 'data:image/webp;base64,AA==');
  assert.equal(img.className, 'preview-image-fit');
  const toggle = byLabel(stage, '100% 原始尺寸');
  toggle.onclick();
  assert.equal(img.className, 'preview-image-actual');
  assert.equal(toggle.textContent, '适应画布');
});

test('previews/ue_preview renders empty state, contact sheet and video with loadMedia', async () => {
  const render = load('previews/ue_preview/render.js');
  const empty = element('section');
  render(empty, { protocolId: 'ue_character_preview', mode: 'inline', props: {} }, { add, click });
  assert.ok(all(empty).some((n) => /尚未加载/.test(n.textContent || '')));

  const stage = element('section');
  let calledWith = null;
  render(
    stage,
    {
      protocolId: 'ue_character_preview',
      mode: 'stage',
      source: 'native:Source/Unreal/Demo.uproject',
      payload: {
        video: { token: 'abc', url: '/preview-media/abc', bytes: 1234, durationSec: 2, fps: 24, hasAudio: true },
        poster: 'data:image/webp;base64,AA==',
        contactSheet: 'data:image/webp;base64,BB==',
        provider: 'local-unreal',
        sha256: '0123456789abcdef',
        telemetry: { lighting: 'studio', quality: 'epic', hairStrands: true, jawRangeCm: 1.4 },
      },
      props: {},
    },
    {
      add,
      click,
      loadMedia: async (media) => {
        calledWith = media.token;
        return 'blob:mock-video';
      },
    },
  );
  await Promise.resolve();
  const video = all(stage).find((n) => n.tag === 'video');
  assert.equal(video.src, 'blob:mock-video');
  assert.equal(calledWith, 'abc');
  const sheetToggle = byLabel(stage, '隐藏关键帧拼图');
  assert.ok(sheetToggle);
  sheetToggle.onclick();
  assert.equal(sheetToggle.textContent, '显示关键帧拼图');
});

test('video candidates load on request and preview only the selected run', async () => {
  const host = element('div');
  const candidates = ['a', 'b'].map(key => ({
    runId: key.repeat(32), source: 'Work/' + key.repeat(32) + '/candidate.mp4',
    modifiedMs: 123456, bytes: 100,
  }));
  const calls = [];
  const context = {
    add, click, project: 'demo',
    editableTypes: () => ({ timeline_edit: { previewSlot: { previewTypeId: 'video_preview' } } }),
    previewTypes: () => ({ video_preview: { previewView: 'generic_preview' } }),
    renderDocument: () => assert.fail('unexpected text'),
    PREVIEW_VIEWS: { generic_preview: load('previews/generic_preview/render.js') },
    tool: async (name, args) => {
      calls.push([name, args]);
      if (name === 'studio_video_candidates') return { candidates };
      if (name === 'studio_editable_preview') return { video: { token: 'abc', bytes: 3 } };
      return { dataBase64: 'YWJj', offset: 0, length: 3, eof: true };
    },
    atob, Blob, URL: { createObjectURL: () => 'blob:candidate' },
  };
  const render = vm.runInNewContext(['tasks.js', 'components/preview.js']
    .map(file => readFileSync(new URL(file, ui), 'utf8')).join('\n') + '\nrenderVideoCandidates', context);
  render(host, { id: 'T-test', assetTypeId: 'shot' });
  assert.equal(calls.length, 0);
  await byLabel(host, '查看候选视频').onclick();
  const select = all(host).find(n => n.tag === 'select');
  select.value = candidates[1].source;
  select.onchange();
  assert.equal(calls.length, 1);
  await byLabel(host, '预览候选视频').onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls[1][1].source, candidates[1].source);
  assert.equal(calls[1][1].source_type, 'timeline_edit');
  assert.equal(calls[2][0], 'studio_preview_media_read');
  const video = all(host).find(n => n.tag === 'video');
  assert.equal(video.src, 'blob:candidate');
  assert.equal(video.controls, true);
});

if (process.argv.includes('--bundle')) {
  test('app opens a project, isolates task sources and falls back on a missing view', async () => {
    const script = readFileSync(0, 'utf8').split('<script>')[1].split('</script>')[0];
    const body = element('main'),
      status = element('div');
    const listeners = [];
    const tasks = ['first', 'second'].map((id) => ({
      id,
      step: 1, assetTypeId:'story',targetGoalIds:['story_ready'],requiredDeliverableIds:[],checks:[],
      issue: id,
      state: 'fixture',
      source: [id + '.txt'],
      editableResources: [{sourceType:'text'}],
        editableSources:[{nativeDocument:id+'.txt',sourceTypes:['text'],path:id+'.txt',native:false}],
      inputs: {},
      files: [{ kind: 'doc', key: id, path: 'Output/doc/' + id + '.txt' }],
      availableActions: [{ id: 'validate_pass', label: '核验通过' }],
    }));
    const db = {
      pipeline: 'fixture',
      assetTypes: [{
        assetTypeId: 'story', title: 'Story', components: [], contract: { components: [] },
        goals: [{ goalId: 'story_ready', title: 'Story Ready', checkIds: ['c1'], inputIds: [], prerequisiteCheckpointIds: [] }],
        checkpoints: [{ checkpointId: 'story_ready', goal: {description:'Story Ready', prerequisiteCheckpointIds: []}, workEnvironment:{sourceFile:{types:[]},resource:{}}, validation:{criteria:[],resource:{}} }],
        checks: [{ checkId: 'c1', criteria: 'Story Ready', facts: [] }], inputs: [],
      }],
      progress: [{ assetTypeId: 'story', goalStatuses: { story_ready: { status: 'unknown' } }, checkResults: { c1: { status: 'unknown' } }, published: {} }],
      deliverables: [{ assetTypeId: 'story', deliverableId: 'write', title: 'Write', prerequisiteCheckpointIds: ['story_ready'], exportIds: [] }],
      directory: 'demo',
      inputs: [{}],
      tasks,
      adoptedSources: [{id:'adopted-fixture',title:'Imported work',kind:'image',path:'assets/photo.png',sha256:'a'}],
      targets: [
        { id: 'write', assetTypeId:'story', assetTitle:'Story', deliverableId:'write',includedGoalIds:['story_ready'], title: 'Write', editable: ['text'], exports: ['doc'], tools: [], checks: [] },
      ],
      types: {
        editableTypes: { text: { label: 'Text', previewSlot:{id:'preview_text',title:'Text preview',previewTypeId:'text_preview'}, extensions: ['.txt'], editorView: 'text_editor' } },
        artifactTypes: { doc: { label: 'Fixture', shape: 'single', artifactView: 'future_view' } },
        previewTypes: { text_preview: { label: '文稿预览', payloadKind: 'text', paramsSchema: { type: 'object', properties: {}, additionalProperties: false }, previewView: 'generic_preview', viewProps: {} } },
      },
    };
    const parent = {
      postMessage(m) {
        if (!m.id) return;
        const data =
          m.params.name === 'studio_project_list'
            ? {
                projects: { film: { name: 'film' } },
                roots: { '': { default: 'fixture' } },
                pipelines: ['fixture'],
                options: { fixture: {} },
                errors: {},
              }
            : m.params.name === 'studio_service_list'
              ? {credentials:{fal:{name:'Queue key',kind:'dpapi'},orphan:{name:'No endpoint',kind:'dpapi'}},
                 endpoints:{queue:{kind:'api',address:'https://queue.fal.run',credential:'fal'}}}
            : m.params.name === 'studio_project_get'
              ? db
              : {};
        const result = { structuredContent: data };
        queueMicrotask(() =>
          listeners.forEach((f) => f({ source: parent, data: { jsonrpc: '2.0', id: m.id, result } })),
        );
      },
    };
    vm.runInNewContext(script, {
      setTimeout,
      clearTimeout,
      parent,
      document: {
        createElement: element,
        createElementNS: (_, tag) => Object.assign(element(tag), { classList: { toggle() {} } }),
        getElementById: (id) => (id === 'body' ? body : status),
        body,
      },
      window: { addEventListener: (_, fn) => listeners.push(fn) },
      ResizeObserver: class {
        observe() {}
      },
    });
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(status.textContent || '', '');
    await byLabel(body, '凭证管理').onclick();
    assert.ok(byLabel(body, 'Queue key'));
    assert.ok(!byLabel(body, 'No endpoint'));
    await byLabel(body, '← 返回项目列表').onclick();
    await byLabel(body, '打开工作台 →').onclick();
    assert.equal(status.textContent || '', '');
    const nav = all(body).find((n) => n['aria-label'] === '项目导航');
    assert.deepEqual(nav.children.map((n) => n.textContent), ['参考','进度','任务','产物']);
    assert.equal(byLabel(nav, '进度')['aria-current'], 'page');
    await byLabel(nav, '任务').onclick();
    assert.equal(byLabel(all(body).find((n) => n['aria-label'] === '项目导航'), '任务')['aria-current'], 'page');
    const openTask = id => all(body).find((n) => n['aria-label'] === '打开任务：' + id).onclick();
    await openTask('first');
    assert.ok(byLabel(body, 'Output/doc/first.txt'));
    assert.ok(!byLabel(body, 'Output/doc/second.txt'));
    await byLabel(body, '← 返回任务').onclick();
    await openTask('second');
    assert.ok(byLabel(body, '任务 second'));
    assert.ok(!byLabel(body, 'Output/doc/first.txt'));
    assert.equal(status.textContent || '', '');
    assert.ok(!byLabel(body, '提交验收'));
    assert.equal(byLabel(body, '在创作工具中打开（预留）').disabled,true);
    await byLabel(body, '独立预览').onclick();
    assert.ok(all(body).some((n) => n.dataset?.view === 'preview'));
    await byLabel(body, '← 返回任务').onclick();
    assert.ok(byLabel(body, '任务 second'));
    await byLabel(body,'产物').onclick();
    await byLabel(body,'列表').onclick();
    const archiveRow=all(body).find(n=>n.tag==='tr' && byLabel(n,'adopted-fixture'));
    assert.ok(archiveRow);
    assert.equal(all(archiveRow).find(n=>n.tag==='td' && n.dataset.column==='published').children[0].textContent,'—');
    assert.equal(all(archiveRow).filter(n=>n.tag==='time').length,0);
    assert.ok(byLabel(body,'交付标准'));
    assert.ok(!byLabel(body,'设置'));
    assert.doesNotMatch(script,/studio_(?:service_(?!list\b)|credential_(?!begin\b|save\b)|task_|asset_invalidate|project_init)/);
  });
}


test('download uses exact embedded bytes only when the host advertises support', async () => {
  const calls = [];
  const api = vm.runInNewContext(
    readFileSync(new URL('mcp-client.js', ui), 'utf8') +
    '\nrpc = mock; ({downloadArtifact, grant: () => {hostCapabilities={downloadFile:{}};}})',
    { mock:(method,params)=>{calls.push({method,params});return {};},
      document:{referrer:''}, window:{addEventListener(){}} },
  );
  await assert.rejects(api.downloadArtifact('image.png',{image:'data:image/png;base64,AQID'}),/当前宿主不支持下载/);
  assert.equal(calls.length,0);
  api.grant();
  await api.downloadArtifact('head.glb',{model:'AQIDBA=='});
  await api.downloadArtifact('face image.png',{image:'data:image/png;base64,AAEC'});
  const payload = JSON.parse(JSON.stringify(calls));
  assert.deepEqual(payload,[{method:'ui/download-file',params:{contents:[{
    uri:'artifact://studio/head.glb',mimeType:'model/gltf-binary',blob:'AQIDBA==',
  }]}},{method:'ui/download-file',params:{contents:[{
    uri:'artifact://studio/face%20image.png',mimeType:'image/png',blob:'AAEC',
  }]}}]);
});

test('alignment shows measured transforms and warns on nonzero pivots', () => {
  const render = load('previews/image_preview/render.js');
  const host = element('section');
  const mesh = { name: 'Head_LOD0', vertices: 33845, pivot: [0,0,0], scale: [1,1,1] };
  const payload = { image: 'data:image/png;base64,AA==', params: { preset: 'head_alignment' },
    scene: { meshes: [mesh, { ...mesh, name: 'External', pivot: [0,0,0.01] }] } };
  render(host, { payload, mode: 'stage' }, { add, click });
  assert.ok(all(host).some(n => n.textContent?.includes('33845 顶点')));
  assert.ok(all(host).some(n => n.textContent?.includes('需复核 · External')));
  assert.equal(all(host).filter(n => n.tag === 'img').length, 1);
});

test('progress links cross assets in both directions without changing checklist verdicts', () => {
  const role = (asset, id, parents) => ({
    assetTypeId: asset, title: asset, components: [], contract: { components: [] },
    goals: [{ goalId: id, title: id, checkIds: [id], inputIds: [], prerequisiteCheckpointIds: parents }],
    checkpoints: [{ checkpointId: id, goal: {description:id,prerequisiteCheckpointIds:parents},workEnvironment:{sourceFile:{types:[]},resource:{}},validation:{criteria:[],resource:{}} }],
    checks: [{ checkId: id, criteria: id, facts: [] }], inputs: [],
  });
  const db = {
    pipeline: 'metahuman', pipelineVersion: 8,
    assetTypes: [role('character', 'trace', ['align']), role('model', 'align', [])],
    progress: [['character', 'trace', 'passed'], ['model', 'align', 'stale']].map(([assetTypeId, id, status]) => ({
      assetTypeId, goalStatuses: { [id]: { status } }, checkResults: { [id]: { status } }, published: {},
    })),
    tasks: [{assetTypeId: 'model', targetGoalIds: ['align'], state: '已完成'}],
    deliverables: [{assetTypeId: 'model', deliverableId: 'bundle', title: 'Bundle',
      prerequisiteCheckpointIds: ['align'], exportIds: []}],
  };
  const before = JSON.stringify(db);
  const B = element('main');
  const context = {
    db, B, project: 'demo', click, progressKey: 'character:trace', artifactEntries: () => [],
    add(parent, ...args) {
      return Object.assign(add(parent, ...args), {parentElement: parent, clientWidth: 720, clientHeight: 600});
    },
    document: {createElementNS: (_, tag) => Object.assign(element(tag), {classList: {toggle() {}}})},
  };
  vm.runInNewContext(readFileSync(new URL('pipeline.js', ui), 'utf8') + '\nrenderPipeline("progress")', context);
  const node = key => all(B).find(n => n.dataset.key === key);
  assert.equal(node('character:trace').dataset.state, 'passed');
  assert.equal(node('model:align').dataset.state, 'stale');
  assert.equal(all(B).filter(n => n.tag === 'path').length, 2);
  const follow = name => all(B).find(n => n.tag === 'button' && !n.dataset.key && byLabel(n, name)).onclick();
  follow('align');
  assert.equal(node('model:align')['aria-pressed'], 'true');
  follow('trace');
  assert.equal(node('character:trace')['aria-pressed'], 'true');
  assert.equal(JSON.stringify(db), before);
});

// Production and evidence projections have no authority over each other's source.
function renderGuideFixture(render,host,{checkpointId,goal,views},tasks) {
  const cp={checkpointId,goal:{description:goal,prerequisiteCheckpointIds:[]},
    workEnvironment:{sourceFile:{types:['fixture']},resource:{}},validation:{criteria:[],resource:{}}};
  const workViews=views.filter(v=>v.editablePreview).map(({artifactPreview,...work})=>work);
  const evidenceViews=views.filter(v=>v.artifactPreview).map(({editablePreview,...evidence})=>evidence);
  render(host,cp,tasks,{skills:[],workViews,evidenceViews});
}
test('review view delegates protocol and evidence selection to MCP, preserving task and angle', async () => {
  const calls = [];
  const tool = async (name, args) => {
    calls.push([name, args]);
    if (args.params.angle === 30) throw Error('缺少帧');
    return {origin:name === 'studio_editable_preview' ? 'live' : 'draft', source:'pair',
      image:'data:image/png;base64,AA=='};
  };
  const render = vm.runInNewContext(readFileSync(new URL('pipeline.js',ui),'utf8')+'\nrenderCheckpointGuide',
    {project:'demo', db:{}, add, click, tool});
  const host = element('div');
  const view = {viewId:'different_id', title:'双色验收', instructions:'同机位', checkIds:['shape'],
    editablePreview:{angles:[-30,0,30],params:{}},artifactPreview:{angles:[-30,0,30],evidenceFolder:'Frames',params:{}}};
  renderGuideFixture(render,host,{checkpointId:'identity',goal:'角色',skills:[],views:[view]},[{id:'t1'}]);
  const box = all(host).find(e => e.ontoggle);
  assert.equal(calls.length,0);
  box.open = true;
  await box.ontoggle();
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), ['studio_artifact_preview',
    {project:'demo',task_id:'t1',checkpoint_id:'identity',view_id:'different_id',params:{angle:0}}]);
  assert.equal(all(box).find(e => e.tag === 'img').src,'data:image/png;base64,AA==');
  await byLabel(box,'30°').onclick();
  assert.equal(calls[1][0],'studio_artifact_preview');
  assert.equal(calls.length,2);
  assert.ok(all(box).some(el => el.textContent?.includes('缺少帧')));
  const working = all(host).find(e => e.dataset.preview === 'editablePreview');
  assert.equal(byLabel(box,'实时渲染登记源'),undefined);
  assert.equal(byLabel(working,'刷新留证'),undefined);
  await byLabel(working,'30°').onclick();
  assert.equal(calls[2][0],'studio_editable_preview');
  assert.equal(calls[2][1].params.angle,30);
});

test('work and evidence get independent selectors without stale or duplicated preview entries', async () => {
  const calls=[];
  const tool = async (name,args) => {
    calls.push([name,args]);
    return {origin:'live',image:'frame',source:'candidate:A'};
  };
  const render = vm.runInNewContext(readFileSync(new URL('pipeline.js',ui),'utf8')+'\nrenderCheckpointGuide',
    {project:'demo',db:{pipeline:'metahuman'},add,click,tool});
  const host=element('div');
  const fit = {viewId:'neutral_compare',title:'拟合',instructions:'叠图',checkIds:['shape'],
    editablePreview:{sourceType:'ue_project',referenceFileId:'head_target',angles:[0],params:{poseView:'initial'}},
    artifactPreview:{layout:'fit_pair',evidenceFolder:'SolveUE',angles:[0]}};
  const work = {viewId:'creator_face_work',title:'精修',instructions:'候选',checkIds:['shape'],
    editablePreview:{sourceType:'ue_project',allowCandidates:true,angles:[0,45],params:{}}};
  const table = {viewId:'face_sections',title:'截面表',checkIds:['shape'],
    artifactPreview:{layout:'file',angles:[0],params:{filename:'Sections.md'}}};
  const cp = {checkpointId:'identity',goal:'头部',skills:[],views:[fit,work,table]};
  renderGuideFixture(render,host,cp,[{id:'T',working_files:{Evidence:['Evidence/Sections.md']},candidatesByType:{ue_project:['A']}}]);
  const [editor,artifact] = all(host).filter(e=>e.dataset.preview);
  const choice=all(editor).find(e=>e.tag==='select');
  assert.deepEqual(choice.children.map(o=>o.value),['neutral_compare','creator_face_work']);
  assert.equal(all(artifact).some(e=>e.tag==='select'),false);
  assert.ok(byLabel(artifact,'截面表'));
  assert.equal(all(host).some(e=>e.textContent?.includes('自由查看')),false);
  choice.value='creator_face_work';
  choice.onchange();
  assert.equal(calls.length,0);
  const source=all(editor).filter(e=>e.tag==='select')[1];
  source.value='A';
  await byLabel(editor,'45°').onclick();
  assert.equal(calls[0][0],'studio_editable_preview');
  assert.equal(calls[0][1].view_id,'creator_face_work');
  assert.equal(calls[0][1].params.candidate,'A');
  const empty=element('div');
  render(empty,cp,[{id:'T',working_files:{Evidence:[]}}]);
  assert.equal(all(empty).some(e=>e.dataset.preview==='artifactPreview'),false);
  assert.equal(calls.length,1);
});

test('Creator checkpoint selects the live copy first and isolates saved display settings', async () => {
  const calls = [];
  const render = vm.runInNewContext(readFileSync(new URL('pipeline.js',ui),'utf8')+'\nrenderCheckpointGuide',
    {project:'demo',db:{},add,click,tool:async (name,args) => {
      assert.equal(name,'studio_editable_preview');
      calls.push(args);
      return {origin:'live',source:'Work/frame.png',image:'native',
        telemetry:{session:'current',revision:2,dirty:true,fromCandidate:'A'}};
    }});
  const view = {viewId:'body_compare',title:'身体',checkIds:['shape'],editablePreview:{
    sourceType:'ue_project',params:{cameraFrame:'body',skinMode:'clay'},angles:[0,45],
    sessionFrames:['body','neck'],bodyReview:{frames:['body','neck','hands','feet'],skins:['clay','editable']}}};
  const task = {id:'T',editableResources:[{sourceType:'ue_project',operations:{engine_action:['body']}}],
    candidatesByType:{ue_project:['A']}};
  const cp = {checkpointId:'body_fit',goal:'比例',views:[view]};
  const host = element('div');
  renderGuideFixture(render,host,cp,[task]);
  const selects = () => all(host).filter(n=>n.tag==='select');
  const [source,frame] = selects();
  assert.equal(selects().length,2);
  assert.equal(source.value,'@session');
  assert.deepEqual(frame.children.map(n=>n.value),['body','neck']);
  assert.equal(calls.length,0);
  frame.value = 'neck';
  await byLabel(host,'斜侧面').onclick();
  assert.deepEqual({...calls[0].params},{useSession:true,cameraFrame:'neck',angle:45});
  assert.ok(byLabel(host,'Creator · A · 版本 2 · 未保存 · 45°'));
  source.value='A';
  source.onchange();
  assert.equal(all(host).some(n=>n.tag==='img'),false);
  const [,still,skin] = selects();
  still.value='feet'; skin.value='editable';
  await byLabel(host,'实时渲染所选源').onclick();
  assert.deepEqual({...calls[1].params},{useSession:false,candidate:'A',cameraFrame:'feet',skinMode:'editable',angle:45});
  source.value='@session';
  source.onchange();
  await byLabel(host,'读取常驻视口').onclick();
  assert.deepEqual({...calls[2].params},{useSession:true,cameraFrame:'body',angle:45});
  const noAccess = element('div');
  renderGuideFixture(render,noAccess,cp,[{...task,editableResources:[]}]);
  assert.equal(byLabel(noAccess,'读取常驻视口'),undefined);
});

test('body review compares evidence via MCP and keeps live controls separate', async () => {
  const calls = [];
  const tool = async (name, args) => {
    calls.push({...args,name});
    return name === 'studio_editable_preview' ? {origin:'live',image:'live',source:'registered'} :
      {origin:'draft', source:'frame', image:args.params.candidate || 'A', candidate:args.params.candidate || 'A',
       candidates:['A','B'], measurements:{Fat:{actual:-1,pinned:true,target:-1}}};
  };
  const render = vm.runInNewContext(readFileSync(new URL('pipeline.js',ui),'utf8')+'\nrenderCheckpointGuide',
    {project:'demo',db:{},add,click,tool});
  const host = element('div');
  const view = {viewId:'custom',title:'body',instructions:'',checkIds:['shape'],artifactPreview:{layout:'body_compare',angles:[0,90,180]},editablePreview:{
    angles:[0,90,180,45],params:{cameraFrame:'body',skinMode:'clay'},evidenceFolder:'Native',
    bodyReview:{frames:['body','neck'],skins:['clay','editable']}}};
  renderGuideFixture(render,host,{checkpointId:'fit',goal:'shape',skills:[],views:[view]},[{id:'t1'}]);
  const box = all(host).find(e=>e.ontoggle);
  box.open=true;
  await box.ontoggle();
  const working = all(host).find(e => e.dataset.preview === 'editablePreview');
  const [frame,skin] = all(working).filter(e=>e.tag==='select');
  const [primary,compare] = all(box).filter(e=>e.tag==='select');
  assert.equal(all(box).filter(e=>e.tag==='select').length,2);
  assert.equal(byLabel(box,'斜侧面'),undefined);
  assert.equal(primary.value,'A');
  compare.value='B';
  await compare.onchange();
  await byLabel(box,'侧面').onclick();
  assert.deepEqual(calls.slice(-2).map(x=>[x.params.angle,x.params.candidate,x.name]),[[90,'A','studio_artifact_preview'],[90,'B','studio_artifact_preview']]);
  assert.deepEqual(all(box).filter(x=>x.tag==='img').map(x=>x.src),['A','B']);
  frame.value='neck'; skin.value='editable';
  await byLabel(working,'实时渲染登记源').onclick();
  const last = calls.at(-1);
  assert.equal(last.params.candidate,undefined);
  assert.equal(last.params.cameraFrame,'neck');
  assert.equal(last.params.skinMode,'editable');
});

test('checkpoint renders text and sends only declared typed options and matching candidates', async () => {
  const calls = [];
  const tool = async (name, args) => {
    calls.push([name, args]);
    return {origin:'live', source:'candidate:A', text:'<script>text</script>'};
  };
  const render = vm.runInNewContext(readFileSync(new URL('pipeline.js',ui),'utf8')+'\nrenderReviewViews',
    {project:'demo',db:{},add,click,tool,renderDocument:(container,path,text)=>{
      assert.equal(path,'candidate:A');
      add(container,'pre',text);
    }});
  const host = element('div');
  render(host, {id:'T', candidatesByType:{doc:['A'],other:['B']}}, 'fit', {
    viewId:'proof', title:'Proof', editablePreview:{
      sourceType:'doc',source:'Source/proof.md',angles:[0],params:{size:1},
      options:{size:[1,3]},allowCandidates:true,
    },
  });
  const [size, source] = all(host).filter(el=>el.tag==='select');
  assert.deepEqual(source.children.map(el=>el.value),['','A']);
  size.value='1'; source.value='A';
  await byLabel(host,'实时渲染所选源').onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0][1].params)),{angle:0,size:3,candidate:'A'});
  assert.equal(all(host).find(el=>el.tag==='pre').textContent,'<script>text</script>');
});

test('historical checkpoint chooses its frozen view and plays original media', async () => {
  for (const kind of ['video','audio']) {
    const calls=[];
    const tool = async (name,args) => {
      calls.push([name,args]);
      return {origin:'frozen',source:'proof',[kind]:{token:kind}};
    };
    const loadPreviewMedia = async media => 'blob:'+media.token;
    const render = vm.runInNewContext(readFileSync(new URL('pipeline.js',ui),'utf8')+'\nrenderCheckpointGuide',
      {project:'demo',db:{pipeline:'sample'},add,click,tool,loadPreviewMedia});
    const host=element('div');
    const view={viewId:'pose_file',title:'Same short ID',checkIds:['proof'],artifactPreview:{layout:'file',angles:[0]}};
    const cp={checkpointId:'check',goal:'Goal',skills:[],views:[view]};
    const task={id:'T',viewValidationId:'s1',validation:{viewSnapshot:{}},
      checkpoints:[{...cp,views:[{...view,viewId:'old'}]}]};
    render(host,cp,[task]);
    assert.equal(all(host).some(el=>el.dataset.preview==='editablePreview'),false);
    const box=all(host).find(el=>el.ontoggle);
    box.open=true;
    await box.ontoggle();
    assert.equal(calls.length,1);
    assert.equal(calls[0][0],'studio_artifact_preview');
    assert.equal(calls[0][1].view_id,'old');
    assert.equal(calls[0][1].validation_id,'s1');
    assert.equal(all(box).find(el=>el.tag===kind).src,'blob:'+kind);
  }
});

test('registered Creator sources do not get extra groom, sequence or free preview controls', () => {
  const types = Object.fromEntries(['ue_project','groom_source','level_sequence_source'].map(id =>
    [id,{qualifiedId:'metahuman/'+id,extensions:['.uasset'],label:id,editorView:id}]));
  const inline=[];
  const render = vm.runInNewContext(readFileSync(new URL('components/editable.js',ui),'utf8')+'\nrenderEditableSection',
    {add,click,editableTypes:()=>types,EDITOR_VIEWS:{},renderInlinePreview:(_,params)=>inline.push(params)});
  const resource={sourceType:'ue_project',qualifiedId:'metahuman/ue_project',checkpointPreview:true};
  const sources=[{nativeDocument:'Source/Game.uproject',path:'Source/MHC.uasset',native:true,sourceTypes:['ue_project']}];
  const task={id:'T',editableSources:sources,editableResources:[resource]};
  const host=element('div');
  const target={editable:Object.keys(types)};
  render(host,target,[task]);
  assert.equal(inline.length,0);
  assert.equal(all(host).filter(el=>el.tag==='article').length,1);
  assert.ok(byLabel(host,'ue_project (ue_project)'));
  render(element('div'),target,[{...task,checkpoints:[],viewValidationId:'history'}]);
  assert.equal(inline.length,0);
  render(element('div'),target,[{...task,editableResources:[{...resource,checkpointPreview:false}]}]);
  assert.equal(inline.length,1);
});


test('editable execution resources are queried on demand and use Resource IDs rather than route IDs', async () => {
  let calls = 0;
  const host=element('div');
  const render=vm.runInNewContext(readFileSync(new URL('components/editable.js',ui),'utf8')+'\nrenderExecutionResources',
    {add,click,project:'demo',tool:async (name,args)=>{
      assert.equal(name,'studio_service_list');assert.equal(args.project,'demo');calls++;
      return {bindings:{model:'tool'},services:{tool:{provisions:[
        {bound:true,resource:'shared-worker',resourceMode:'shared',resourceCapacity:2,endpoint:'local-route',busy:true}
      ]}}};
    }});
  render(host,['model']);
  assert.equal(calls,0);
  await byLabel(host,'查询执行资源').onclick();
  assert.equal(calls,1);
  assert.ok(all(host).some(n=>n.textContent?.includes('shared-worker') && n.textContent.includes('local-route')));
});
