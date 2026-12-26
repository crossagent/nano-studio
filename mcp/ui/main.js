const B = document.getElementById('body'),
  S = document.getElementById('status');
let db = null, busy = false, navigation = 0;
let project = '', page = 'progress', detail = null;
let progressKey = '';
const editableTypes = () => db?.types?.editableTypes || {};
const artifactTypes = () => db?.types?.artifactTypes || {};
const previewTypes = () => db?.types?.previewTypes || {};

async function openReviewTask(row) {
  const request = ++navigation;
  const next = await tool('studio_project_get', {project: row.project});
  if (request !== navigation) return;
  project = row.project; progressKey = ''; page = 'tasks'; detail = {id: row.id, fromReview: true};
  db = next; draw();
}

async function showReview() {
  const request = ++navigation;
  resetCardPreviewQueue();
  S.textContent = '正在加载审核列表…';
  const next = await tool('studio_review_list');
  if (request !== navigation) return;
  S.textContent = ''; project = ''; page = 'review'; detail = null; db = next; draw();
}

function selectProject(name) {
  project = name;
  progressKey = '';
  page = 'progress';
  detail = null;
  return load();
}
async function load() {
  const request = ++navigation;
  if (page === "review" && !project) return showReview();
  const selected = project;
  const next = selected
    ? await tool('studio_project_get', { project: selected })
    : await tool('studio_project_list');
  if (request === navigation) {
    db = next;
    draw();
  }
}
function showPage(next) {
  page = next;
  detail = null;
  draw();
}
function draw() {
  resetCardPreviewQueue();
  B.replaceChildren();
  const h = add(B, 'header', undefined, 'studio-bar');
  if (!project) {
    add(h, 'strong', 'Nano Studio');
    const homeNav = add(h, 'nav', undefined, 'row studio-controls');
    homeNav.setAttribute('aria-label', '全局导航');
    click(homeNav, '项目列表', () => selectProject(''), page !== 'review');
    click(homeNav, '全局审核', showReview, page === 'review');
    return page === 'review' ? renderReviewQueue() : home();
  }
  const left = add(h, 'div', undefined, 'studio-project');
  click(left, '切换项目', () => selectProject(''));
  add(left, 'strong', project);
  add(left, 'small', 'Plan r'+(db.planRevision||1), 'muted');
  click(left, '全局审核', showReview);
  const nav = add(h, 'nav', undefined, 'studio-tabs');
  nav.setAttribute('aria-label', '项目导航');
  for (const [id, label] of [['references','参考'], ['progress','进度'], ['tasks','任务'], ['artifacts','产物']]) {
    const current = page === id;
    const b = click(nav, label, () => showPage(id), current);
    if (current) b.setAttribute('aria-current', 'page');
  }
  const right = add(h, 'div', undefined, 'row studio-controls');
  click(right, '刷新', load);
  click(right, '交付标准', () => showPage('standards'), page === 'standards');
  if (page === 'standards') return renderPipeline('template');
  if (page === 'progress') return renderPipeline('progress');
  if (page === 'references') return detail ? renderReferenceView(detail) : renderReferenceCollection();
  if (page === 'artifacts') return detail ? renderArtifactView(detail) : renderArtifactCollection();
  if (detail?.preview) return renderPreviewView(detail);
  if (detail) return renderEditorView(detail);
  return renderTaskCollection();
}
window.addEventListener('message', (e) => {
  if (e.source !== parent || e.data?.method !== 'ui/notifications/tool-input') return;
  const args = e.data.params?.arguments;
  if (args?.credential_form) {
    if (args.project) return;
    showCredentials(args.credential_form).catch((err) => { S.textContent = err.message; });
    return;
  }
  const target = args?.project;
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
    if (!navigation) await load();
    new ResizeObserver(() => {
      const height = Math.ceil(B.getBoundingClientRect().height + S.offsetHeight);
      send({ method: 'ui/notifications/size-changed', params: { height } });
    }).observe(B);
  })
  .catch((e) => {
    S.textContent = e.message;
  });
