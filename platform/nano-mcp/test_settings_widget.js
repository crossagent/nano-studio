// Stateful DOM simulation test for widget.html: every render() parses fresh DOM nodes
// from innerHTML so any premature render() wiping user inputs fails immediately.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const html = fs
  .readFileSync(path.join(__dirname, 'widget.html'), 'utf8')
  .replaceAll('__NANO_ORIGIN__', 'http://127.0.0.1:4292');
const script = html.split('<script>')[1].split('</script>')[0];

function unescapeAttr(s) {
  return String(s || '')
    .replaceAll('&quot;', '"')
    .replaceAll('&#39;', "'")
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&amp;', '&');
}

function parseAttrs(str) {
  const attrs = {};
  const re = /([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let m;
  while ((m = re.exec(str))) {
    attrs[m[1]] = m[2] != null ? unescapeAttr(m[2]) : m[3] != null ? unescapeAttr(m[3]) : m[4] != null ? unescapeAttr(m[4]) : true;
  }
  return attrs;
}

class FakeElement {
  constructor(tag, attrs = {}) {
    this.tag = tag;
    this.attrs = attrs;
    this.id = attrs.id || '';
    this.dataset = {};
    for (const [k, v] of Object.entries(attrs)) {
      if (k.startsWith('data-')) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        this.dataset[camel] = String(v);
      }
    }
    this.type = attrs.type || (tag === 'select' ? 'select-one' : 'text');
    this.value = attrs.value != null ? String(attrs.value) : '';
    this.checked = 'checked' in attrs;
    this.disabled = 'disabled' in attrs;
    this.hidden = 'hidden' in attrs;
    this.innerText = '';
    this.focus = () => {};
    this.addEventListener = () => {};
    this.getAttribute = (k) => (k in this.attrs ? String(this.attrs[k]) : null);
    this.setAttribute = (k, v) => { this.attrs[k] = String(v); };
    this.removeAttribute = (k) => { delete this.attrs[k]; };
    this.closest = (sel) => (sel === '[data-a]' && this.dataset.a != null ? this : null);
  }
}

function buildDomFromHtml(markup) {
  const nodes = [];
  // Parse <input ...>, <textarea ...>...</textarea>, <select ...>...</select>, <button ...>
  const inputRe = /<input\b([^>]*)>/gi;
  let m;
  while ((m = inputRe.exec(markup))) {
    nodes.push(new FakeElement('input', parseAttrs(m[1])));
  }
  const taRe = /<textarea\b([^>]*)>([\s\S]*?)<\/textarea>/gi;
  while ((m = taRe.exec(markup))) {
    const el = new FakeElement('textarea', parseAttrs(m[1]));
    el.value = unescapeAttr(m[2]);
    nodes.push(el);
  }
  const selRe = /<select\b([^>]*)>([\s\S]*?)<\/select>/gi;
  while ((m = selRe.exec(markup))) {
    const el = new FakeElement('select', parseAttrs(m[1]));
    const optRe = /<option\b([^>]*)>/gi;
    let firstVal = null;
    let selectedVal = null;
    let om;
    while ((om = optRe.exec(m[2]))) {
      const oa = parseAttrs(om[1]);
      if (firstVal === null && oa.value != null) firstVal = String(oa.value);
      if ('selected' in oa && oa.value != null) selectedVal = String(oa.value);
    }
    el.value = selectedVal != null ? selectedVal : (firstVal || '');
    nodes.push(el);
  }
  const btnRe = /<button\b([^>]*)>/gi;
  while ((m = btnRe.exec(markup))) {
    nodes.push(new FakeElement('button', parseAttrs(m[1])));
  }
  return nodes;
}

let currentHtml = '';
let domNodes = [];

function matchSelector(el, sel) {
  if (sel.startsWith('#')) return el.id === sel.slice(1);
  if (sel === '[data-a]') return el.dataset.a != null;
  if (sel.startsWith('[data-a="')) return el.dataset.a === sel.slice(9, -2);
  if (sel === '[data-tool-cap]:checked') return el.dataset.toolCap != null && el.checked;
  if (sel === '[data-def-tool]') return el.dataset.defTool != null;
  if (sel === '[data-wf-tool]') return el.dataset.wfTool != null;
  if (sel === '[data-ed-param]') return el.dataset.edParam != null;
  if (sel === '[data-field]') return el.dataset.field != null;
  const attrEq = sel.match(/^\[data-([a-z-]+)="([^"]+)"\]$/);
  if (attrEq) {
    const camel = attrEq[1].replace(/-([a-z])/g, (_, c) => c.toUpperCase());
    return el.dataset[camel] === attrEq[2];
  }
  return false;
}

const mainEl = {
  listeners: {},
  addEventListener(name, fn) { this.listeners[name] = fn; },
  set innerHTML(val) {
    currentHtml = String(val || '');
    domNodes = buildDomFromHtml(currentHtml);
  },
  get innerHTML() { return currentHtml; },
  querySelector(sel) { return domNodes.find((n) => matchSelector(n, sel)) || null; },
  querySelectorAll(sel) { return domNodes.filter((n) => matchSelector(n, sel)); },
};

// Simulated backend state for interactive click tests
const recordedCalls = [];
let simState = {
  settings: {
    revision: 0,
    project: 'C:/nano-video-studio',
    output: 'C:/nano-video-studio/local/nano-mcp/output-A',
    blender: '',
    comfy: 'http://127.0.0.1:8188',
  },
  choices: {
    projects: ['C:/nano-video-studio'],
    outputs: [
      'C:/nano-video-studio/local/nano-mcp/output-A',
      'C:/nano-video-studio/local/nano-mcp/output-B',
    ],
    blenders: ['C:/Program Files/Blender Foundation/Blender 5.2/blender.exe'],
    comfy: ['http://127.0.0.1:8188'],
  },
  groups: [['planning', '分镜与预演'], ['clips', '镜头视频']],
  categories: {
    previs: ['planning', '白模预演', ['白模机位'], ['镜号'], 'assets/storyboards/'],
    key: ['planning', '关键帧', ['镜头锚点'], ['帧位'], 'assets/storyboards/'],
    shot: ['clips', '镜头视频', ['原片候选'], ['镜号'], 'assets/clips/'],
  },
  story_candidates: [],
  written_storyboard: null,
  media: [],
  drafts: [],
  versions: [],
  adopted: {},
  media_reviews: [],
  renders: [],
  file_management: { deliverables: [], published: [], queue: [] },
  studio_config: {
    capabilities: { image_gen: '图像生成', video_gen: '视频生成', previs_3d: '3D 预演' },
    tool_kinds: ['openrouter', 'volcengine_ark', 'comfyui', 'blender', 'ffmpeg', 'custom'],
    preview_types: ['image', 'image_compare', 'video', 'video_compare', 'text', 'audio'],
    storage: { config_file: 'local/nano-mcp/studio-config.json', secrets_file: 'local/nano-mcp/secrets.json' },
    secrets_meta: {
      openrouter_key: { ref: 'openrouter_key', env_var: 'OPENROUTER_API_KEY', configured: false, source: 'none', masked: '', has_stored_file_value: false },
    },
    templates: {
      'blender-camera-reframe': {
        id: 'blender-camera-reframe',
        label: 'Blender · 镜头构图单帧',
        category: 'key',
        description: '相机构图微调',
        view: {
          preview: 'image_compare',
          editable_source: {
            label: '用 Blender 打开原工程精修',
            kind: 'local_app',
            resource_id: 'blender-local',
            source_binding: 'preview_source_blend',
            enabled: false,
          },
          inputs: [
            { key: 'frame', label: '场景帧', type: 'number', default: 276, min: 270, max: 285, step: 1 },
            { key: 'zoom', label: '焦距倍率', type: 'number', default: 1.12, min: 1.0, max: 1.2, step: 0.01 },
          ],
        },
        resource: { capability: 'previs_3d', preferred_tool_id: 'blender-local', model: '', adapter: 'blender_compose_s030', fixed_params: {}, bindings: {} },
      },
      'whitemodel-to-video-api': {
        id: 'whitemodel-to-video-api',
        label: '白模预演转写实视频 (API)',
        category: 'shot',
        description: '云端生成',
        view: {
          preview: 'video',
          inputs: [{ key: 'prompt', label: '运镜描述', type: 'textarea', default: '', required: true }],
        },
        resource: { capability: 'video_gen', preferred_tool_id: 'seedance-ark', model: 'doubao-seedance-2-0-fast-260128', adapter: 'seedance', fixed_params: {}, bindings: {} },
      },
    },
    resolved_templates: [
      { template_id: 'blender-camera-reframe', label: 'Blender · 镜头构图单帧', capability: 'previs_3d', tool_id: 'blender-local', tool_label: '本机 Blender', node_label: '当前控制机', config_ready: false, readiness_label: '配置不完整', blockers: ['未配置本地可执行文件路径'] },
      { template_id: 'whitemodel-to-video-api', label: '白模预演转写实视频 (API)', capability: 'video_gen', tool_id: 'seedance-ark', tool_label: '火山方舟 Seedance', node_label: '云端 API', config_ready: true, readiness_label: '配置就绪', blockers: [] },
    ],
    config: {
      schema: 2,
      revision: 1,
      owner_id: 'local',
      active_profile: 'local-default',
      nodes: {
        cloud: { id: 'cloud', type: 'cloud', label: '云端 API', enabled: true, host: '' },
        local: { id: 'local', type: 'local', label: '当前控制机', enabled: true, host: 'http://127.0.0.1' },
      },
      tools: {
        'blender-local': { id: 'blender-local', label: '本机 Blender', kind: 'blender', transport: 'local_cli', node_id: 'local', enabled: true, capabilities: ['previs_3d'], base_url: '', endpoint: '', executable: '', default_model: '', models: [], credential_ref: null, timeout_s: 70 },
        'seedance-ark': { id: 'seedance-ark', label: '火山方舟 Seedance', kind: 'volcengine_ark', transport: 'api', node_id: 'cloud', enabled: true, capabilities: ['video_gen'], base_url: 'https://ark.cn-beijing.volces.com/api/v3', endpoint: '', executable: '', default_model: 'doubao-seedance-2-0-fast-260128', models: ['doubao-seedance-2-0-fast-260128'], credential_ref: 'ark_key', timeout_s: 300 },
      },
      profiles: {
        'local-default': { label: '本地工具主力', mode: 'local', defaults: { previs_3d: { tool_id: 'blender-local', model: '' } }, workflows: {} },
        'all-api': { label: '全云端 API', mode: 'api', defaults: { video_gen: { tool_id: 'seedance-ark', model: '' } }, workflows: {} },
      },
    },
  },
};

const listeners = {};
const ctx = vm.createContext({
  document: {
    querySelector: (s) => (s === '#main' ? mainEl : mainEl.querySelector(s)),
    getElementById: (id) => (id === 'main' ? mainEl : mainEl.querySelector('#' + id)),
    documentElement: { scrollWidth: 1, scrollHeight: 1 },
  },
  parent: {
    postMessage(msg) {
      if (msg.method === 'ui/initialize') {
        listeners.message({ source: ctx.parent, data: { jsonrpc: '2.0', id: msg.id, result: {} } });
        return;
      }
      if (msg.method === 'tools/call') {
        const { name, arguments: args } = msg.params;
        recordedCalls.push({ name, args: JSON.parse(JSON.stringify(args || {})) });
        let out = {};
        if (name === 'nano_artifact_manage' && args.operation === 'browse') {
          out = simState;
        } else if (name === 'nano_integrations' && args.detect) {
          out = { detected: { blenders: ['C:/Program Files/Blender Foundation/Blender 5.2/blender.exe'], ffmpegs: [], comfy_endpoints: [] }, generated: false };
        } else if (name === 'nano_save_settings') {
          const act = args.action;
          const p = args.payload || {};
          if (act === 'switch_profile') {
            simState.studio_config.config.active_profile = p.profile_id;
            simState.studio_config.config.revision += 1;
          } else if (act === 'delete_profile') {
            delete simState.studio_config.config.profiles[p.profile_id];
            simState.studio_config.config.revision += 1;
          } else if (act === 'save_node') {
            simState.studio_config.config.nodes[p.node_id] = p.node;
            simState.studio_config.config.revision += 1;
          } else if (act === 'save_tool') {
            simState.studio_config.config.tools[p.tool_id] = p.tool;
            simState.studio_config.config.revision += 1;
          } else if (act === 'save_secret') {
            simState.studio_config.secrets_meta[p.ref] = {
              ref: p.ref,
              env_var: 'OPENROUTER_API_KEY',
              configured: true,
              source: 'secrets_file',
              masked: p.value.slice(0, 4) + '***' + p.value.slice(-4),
              has_stored_file_value: true,
            };
          } else if (act === 'save_storage') {
            simState.settings.output = args.output;
            simState.settings.revision += 1;
          } else if (act === 'save_template') {
            simState.studio_config.templates[p.template_id] = { id: p.template_id, ...p.template };
            simState.studio_config.config.revision += 1;
          } else if (act === 'export_template') {
            out = { template_bundle: { schema: 1, kind: 'nano-workflow-template', template: simState.studio_config.templates[p.template_id] } };
          } else if (act === 'import_template') {
            const t = p.template_bundle.template;
            simState.studio_config.templates[t.id] = t;
            simState.studio_config.config.revision += 1;
          }
          if (!Object.keys(out).length) out = { saved: true };
        }
        listeners.message({ source: ctx.parent, data: { jsonrpc: '2.0', id: msg.id, result: { structuredContent: out } } });
      }
    },
  },
  addEventListener(name, fn) { listeners[name] = fn; },
  setTimeout(fn) { return 1; },
  clearTimeout() {},
  ResizeObserver: class { observe() {} },
  URL,
  structuredClone,
});

vm.runInContext(script, ctx);

async function click(dataA) {
  const btn = mainEl.querySelector(`[data-a="${dataA}"]`);
  assert.ok(btn, `Missing button data-a="${dataA}"`);
  await mainEl.onclick({ target: btn });
}

(async () => {
  await ctx.load();
  // 1. Open Settings -> Resources tab
  await click('settings');
  assert.match(currentHtml, /资源池与工作流模板设置/);

  // 2. Switch profile via dropdown & verify captured BEFORE render()
  mainEl.querySelector('#sc-active-profile').value = 'all-api';
  await click('switch-profile');
  const swCall = recordedCalls.find((c) => c.args.action === 'switch_profile');
  assert.equal(swCall.args.payload.profile_id, 'all-api');

  // 3. Delete inactive profile 'local-default' directly from top bar chip
  await click('delete-profile:local-default');
  const delProfCall = recordedCalls.find((c) => c.args.action === 'delete_profile');
  assert.equal(delProfCall.args.payload.profile_id, 'local-default');

  // 4. Add remote node 'gpu-4090'
  mainEl.querySelector('#sn-id').value = 'gpu-4090';
  mainEl.querySelector('#sn-label').value = '4090 渲染站';
  mainEl.querySelector('#sn-host').value = 'http://192.168.1.50';
  await click('save-node');
  const nodeCall = recordedCalls.find((c) => c.args.action === 'save_node');
  assert.equal(nodeCall.args.payload.node_id, 'gpu-4090');
  assert.equal(nodeCall.args.payload.node.host, 'http://192.168.1.50');

  // 5. Auto-detect local tools, click apply-detect, confirm form preserves detected executable, then save_tool!
  await click('detect-local');
  await click('apply-detect:blender:0');
  assert.equal(
    mainEl.querySelector('#st-exec').value,
    'C:/Program Files/Blender Foundation/Blender 5.2/blender.exe'
  );
  await click('save-tool');
  const toolCall = recordedCalls.find((c) => c.args.action === 'save_tool');
  assert.equal(toolCall.args.payload.tool_id, 'blender-local');
  assert.equal(
    toolCall.args.payload.tool.executable,
    'C:/Program Files/Blender Foundation/Blender 5.2/blender.exe'
  );

  // 6. Secrets & Storage tab: save secret + save output directory
  await click('stab:secrets');
  const secretRaw = 'sk-or-ui-live-secret-8899';
  mainEl.querySelector('#sec-val-openrouter_key').value = secretRaw;
  await click('save-secret:openrouter_key');
  const secCall = recordedCalls.find((c) => c.args.action === 'save_secret');
  assert.equal(secCall.args.payload.value, secretRaw);
  assert.match(currentHtml, /sk-o\*\*\*8899/);
  assert.doesNotMatch(currentHtml, /sk-or-ui-live-secret-8899/);

  mainEl.querySelector('#s-output').value = 'C:/nano-video-studio/local/nano-mcp/output-B';
  await click('save-storage');
  const stCall = recordedCalls.find((c) => c.args.action === 'save_storage');
  assert.equal(stCall.args.output, 'C:/nano-video-studio/local/nano-mcp/output-B');

  // 7. Templates tab: edit existing template & verify editable_source is preserved, then export/import with rebind
  await click('stab:templates');
  await click('edit-tpl:blender-camera-reframe');
  mainEl.querySelector('#tp-label').value = 'Blender · 构图单帧 v2';
  await click('save-tpl');
  const tplSaveCall = recordedCalls.find((c) => c.args.action === 'save_template' && c.args.payload.template_id === 'blender-camera-reframe');
  assert.equal(tplSaveCall.args.payload.template.label, 'Blender · 构图单帧 v2');
  assert.equal(tplSaveCall.args.payload.template.view.editable_source?.kind, 'local_app');
  assert.equal(tplSaveCall.args.payload.template.view.editable_source?.resource_id, 'blender-local');
  assert.equal(tplSaveCall.args.payload.template.view.editable_source?.enabled, false);

  await click('export-tpl:whitemodel-to-video-api');
  const exportedJson = mainEl.querySelector('#sc-tpl-export').value;
  assert.match(exportedJson, /nano-workflow-template/);
  mainEl.querySelector('#sc-tpl-rebind').value = 'seedance-ark';
  await click('import-tpl');
  const impTplCall = recordedCalls.find((c) => c.args.action === 'import_template');
  assert.equal(impTplCall.args.payload.rebind_tool_id, 'seedance-ark');

  // 8. Editor View: open template in Make page, verify editable_source placeholder, adjust dynamic parameter, save as new template
  await click('open-tpl:blender-camera-reframe');
  assert.match(currentHtml, /工作流模板入口（View ↔ Resource）/);
  assert.match(currentHtml, /用 Blender 打开原工程精修（预留）/);
  assert.equal(mainEl.querySelector('[data-a="open-editable-source:blender-camera-reframe"]').disabled, true);
  mainEl.querySelector('[data-ed-param="frame"]').value = '280';
  mainEl.querySelector('#ed-save-tpl-id').value = 'my-reframe-280';
  mainEl.querySelector('#ed-save-tpl-label').value = '280帧特写模板';
  await click('save-editor-template');
  const edSaveCall = recordedCalls.find((c) => c.args.action === 'save_template' && c.args.payload.template_id === 'my-reframe-280');
  assert.equal(edSaveCall.args.payload.template_id, 'my-reframe-280');
  assert.equal(edSaveCall.args.payload.template.view.inputs[0].default, 280);

  console.log('PASS stateful DOM click tests: profile switch/delete, node/tool/detect, secret/storage, template export/import/editor-save');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
