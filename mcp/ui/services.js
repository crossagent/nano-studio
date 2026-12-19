let slotRegistryRequest;
function renderServiceSlotRow(container, slotKey, slotTitle) {
  if (registry) return renderBoundServiceSlot(container, slotKey, slotTitle);
  const mount = add(container, 'div');
  add(mount, 'p', '正在读取服务槽配置…', 'muted');
  if (!slotRegistryRequest)
    slotRegistryRequest = tool('studio_service_list', {}, { timeoutMs: 8000 })
      .finally(() => { slotRegistryRequest = null; });
  slotRegistryRequest.then(result => {
    if (!mount.isConnected) return;
    if (!registry) registry = result;
    mount.replaceChildren();
    renderBoundServiceSlot(mount, slotKey, slotTitle);
  }).catch(() => {
    if (mount.isConnected) {
      mount.replaceChildren();
      add(mount, 'p', '服务槽配置暂不可用，可继续人工制作或刷新重试。', 'muted');
    }
  });
}
function renderBoundServiceSlot(container, slotKey, slotTitle) {
  const row = add(container, 'article');
  const key = registry?.bindings?.[slotKey];
  const unit = key ? registry?.services?.[key] : null;
  const head = add(row, 'header');
  add(head, 'strong', slotTitle);
  const state = !unit
    ? '未绑定 · 人工制作'
    : !unit.enabled
      ? '已停用'
      : !unit.bound
        ? '未接入执行器'
        : '已绑定';
  add(head, 'small', state, unit?.enabled && unit?.bound ? 'accent' : 'muted');
  add(row, 'code', slotKey);
  if (unit) {
    add(row, 'b', unit.name + ' · ' + unit.capability);
    const termName = registry?.terminals?.[unit.terminal]?.name || unit.terminal;
    add(row, 'div', '执行终端 · ' + termName + ' / ' + unit.protocol + ' / ' + unit.operation, 'muted');
    if (unit.bound && unit.enabled) {
      const probeOut = add(row, 'p', undefined, 'accent');
      click(row, '检查服务连接', async () => {
        const r = await tool('studio_service_dispatch', { key, inputs: {}, probe: true });
        probeOut.textContent =
          r.version || r.tools?.join(' · ') || (r.connected ? '已连接' : '当前离线');
      });
    }
  }
  if (!registry?.services) return;
  const actions = add(row, 'div', null, 'row');
  actions.style.marginTop = '10px';
  const select = add(actions, 'select');
  select.setAttribute('aria-label', slotTitle + ' 修改服务');
  add(select, 'option', '不绑定').value = 'unbound';
  for (const [sid, s] of Object.entries(registry.services)) {
    const termName = registry.terminals?.[s.terminal]?.name || s.terminal;
    const opt = add(select, 'option', s.name + ' · ' + termName);
    opt.value = sid;
    opt.disabled = !s.enabled;
  }
  select.value = key || 'unbound';
  click(actions, '保存绑定', async () => {
    registry = await tool('studio_service_bind', { slot: slotKey, service_key: select.value });
    draw();
  });
  add(actions, 'small', '同一流程的项目共用该绑定');
}
async function managePage(page, action = 'list', key = '', data = {}) {
  registry =
    action === 'list'
      ? await tool('studio_service_list')
      : await tool('studio_service_manage', { action, key, data });
  showServices(page);
}
function showServices(page) {
  resetCardPreviewQueue();
  B.replaceChildren();
  const h = add(B, 'header');
  click(h, '← 返回' + (project ? '工作台' : '项目列表'), load);
  const nav = add(h, 'nav');
  for (const name of ['服务', '终端', '凭证']) click(nav, name, () => managePage(name), page === name);
  const settings = page === '终端',
    cred = page === '凭证';
  const { terminals, services, credentials } = registry;
  const items = settings ? terminals : cred ? credentials : services;
  const kind = settings ? 'terminal' : cred ? 'credential' : 'service';
  const noun = settings ? '远端终端' : cred ? '凭证引用' : '服务';
  add(B, 'h1', '设置 · ' + page);
  add(
    B,
    'p',
    cred
      ? '只保存环境变量名，密钥留在执行终端。凭证仅供同一终端的服务引用。'
      : settings
        ? '本机指运行 Studio 的电脑。远端终端用于归属服务，连接需要独立的执行适配器。'
        : '每个服务归属一个终端，并定义调度能力、接口操作和输入 Schema。',
    'muted',
  );
  const bar = add(B, 'nav');
  if (!settings) {
    if (!terminals[terminalFilter]) terminalFilter = '';
    for (const [id, t] of Object.entries({ '': { name: '全部终端' }, ...terminals }))
      click(
        bar,
        t.name,
        () => {
          terminalFilter = id;
          showServices(page);
        },
        terminalFilter === id,
      );
  }
  const form = add(B, 'section');
  form.hidden = true;
  function editor(id = '', value = {}) {
    form.replaceChildren();
    form.hidden = false;
    add(form, 'h2', (id ? '编辑' : '新增') + noun);
    const fields = {};
    function field(k, title, options) {
      const label = add(form, 'label', title);
      label.style.display = 'block';
      const input = (fields[k] = add(label, options ? 'select' : k === 'schema' ? 'textarea' : 'input'));
      input.style.cssText =
        'display:block;width:100%;margin:4px 0 12px;padding:8px;background:#10151d;color:inherit';
      if (options) for (const [v, text] of Object.entries(options)) add(input, 'option', text).value = v;
      if (k === 'schema') {
        input.rows = 7;
        input.value = JSON.stringify(
          value.schema || { type: 'object', properties: {}, additionalProperties: false },
          null,
          2,
        );
      } else if (k === 'key') {
        input.value = id;
        input.disabled = !!id;
      } else
        input.value =
          value[k] ??
          (k === 'terminal' ? terminalFilter || 'home' : options ? Object.keys(options)[0] : '');
    }
    field('key', '唯一标识 · 小写英文开头');
    field('name', settings ? '终端名称或主机名' : '服务名称');
    if (!settings) {
      field(
        'terminal',
        '运行终端',
        Object.fromEntries(Object.entries(terminals).map(([k, t]) => [k, t.name])),
      );
      if (cred) field('ref', '环境变量名 · 例如 STUDIO_API_KEY，请勿填写密钥值');
      else {
        field('credential', '凭证', { '': '无需凭证' });
        function options() {
          const list = fields.credential;
          list.replaceChildren();
          add(list, 'option', '无需凭证').value = '';
          for (const [k, c] of Object.entries(credentials))
            if (c.terminal === fields.terminal.value) add(list, 'option', c.name).value = k;
          list.value =
            credentials[value.credential]?.terminal === fields.terminal.value ? value.credential : '';
        }
        fields.terminal.onchange = options;
        options();
        field('protocol', '接口', { API: 'API', MCP: 'MCP', CLI: 'CLI' });
        field('capability', '调度能力');
        field('operation', '操作名称 · 请勿填入密钥');
        field('schema', '输入 JSON Schema');
        add(form, 'p', '保存后仅创建服务定义，尚未绑定的操作不会执行。', 'muted');
      }
    }
    click(
      form,
      '保存',
      async () => {
        const data = Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, v.value.trim()]));
        const key = data.key;
        delete data.key;
        if (!id && Object.hasOwn(items, key)) throw Error('标识已存在');
        if (!settings) {
          if (!cred)
            try {
              data.schema = JSON.parse(data.schema);
            } catch {
              throw Error('请检查 Schema 的 JSON 格式');
            }
          terminalFilter = data.terminal;
        }
        await managePage(page, kind, key, data);
      },
      false,
      'primary',
    );
    click(form, '取消', () => (form.hidden = true));
    form.scrollIntoView({ block: 'nearest' });
  }
  click(bar, '＋ 新增' + noun, () => editor(), false, 'primary');
  let count = 0;
  for (const [id, v] of Object.entries(items)) {
    if (!settings && terminalFilter && terminalFilter !== v.terminal) continue;
    count++;
    const card = add(B, 'section'),
      head = add(card, 'header');
    add(head, 'h2', v.name);
    add(
      head,
      'small',
      settings ? v.kind : (cred ? '环境变量' : v.protocol) + ' · ' + terminals[v.terminal].name,
      'accent',
    );
    add(card, 'code', id);
    if (settings) {
      const names = Object.values(services)
        .filter((s) => s.terminal === id)
        .map((s) => s.name);
      add(card, 'p', names.join(' · ') || '暂无服务');
      click(card, '查看服务（' + names.length + '）', () => {
        terminalFilter = id;
        showServices('服务');
      });
    } else if (cred) {
      add(card, 'p', v.ref);
      add(
        card,
        'p',
        '关联服务 · ' +
          (Object.values(services)
            .filter((s) => s.credential === id)
            .map((s) => s.name)
            .join('、') || '无'),
        'muted',
      );
    } else {
      if (v.credential) add(card, 'p', '凭证 · ' + credentials[v.credential].name);
      for (const [slot, k] of Object.entries(registry.bindings || {})) {
        const info = registry.slots?.[slot];
        if (k === id)
          add(
            card,
            'p',
            info ? slot.split('/')[0] + ' · ' + info.checkpoint + ' → ' + info.title : slot,
            'accent',
          );
      }
      add(card, 'p', v.capability + ' · ' + v.operation);
      add(card, 'b', !v.enabled ? '已停用' : !v.bound ? '未接入执行器' : '已接入执行器');
      const d = add(card, 'details');
      add(d, 'summary', '输入 Schema');
      add(d, 'pre', JSON.stringify(v.schema, null, 2)).style.whiteSpace = 'pre-wrap';
      const result = add(card, 'p', undefined, 'accent');
      if (v.bound)
        click(card, '检查连接 / 探测', async () => {
          const r = await tool('studio_service_dispatch', { key: id, inputs: {}, probe: true });
          result.textContent =
            r.version || r.tools?.join(' · ') || (r.connected ? '已连接' : '当前离线');
        }).disabled = !v.enabled;
      click(card, v.enabled ? '停用' : '启用', () =>
        managePage(page, v.enabled ? 'disable' : 'enable', id),
      );
    }
    if (settings ? id !== 'home' : !v.bound) {
      click(card, '编辑定义', () => editor(id, v));
      const remove = click(card, '移除', () => {
        remove.hidden = true;
        confirm.hidden = false;
      });
      const confirm = click(card, '确认移除定义', () => managePage(page, 'remove_' + kind, id));
      confirm.hidden = true;
    }
  }
  if (!count) add(B, 'section', '暂无' + noun + '。');
}
