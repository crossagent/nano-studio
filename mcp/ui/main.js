const B = document.getElementById('body'),
  S = document.getElementById('status');
let db = null, busy = false;
let project = '', step = 1, page = 'tasks', detail = null, draft = '';
let registry, endpointFilter = '';
const editableTypes = () => db?.types?.editableTypes || {};
const artifactTypes = () => db?.types?.artifactTypes || {};
const previewTypes = () => db?.types?.previewTypes || {};

function selectProject(name) {
  project = name;
  page = 'tasks';
  detail = null;
  step = 1;
  draft = '';
  return load();
}
async function load() {
  const selected = project;
  const next = selected
    ? await tool('studio_project_get', { project: selected })
    : await tool('studio_project_list');
  if (selected === project) {
    db = next;
    registry = null;
    draw();
  }
}
function showPage(next) {
  page = next;
  detail = null;
  draft = '';
  draw();
}
function draw() {
  resetCardPreviewQueue();
  B.replaceChildren();
  const h = add(B, 'header', undefined, 'studio-bar');
  if (!project) {
    add(h, 'strong', 'Nano Studio');
    click(h, '设置', () => { endpointFilter = ''; return managePage('服务'); });
    return home();
  }
  const left = add(h, 'div', undefined, 'studio-project');
  click(left, '切换项目', () => selectProject(''));
  add(left, 'strong', project);
  const nav = add(h, 'nav', undefined, 'studio-tabs');
  nav.setAttribute('aria-label', '项目导航');
  for (const [id, label] of [['references','参考'], ['pipeline','流程'], ['tasks','任务'], ['artifacts','产物']]) {
    const current = page === id;
    const b = click(nav, label, () => showPage(id), current);
    if (current) b.setAttribute('aria-current', 'page');
  }
  const right = add(h, 'div', undefined, 'row studio-controls');
  click(right, '刷新', load);
  click(right, '设置', () => { endpointFilter = ''; return managePage('制作服务'); });
  if (page === 'pipeline') return renderPipeline();
  if (page === 'references') return detail ? renderReferenceView(detail) : renderReferenceCollection();
  if (page === 'artifacts') return detail ? renderArtifactView(detail) : renderArtifactCollection();
  if (detail?.create) return renderTaskCreateForm();
  if (detail?.preview) return renderPreviewView(detail);
  if (detail) return renderEditorView(detail);
  return renderTaskCollection();
}
window.addEventListener('message', (e) => {
  if (e.source !== parent || e.data?.method !== 'ui/notifications/tool-input') return;
  const target = e.data.params?.arguments?.project;
  if (typeof target === 'string' && target && target !== project)
    selectProject(target).catch((e) => { S.textContent = e.message; });
});
rpc('ui/initialize', {
  appInfo: { name: 'Nano Studio', version: '0.1.0' },
  appCapabilities: {},
  protocolVersion: '2026-01-26',
})
  .then(async (result) => {
    hostCapabilities = result?.hostCapabilities || {};
    send({ method: 'ui/notifications/initialized', params: {} });
    await load();
    new ResizeObserver(() => {
      const height = Math.ceil(B.getBoundingClientRect().height + S.offsetHeight);
      send({ method: 'ui/notifications/size-changed', params: { height } });
    }).observe(B);
  })
  .catch((e) => {
    S.textContent = e.message;
  });
