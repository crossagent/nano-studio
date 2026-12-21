let slotRegistryRequest;
function renderServiceSlotRow(container, slotKey, slotTitle) {
  if (registry?.project === project) return renderBoundServiceSlot(container, slotKey, slotTitle);
  const mount = add(container, 'div');
  add(mount, 'p', '正在读取服务槽配置…', 'muted');
  if (slotRegistryRequest?.project !== project) {
    const pending = { project, request: tool('studio_service_list', { project }, { timeoutMs: 8000 }) };
    slotRegistryRequest = pending;
    pending.request.then(clear, clear);
    function clear() { if (slotRegistryRequest === pending) slotRegistryRequest = null; }
  }
  slotRegistryRequest.request.then(result => {
    if (!mount.isConnected || result.project !== project) return;
    registry = result;
    mount.replaceChildren();
    renderBoundServiceSlot(mount, slotKey, slotTitle);
  }).catch(() => {
    if (mount.isConnected) {
      mount.replaceChildren();
      add(mount, 'p', '服务槽配置暂不可用，可继续人工制作或刷新重试。', 'muted');
    }
  });
}
function renderBoundServiceSlot(container, slotKey, slotTitle, settings = false) {
  const row = add(container, 'article');
  const preview = registry?.slots?.[slotKey]?.kind === 'preview';
  const key = registry?.bindings?.[slotKey];
  const unit = key ? registry?.services?.[key] : null;
  const head = add(row, 'header');
  add(head, 'strong', slotTitle);
  const choices = registry.slots?.[slotKey]?.choices || [];
  const state = !unit
    ? key ? '服务不存在' : (preview ? '未绑定 · 预览不可用' : '未绑定 · 人工制作')
    : choices.includes(key) ? '已绑定'
    : !unit.enabled
      ? '已停用'
      : !unit.bound
        ? '未接入执行器'
        : '能力不匹配';
  add(head, 'small', state, choices.includes(key) ? 'accent' : 'muted');
  add(row, 'code', slotKey);
  if (unit) {
    add(row, 'b', unit.name + ' · ' + unit.capability);
    const endpointName = registry?.endpoints?.[unit.endpoint]?.name || unit.endpoint;
    if (unit.provider === 'agent') add(row, 'div', '外部 Agent · 项目绑定', 'muted');
    else add(row, 'div', '接入点 · ' + endpointName + ' / ' + unit.operation, 'muted');
    if (!preview && choices.includes(key) && unit.provider !== 'agent') {
      const probeOut = add(row, 'p', undefined, 'accent');
      click(row, '检查服务连接', async () => {
        const r = await tool('studio_service_dispatch', { project, key: slotKey, inputs: {}, probe: true });
        probeOut.textContent =
          r.version || r.tools?.join(' · ') || (r.connected ? '已连接' : '当前离线');
      });
    }
  }
  if (!settings) {
    click(row, '项目服务设置', () => managePage('制作服务'));
    return;
  }
  const actions = add(row, 'div', null, 'row');
  actions.style.marginTop = '10px';
  const select = add(actions, 'select');
  select.setAttribute('aria-label', slotTitle + ' 修改服务');
  add(select, 'option', '不绑定').value = 'unbound';
  if (key && !choices.includes(key)) {
    const stale = add(select, 'option', key + ' · 不可用');
    stale.value = key;
    stale.disabled = true;
  }
  for (const sid of choices) {
    const s = registry.services[sid];
    const endpointName = registry.endpoints?.[s.endpoint]?.name || s.endpoint;
    const opt = add(select, 'option', s.name + ' · ' + (s.provider === 'agent' ? '外部 Agent' : endpointName));
    opt.value = sid;
    opt.disabled = !s.enabled;
  }
  select.value = key || 'unbound';
  click(actions, '保存绑定', async () => {
    const result = await tool('studio_service_bind', { project, slot: slotKey, service_key: select.value });
    if (result.project !== project) return;
    registry = result;
    showServices('制作服务');
    S.textContent = slotTitle + ' 已保存';
  });
  if (!choices.length) add(actions, 'small', '暂无匹配的可用服务');
}
async function managePage(page, action = 'list', key = '', data = {}) {
  const selected = project;
  const result =
    action === 'list'
      ? await tool('studio_service_list', page === '制作服务' ? { project } : {})
      : await tool('studio_service_manage', { action, key, data });
  if (selected !== project) return;
  registry = result;
  showServices(page);
}
function showServices(page) {
  resetCardPreviewQueue();
  B.replaceChildren();
  const h = add(B, 'header');
  click(h, '← 返回' + (project ? '工作台' : '项目列表'), load);
  const nav = add(h, 'nav');
  if (project) click(nav, '制作服务', () => managePage('制作服务'), page === '制作服务');
  for (const name of ['接入点', '服务', '凭证', '账户']) click(nav, name, () => managePage(name), page === name);
  if (page === '制作服务') {
    add(B, 'h1', project + ' · 制作服务');
    add(B, 'p', '绑定只对当前项目生效。所有资产共用所选服务，离线时不会自动切换。', 'muted');
    for (const [slot, info] of Object.entries(registry.slots))
      renderBoundServiceSlot(B, slot, info.title, true);
    for (const slot of Object.keys(registry.bindings))
      if (!Object.hasOwn(registry.slots, slot)) renderBoundServiceSlot(B, slot, '已移除工具', true);
    return;
  }
  const { endpoints, services, credentials, account } = registry;
  add(B, 'h1', '全局设置 · ' + page);
  if (page === '账户') {
    add(B, 'h2', account.name + ' · ' + account.id);
    add(B, 'p', '单管理员模式。所有获准访问 Nano Studio 的客户端共享管理员权限。');
    return;
  }
  const settings = page === '接入点', cred = page === '凭证', service = page === '服务';
  const items = settings ? endpoints : cred ? credentials : services;
  const kind = settings ? 'endpoint' : cred ? 'credential' : 'service';
  const transports = {api:'HTTP API', cli:'CLI', mcp_stdio:'MCP Stdio', mcp_http:'MCP HTTP', agent:'外部 Agent'};
  const labels = {...transports, mcp:'MCP', env:'环境变量', dpapi:'Windows 加密'};
  add(B, 'p', cred
    ? '先登记名称和来源，再用凭证卡片上的专用表单录入 API Key。不要把密钥填进名称或地址。'
    : settings ? '一个接入点可供多个服务共用。只在接入点配置连接方式和默认凭证。'
    : '服务按接入点分组。项目通过工具 ID 绑定服务，未接入执行器的定义不能直接调用。', 'muted');
  const bar = add(B, 'nav');
  if (service) {
    if (!endpoints[endpointFilter]) endpointFilter = '';
    for (const [id, t] of Object.entries({ '': { name: '全部接入点' }, ...endpoints }))
      click(bar, t.name, () => { endpointFilter = id; showServices(page); }, endpointFilter === id);
  }
  const form = add(B, 'section');
  form.hidden = true;
  function editor(id = '', value = {}) {
    form.replaceChildren();
    form.hidden = false;
    add(form, 'h2', (id ? '编辑' : '新增') + page);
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
          (options ? Object.keys(options)[0] : '');
    }
    field('key', '唯一标识 · 小写英文开头');
    field('name', page + '名称');
    const choices = (entries) => Object.fromEntries(Object.entries(entries).map(([k,v]) => [k,v.name]));
    if (cred) {
      field('kind', '保存方式', {dpapi:labels.dpapi, env:labels.env});
      field('ref', '环境变量名（仅填写变量名）');
      fields.kind.onchange = () => fields.ref.parentElement.hidden = fields.kind.value !== 'env';
      fields.kind.onchange();
      if (id) add(form, 'p', '修改保存方式或变量名会清除旧凭证的授权和密文。', 'muted');
    } else if (settings) {
      field('kind', '接入方式', transports);
      field('address', 'Base URL、MCP 地址或本机程序路径（不含密钥）');
      field('credential', '默认凭证', {'':'无需凭证', ...choices(credentials)});
      fields.kind.onchange = () => {
        for (const k of ['address','credential']) fields[k].parentElement.hidden = fields.kind.value === 'agent';
      };
      fields.kind.onchange();
      add(form, 'p', '支持 HTTPS Bearer + JSON POST。新增 CLI、MCP 等定义需另接执行适配器。', 'muted');
    } else {
      const available = Object.fromEntries(Object.entries(endpoints).filter(([,ep]) => !ep.adapter));
      field('endpoint', '接入点', choices(available));
      if (!id) fields.endpoint.value = available[endpointFilter] ? endpointFilter : Object.keys(available)[0] || '';
      field('capability', '工具 ID · 与项目制作服务中的 ID 一致');
      field('operation', '操作名称 · 例如 POST /chat/completions');
      field('model', '模型 ID（可选）');
      field('credential', '凭证', {'':'继承接入点', ...choices(credentials)});
      field('schema', '输入 JSON Schema');
      fields.endpoint.onchange = () => {
        const agent = endpoints[fields.endpoint.value]?.kind === 'agent';
        for (const k of ['operation','schema','credential','model']) fields[k].parentElement.hidden = agent;
        if (agent && !fields.capability.value) fields.capability.value = '*';
      };
      fields.endpoint.onchange();
      add(form, 'p', '外部 Agent 支持多个工具 ID，用英文逗号分隔。* 表示所有工具。', 'muted');
    }
    click(
      form,
      '保存',
      async () => {
        const data = Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, v.value.trim()]));
        const key = data.key;
        delete data.key;
        if (!id && Object.hasOwn(items, key)) throw Error('标识已存在');
        if (cred && data.kind === 'dpapi') data.ref = '';
        if (settings && data.kind === 'agent') data.address = data.credential = '';
        if (service) {
          if (!data.endpoint) throw Error('请先创建可用的接入点');
          if (endpoints[data.endpoint].kind === 'agent') delete data.schema;
          else try { data.schema = JSON.parse(data.schema); }
          catch { throw Error('请检查 Schema 的 JSON 格式'); }
          endpointFilter = data.endpoint;
        }
        await managePage(page, kind, key, data);
      },
      false,
      'primary',
    );
    click(form, '取消', () => (form.hidden = true));
    form.scrollIntoView({ block: 'nearest' });
  }
  if (service && !Object.values(endpoints).some(ep => !ep.adapter))
    click(bar, '先添加接入点', () => showServices('接入点'), false, 'primary');
  else click(bar, '＋ 新增' + page, () => editor(), false, 'primary');
  let count = 0;
  for (const [id, v] of Object.entries(items)) {
    if (service && endpointFilter && endpointFilter !== v.endpoint) continue;
    count++;
    const card = add(B, 'section'),
      head = add(card, 'header');
    add(head, 'h2', v.name);
    const ep = service ? endpoints[v.endpoint] : null;
    add(head, 'small', service ? ep.name + ' · ' + labels[ep.kind] : labels[v.kind], 'accent');
    add(card, 'code', id);
    if (settings) {
      add(card, 'p', v.address || (v.adapter ? '内置适配器 · ' + v.adapter : v.kind === 'agent' ? '外部调度' : '尚未配置地址'));
      if (v.credential) add(card, 'p', '默认凭证 · ' + credentials[v.credential].name);
      const names = Object.values(services).filter(s => s.endpoint === id).map(s => s.name);
      add(card, 'p', names.join(' · ') || '暂无服务');
      click(card, '查看服务（' + names.length + '）', () => {
        endpointFilter = id;
        showServices('服务');
      });
    } else if (cred) {
      add(card, 'p', (v.ref ? v.ref + ' · ' : '') + (v.configured ? '已配置' : '待配置') + ' · ' + account.name);
      if (v.address) add(card, 'p', '授权地址 · ' + v.address);
      if (v.kind === 'dpapi') credentialEntry(card, id, v, endpoints);
      const local = add(card, 'details');
      add(local, 'summary', v.kind === 'dpapi' ? '也可以在本机录入' : '在本机授权环境变量');
      add(local, 'p', '在本机 PowerShell 中执行以下命令，将示例地址换成实际 Base URL。', 'muted');
      add(local, 'code', '.venv/Scripts/python.exe mcp/credential.py ' + id + ' https://example.com/v1');
      const names = Object.values(services).filter(s => s.effectiveCredential === id).map(s => s.name);
      add(card, 'p', '关联服务 · ' + (names.join('、') || '无'), 'muted');
    } else {
      if (v.effectiveCredential) add(card, 'p', (v.credential ? '指定凭证' : '继承凭证') + ' · ' + credentials[v.effectiveCredential].name);
      if (!v.bound && ep.kind === 'api' && !ep.adapter) {
        const c = credentials[v.effectiveCredential];
        add(card, 'p', !ep.address ? '请先在接入点配置地址' : !c?.configured ? '请先配置并授权凭证'
          : c.address !== ep.address ? '凭证授权地址与接入点不一致' : '仅支持 POST /路径 格式的操作', 'muted');
      }
      if (v.model) add(card, 'p', '模型 · ' + v.model);
      add(card, 'p', v.capability + ' · ' + v.operation);
      add(card, 'b', !v.enabled ? '已停用' : v.provider === 'agent' ? '外部 Agent · 可绑定' : !v.bound ? '未接入执行器' : '已接入执行器');
      if (v.provider !== 'agent') {
        const d = add(card, 'details');
        add(d, 'summary', '输入 Schema');
        add(d, 'pre', JSON.stringify(v.schema, null, 2)).style.whiteSpace = 'pre-wrap';
      }
      const result = add(card, 'p', undefined, 'accent');
      if (v.bound && v.provider !== 'agent')
        click(card, '检查连接 / 探测', async () => {
          const r = await tool('studio_service_dispatch', { key: id, inputs: {}, probe: true });
          result.textContent =
            r.version || r.tools?.join(' · ') || (r.connected ? '已连接' : '当前离线');
        }).disabled = !v.enabled;
      click(card, v.enabled ? '停用' : '启用', () =>
        managePage(page, v.enabled ? 'disable' : 'enable', id),
      );
    }
    if (!v.adapter && !ep?.adapter) {
      click(card, '编辑定义', () => editor(id, v));
      const remove = click(card, '移除', () => {
        remove.hidden = true;
        confirm.hidden = false;
      });
      const confirm = click(card, cred ? '确认删除凭证和密文' : '确认移除定义', () => managePage(page, 'remove_' + kind, id));
      confirm.hidden = true;
    }
  }
  if (!count) add(B, 'section', '暂无' + page + '。');
}
