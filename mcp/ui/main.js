const B = document.getElementById('body'),
  S = document.getElementById('status');
let db = null,
  busy = false;
let project = '',
  step = 1,
  edit = false,
  delivery = false,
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
    '交付结果',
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
  click(bar, '刷新数据', load);
  if (db.library) {
    const library = add(B, 'details');
    add(library, 'summary', '项目文件 · 未核验');
    add(library, 'p', '每个目录最多展示 30 项。原有文件不会自动发布。');
    for (const [dir, files] of Object.entries(db.library)) {
      const folder = add(library, 'details');
      add(folder, 'summary', dir);
      for (const file of files.slice(0, 30)) add(folder, 'div', file, 'muted');
    }
  }
  const entries = Object.entries(db.sources || {}).filter(([, files]) => files.length);
  if (entries.length) {
    const files = add(B, 'section');
    const list = add(files, 'details');
    list.open = step === 1 && !delivery;
    add(
      list,
      'summary',
      '项目源文件 · ' + entries.flatMap(([, paths]) => paths).length + ' 个已关联文件（未发布）',
    );
    add(list, 'p', '文件位于 ' + db.directory + '/。选择关卡查看对应工具和验收标准。', 'muted');
    for (const [n, paths] of entries) {
      const row = add(list, 'article');
      click(row, '第 ' + n + ' 关 · ' + db.checkpoints[n - 1].title + ' →', () => {
        if (step !== +n) draft = '';
        step = +n;
        delivery = false;
        draw();
      });
      for (const path of paths) {
        const item = add(row, 'details');
        add(item, 'summary', path.split('/').pop());
        add(item, 'code', db.directory + '/' + path);
      }
    }
    if (delivery && !db.tasks.some((t) => t.published)) list.open = true;
  }
  if (delivery) return assets();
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
    add(b, 'small', rows[0]?.state || (db.sources?.[n]?.length ? '已有源文件 · 待核验' : '未开始'));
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
  if (db.sources?.[n]?.length) {
    add(p, 'h3', '已有源文件 · 尚未发布');
    for (const path of db.sources[n]) add(p, 'div', db.directory + '/' + path, 'muted');
  }
  add(p, 'h3', '上游输入');
  add(p, 'p', input);
  if (!scopeMode) refs(p, db.inputs[step - 1]);
  add(p, 'h3', '可编辑源与 Editor 视图');

  renderEditableSection(p, node, rows, db.sources?.[n] || []);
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
    edit = delivery = false;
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
