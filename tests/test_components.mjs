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
    append(n) {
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

test('review panel uses server actions even for an unfamiliar state', () => {
  const render = load('components/actions.js', 'renderActions');
  const card = element('article');
  const calls = [];
  render(
    card,
    {
      id: 'T-demo',
      step: 1, assetId:'story',targetGoalIds:['story_ready'],requiredDeliverableIds:[],checks:[],
      state: 'future',
      availableActions: [
        { id: 'reject', label: '退回', requiresNote: true },
        { id: 'approve', label: '通过', localOnly: true },
      ],
    },
    'film',
    { add, click, change: (...params) => calls.push(params) },
  );
  assert.equal(all(card).filter((n) => n.tag === 'button').length, 1);
  assert.match(all(card).find((n) => n.tag === 'code').textContent, /approve$/);
  assert.throws(() => byLabel(card, '退回').onclick(), /说明/);
  all(card).find((n) => n.tag === 'input').value = ' revise ';
  byLabel(card, '退回').onclick();
  assert.equal(calls[0][2].note, 'revise');
});

// The optional assembled resource is provided by the Python integration test.
if (process.argv.includes('--bundle')) {
  test('app opens a project, isolates task sources and falls back on a missing view', async () => {
    const script = readFileSync(0, 'utf8').split('<script>')[1].split('</script>')[0];
    const body = element('main'),
      status = element('div');
    const listeners = [];
    const tasks = ['first', 'second'].map((id) => ({
      id,
      step: 1, assetId:'story',targetGoalIds:['story_ready'],requiredDeliverableIds:[],checks:[],
      issue: id,
      state: 'fixture',
      source: [id + '.txt'],
      inputs: {},
      files: [{ kind: 'doc', key: id, path: 'Output/doc/' + id + '.txt' }],
      availableActions: [{ id: 'submit', label: '提交验收' }],
    }));
    const db = {
      pipeline: 'fixture',
      assets:[{assetTypeId:'story',title:'Story'}],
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
    const bindings = {};
    const serviceView = {
      project: 'film', bindings, endpoints: {}, credentials: {},
      slots: { generate_text: { title: '文稿生成', choices: ['writer'] } },
      services: { writer: { enabled: true, bound: true, name: 'Writer', provider: 'agent', capability: 'generate_text' } },
    };
    const parent = {
      postMessage(m) {
        if (!m.id) return;
        if (m.params.name === 'studio_service_bind') {
          const { project, slot, service_key } = m.params.arguments;
          assert.equal(project, 'film');
          assert.equal(slot, 'generate_text');
          bindings[slot] = service_key;
        }
        const data =
          m.params.name === 'studio_project_list'
            ? {
                projects: { film: { name: 'film' } },
                roots: { '': { default: 'fixture' } },
                pipelines: ['fixture'],
                options: { fixture: {} },
                errors: {},
              }
            : m.params.name === 'studio_project_get'
              ? db
              : ['studio_service_list','studio_service_bind'].includes(m.params.name) ? serviceView : {};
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
    await byLabel(body, '打开工作台 →').onclick();
    assert.equal(status.textContent || '', '');
    const nav = all(body).find((n) => n['aria-label'] === '项目导航');
    assert.deepEqual(nav.children.map((n) => n.textContent), ['参考','流程','任务','产物']);
    assert.equal(byLabel(nav, '任务')['aria-current'], 'page');
    const openTask = id => all(body).find((n) => n['aria-label'] === '打开任务：' + id).onclick();
    await openTask('first');
    assert.ok(byLabel(body, 'Output/doc/first.txt'));
    assert.ok(!byLabel(body, 'Output/doc/second.txt'));
    await byLabel(body, '← 返回任务').onclick();
    await openTask('second');
    assert.ok(byLabel(body, '任务 second'));
    assert.ok(!byLabel(body, 'Output/doc/first.txt'));
    assert.equal(status.textContent || '', '');
    assert.ok(byLabel(body, '提交验收'));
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
    await byLabel(body, '设置').onclick();
    assert.ok(byLabel(body, 'film · 制作服务'));
    const picker = all(body).find(n => n['aria-label'] === '文稿生成 修改服务');
    assert.ok(byLabel(picker, 'Writer · 外部 Agent'));
    picker.value = 'writer';
    await byLabel(body, '保存绑定').onclick();
    assert.equal(bindings.generate_text, 'writer');
    assert.ok(byLabel(body, '外部 Agent · 项目绑定'));
    assert.ok(!byLabel(body, '检查服务连接'));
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

test('settings create an endpoint, inherit credentials and show only owner', async () => {
  const B = element('main');
  const registry = {
    account: { id: 'owner', name: '管理员' },
    credentials: { main: { name: 'Primary', kind: 'dpapi', configured: false } },
    endpoints: {}, services: {},
  };
  const calls = [];
  const render = vm.runInNewContext(readFileSync(new URL('services.js', ui), 'utf8') + '\nshowServices', {
    B, registry, project: '', endpointFilter: '', click, load, resetCardPreviewQueue() {},
    credentialEntry: () => {},
    add(parent, ...args) {
      const n = add(parent, ...args);
      n.parentElement = parent;
      n.scrollIntoView = () => {};
      return n;
    },
    async tool(name, args) {
      if (name === 'studio_service_manage') {
        calls.push(args);
        registry[args.action + 's'][args.key] = args.data;
      }
      return registry;
    },
  });
  render('接入点');
  byLabel(B, '＋ 新增接入点').onclick();
  const fields = tag => all(B).filter(n => n.tag === tag);
  const inputs = fields('input');
  inputs[0].value = 'cloud';
  inputs[1].value = 'Cloud';
  inputs[2].value = 'https://example.org/v1';
  fields('select')[1].value = 'main';
  await byLabel(B, '保存').onclick();
  assert.equal(calls[0].data.credential, 'main');
  assert.equal(calls[0].data.kind, 'api');
  byLabel(B, '查看服务（0）').onclick();
  byLabel(B, '＋ 新增服务').onclick();
  const service = fields('input');
  for (const [i, v] of ['draw','Draw','generate_image','POST /images','model'].entries()) service[i].value = v;
  await byLabel(B, '保存').onclick();
  assert.equal(calls[1].data.endpoint, 'cloud');
  assert.equal(calls[1].data.credential, '');
  assert.ok(!('terminal' in calls[1].data));
  render('凭证');
  byLabel(B, '＋ 新增凭证').onclick();
  assert.ok(byLabel(B, '环境变量名（仅填写变量名）').hidden);
  render('账户');
  assert.ok(byLabel(B, '管理员 · owner'));
  assert.ok(!byLabel(B, '终端'));
});
