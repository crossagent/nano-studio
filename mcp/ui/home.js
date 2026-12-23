function home() {
  add(B, 'h1', '选择项目');
  add(B, 'p', '按项目加载流程，任务和交付保存在各自目录。', 'muted');
  click(B, '刷新项目列表', load);
  click(B, '凭证管理', showCredentials);
  for (const [key, message] of Object.entries(db.errors)) add(B, 'p', key + ' · ' + message, 'muted');
  for (const [name, info] of Object.entries(db.projects)) {
    const p = add(B, 'section');
    add(p, 'h2', name);
    add(p, 'small', info.pipeline, 'accent');
    if (info.name !== name.split('/').pop()) add(p, 'p', info.name);
    add(p, 'p', info.description, 'muted');
    click(
      p,
      '打开工作台 →',
      () => selectProject(name),
      false,
      'primary',
    );
  }
}

async function showCredentials(form) {
  const request = ++navigation;
  project = '';
  detail = null;
  resetCardPreviewQueue();
  const {credentials, endpoints, services = {}} = await tool('studio_service_list');
  if (request !== navigation) return;
  B.replaceChildren();
  click(B, '← 返回项目列表', load);
  add(B, 'h1', form ? '授权 API Key' : '凭证管理');
  add(B, 'p', '通过 Studio MCP 授权已关联的 HTTPS 接入点。录入前请核对目标地址。', 'muted');
  let count = 0;
  for (const [id, credential] of Object.entries(credentials)) {
    if (form && id !== form.credential) continue;
    if (!['dpapi', 'env'].includes(credential.kind)) continue;
    const targets = Object.entries(endpoints).filter(([key, ep]) =>
      (!form || key === form.endpoint) && ep.kind === 'api' && ep.address.startsWith('https://') &&
      (ep.credential === id || Object.values(services).some(s => s.endpoint === key && s.credential === id)));
    if (!targets.length) continue;
    count++;
    const card = add(B, 'section');
    add(card, 'h2', credential.name);
    add(card, 'small', id + (credential.configured ? ' · 已授权 ' + credential.address : ' · 未授权'), 'accent');
    credentialEntry(card, id, credential, Object.fromEntries(targets), showCredentials, form?.endpoint);
  }
  if (!count) add(B, 'p', form ? '指定的凭证或接入点已变更，请重新核对绑定。' : '尚无已关联 HTTPS 接入点的凭证。');
}
