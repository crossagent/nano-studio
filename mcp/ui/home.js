function home() {
  add(B, 'h1', '选择项目');
  add(B, 'p', '按项目加载流程，任务和交付保存在各自目录。', 'muted');
  click(B, '刷新项目列表', load);
  click(B, '凭证管理', showCredentials);
  for (const [key, message] of Object.entries(db.errors)) add(B, 'p', key + ' · ' + message, 'muted');
  for (const [name, info] of Object.entries(db.projects)) {
    const p = add(B, 'section');
    add(p, 'h2', name);
    add(p, 'small', 'Plan r' + (info.planRevision || 1) + ' · ' + info.pipeline, 'accent');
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
  click(B, '← 返回项目列表', () => selectProject(''));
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


function renderReviewQueue() {
  add(B, 'h1', '全局审核');
  add(B, 'p', '跨项目查看当前待办。选择任务后才加载实际证据与预览；人工确认仍由本机操作员完成。', 'muted');
  click(B, '刷新审核列表', showReview);
  const labels = {human_check:'待人工检查',human_review:'待人工终审',agent_validation:'待 Agent 核验',
                  blocked:'失败或阻塞',ready_publish:'待发布'};
  const filter = add(B,'select');
  filter.setAttribute('aria-label','审核类别');
  add(filter,'option','全部待办').value = '';
  for (const [id,label] of Object.entries(labels))
    add(filter,'option',label+' ('+db.tasks.filter(t=>t.categories.includes(id)).length+')').value=id;
  for (const [name,error] of Object.entries(db.errors)) add(B,'p',name+' · '+error,'muted');
  const list = add(B,'div');
  function render() {
    list.replaceChildren();
    const rows=db.tasks.filter(t=>!filter.value||t.categories.includes(filter.value));
    if (!rows.length) add(list,'p','当前类别没有待办。','muted');
    for (const row of rows) {
      const card=add(list,'section');
      add(card,'small',row.project+' · '+row.target,'accent');
      add(card,'h2',row.issue||row.id);
      add(card,'p',row.id+' · '+row.state,'muted');
      const tags=add(card,'div',undefined,'row');
      for(const category of row.categories) add(tags,'span',labels[category],'badge');
      if(row.humanHandoff) add(card,'p','待人工检查 · '+row.humanHandoff.checkIds.join('、'));
      if(row.inputBlocker) add(card,'p',row.inputBlocker);
      if(row.planOrphaned) add(card,'p',row.boundPlanReview ? '旧检查点已移出当前 Plan，继续按提交的 Plan 终审。' : '已失去当前 Plan 检查点关联，历史任务仍可打开。');
      else if(row.planChanged) add(card,'p','Plan 标准已调整，须复验后继续。');
      if(row.staleCheckIds.length) add(card,'p','证据已失效 · '+row.staleCheckIds.join('、'));
      click(card,'打开任务审核 →',()=>openReviewTask(row),false,'primary');
    }
  }
  filter.onchange=render;
  render();
}
