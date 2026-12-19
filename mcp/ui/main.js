const B = document.getElementById('body'),
  S = document.getElementById('status');
let db = null,
  busy = false;
let project = '',
  step = 1,
  edit = false,
  delivery = false,
  referenceTab = false,
  draft = '';
async function load() {
  const selected = project;
  const next = selected
    ? await tool('studio_project_get', { project: selected })
    : await tool('studio_project_list');
  if (selected) registry = await tool('studio_service_list').catch(() => null);
  if (selected === project) {
    db = next;
    draw();
  }
}
let registry,
  terminalFilter = '';
const editableTypes = () => db?.types?.editableTypes || {};
const artifactTypes = () => db?.types?.artifactTypes || {};
function draw() {
  B.replaceChildren();
  const h = add(B, 'header');
  add(h, 'strong', '◈  Studio');
  click(h, '设置', () => {
    terminalFilter = '';
    return managePage('服务');
  });
  if (!project) return home();
  click(h, '← 切换项目', () => {
    project = '';
    return load();
  });
  add(B, 'h1', project);
  add(B, 'p', db.description, 'muted');
  add(B, 'small', db.pipeline + ' · ' + db.directory, 'muted');
  const bar = add(B, 'nav');
  click(
    bar,
    '工作台',
    () => {
      delivery = false;
      draw();
    },
    !delivery,
  );
  click(
    bar,
    '查阅',
    () => {
      delivery = true;
      draw();
    },
    delivery,
  );
  if (!delivery) {
    add(bar, 'span', '　');
    click(
      bar,
      '浏览',
      () => {
        edit = false;
        draw();
      },
      !edit,
    );
    click(
      bar,
      '编辑',
      () => {
        edit = true;
        draw();
      },
      edit,
    );
  }
  if (delivery) {
    click(bar, '参考', () => { referenceTab = true; draw(); }, referenceTab);
    click(bar, '产物', () => { referenceTab = false; draw(); }, !referenceTab);
  }
  click(bar, '刷新数据', load);
  if (delivery) return referenceTab ? referenceGallery() : assets();
  const grid = add(B, 'div', null, 'grid'),
    rail = add(grid, 'aside'),
    content = add(grid, 'div');
  db.checkpoints.forEach(({ title }, i) => {
    const n = String(i + 1);
    const rows = db.tasks.filter((t) => t.step == n);
    const b = click(
      rail,
      n.padStart(2, '0') + '  ' + title,
      () => {
        step = +n;
        draft = '';
        draw();
      },
      step == n,
    );
    add(b, 'small', rows[0]?.state || '未开始');
  });
  const node = db.checkpoints[step - 1];
  const {
    title,
    goal,
    inputs: input,
    tools,
    checks: proof,
    exports: outputIds,
    scope: scopeMode,
  } = node;
  const n = String(step);
  const rows = db.tasks.filter((t) => t.step === step);
  const p = add(content, 'section');
  add(p, 'small', (edit ? 'EDITOR' : 'CHECKPOINT') + '  /  ' + n.padStart(2, '0'), 'accent');
  add(p, 'h1', title);
  add(p, 'p', goal, 'accent');
  if (scopeMode === 'table')
    for (const a of db.adoptedSources || []) if (!a.kind || a.kind === 'text') adoptedCard(p, a);
  add(p, 'h3', '上游输入');
  add(p, 'p', input);
  if (!scopeMode) refs(p, db.inputs[step - 1]);
  add(p, 'h3', '可编辑源与 Editor 视图');

  renderEditableSection(p, node, rows);
  add(p, 'h3', '返工说明');
  add(p, 'p', tools.join('、'));
  add(p, 'h3', '验收标准与验证方式');
  add(p, 'p', proof.join('、'));
  add(p, 'h3', '通过后发布（强类型契约）');
  const aTypes = artifactTypes();
  const exportList = add(p, 'div', null, 'row');
  for (const aid of outputIds) {
    const def = aTypes[aid];
    add(
      exportList,
      'span',
      def
        ? def.label + ' · ' + aid + ' [' + def.shape + ' → ' + (def.artifactView || '文件') + ']'
        : aid,
      'badge',
    );
  }

  renderTasks(content, rows, scopeMode, outputIds);
}
window.addEventListener('message', (e) => {
  if (e.source !== parent || e.data?.method !== 'ui/notifications/tool-input') return;
  const target = e.data.params?.arguments?.project;
  if (typeof target === 'string' && target && target !== project) {
    project = target;
    step = 1;
    referenceTab = edit = delivery = false;
    draft = '';
    load().catch((e) => {
      S.textContent = e.message;
    });
  }
});
rpc('ui/initialize', {
  appInfo: { name: 'Studio', version: '0.1.0' },
  appCapabilities: {},
  protocolVersion: '2026-01-26',
})
  .then(async () => {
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
