function renderTaskCollection() {
  add(B, 'h1', '任务');
  if (db.description) add(B, 'p', db.description, 'muted');
  const filters = add(B, 'div', undefined, 'row gallery-controls');
  const assetLabel = add(filters,'label','可编辑资产');
  const asset = add(filters,'select');
  asset.id = 'task-asset-filter';
  assetLabel.htmlFor = asset.id;
  add(asset,'option','全部资产').value = '';
  for (const role of db.assets) add(asset,'option',role.title).value = role.assetTypeId;
  asset.value = taskFilterProject === project ? assetFilter : '';
  const stageLabel = add(filters, 'label', '任务目标');
  stageLabel.htmlFor = 'task-stage-filter';
  const cp = add(filters, 'select');
  cp.id = 'task-stage-filter';
  function stages() {
    cp.replaceChildren();
    add(cp,'option','全部任务目标').value = '';
    for (const role of db.assets) {
      if (asset.value && role.assetTypeId !== asset.value) continue;
      const group = add(cp,'optgroup');
      group.label = role.title;
      db.targets.forEach((node,i)=>{
        if(node.assetTypeId===role.assetTypeId) add(group,'option',node.title).value=i+1;
      });
    }
  }
  stages();
  asset.onchange = () => { stages(); render(); };
  cp.value = taskFilterProject === project ? taskFilter : '';
  const mode = renderCollectionMode(filters,'task');
  const grid = collectionBody(B,'task',mode);
  click(filters, '＋ 新建任务', () => {
    step = Number(cp.value) || db.targets.findIndex(n=>!asset.value || n.assetTypeId===asset.value)+1;
    draft = '';
    detail = { create: true };
    draw();
  }, false, 'primary');
  function render() {
    taskFilterProject = project;
    assetFilter = asset.value;
    taskFilter = cp.value;
    for (const slot of grid.querySelectorAll?.('.card-preview') || []) removeCardPreview(slot);
    grid.replaceChildren();
    const rows = db.tasks.filter(t => (!asset.value || db.targets[t.step-1].assetTypeId === asset.value) && (!cp.value || String(t.step) === cp.value));
    if (mode === 'list') {
      return renderCollectionTable(grid,'任务列表',[
        {key:'id',label:'任务 ID',type:'id',sort:true},
        {key:'title',label:'任务名称',sort:true},
        {key:'updated',label:'任务记录更新',hint:'任务记录文件的修改时间，按此设备时区显示；不是制作时间。',type:'date',sort:true},
        {key:'state',label:'状态',type:'state',sort:true},
        {key:'action',label:'操作',type:'action'},
      ],rows.map(t=>({
        title:t.issue || t.id,id:t.id,
        updated:t.record_updated_utc,state:t.state,actionLabel:'打开任务',
        open:()=>{detail={id:t.id};draw();},
      })),'当前范围没有任务。');
    }
    if (!rows.length) add(grid, 'p', '当前范围没有任务。', 'muted');
    for (const t of rows) {
      const b = click(grid, '', () => { detail = {id:t.id}; draw(); }, false, 'gallery-card');
      const paths = t.published
        ? (t.files || []).filter(f=>f.path.startsWith('Output/')).map(f=>f.path)
        : [...(t.working_files?.Output || []),...(t.working_files?.Evidence || []),...(t.source || [])];
      if (mode === 'gallery' && paths.some(previewablePath))
        queueCardPreview(b,{category:'task',id:t.id});
      add(b, 'small', t.assetId + ' · ' + db.targets[t.step - 1].title);
      add(b, 'strong', t.issue || t.id);
      add(b, 'span', t.state, 'badge');
      add(b, 'small', t.id);
    }
  }
  cp.onchange = render;
  render();
}
let assetFilter = '', taskFilter = '', taskFilterProject = '';

function renderTaskCreateForm() {
  click(B, '← 返回任务', () => showPage('tasks'));
  const p = add(B, 'section', undefined, 'detail-panel');
  const node = db.targets[step - 1];
  if (!node) { add(p, 'p', '此项目尚无可用交付或目标。', 'muted'); return; }
  add(p, 'h1', '新建任务');
  const cp = add(p, 'select');
  cp.setAttribute('aria-label', '新建任务交付或目标');
  db.targets.forEach(({ title, assetTitle }, i) => {
    add(cp, 'option', assetTitle + ' · ' + title).value = i + 1;
  });
  cp.value = step;
  cp.onchange = () => { step = +cp.value; draw(); };
  const goals=[];
  const extraGoals=[];
  if (!node.deliverableId) {
    const role=db.assets.find(a=>a.assetTypeId===node.assetTypeId);
    add(p,'p','选择核验目标。只需提交证据，无需导出文件。');
    const groups=[role,...role.components];
    const inputs=new Map(groups.flatMap(g=>g.inputs.map(i=>[i.inputId,i.deliverableId])));
    for(const group of groups) {
      for(const goal of group.goals) {
        const label=add(p,'label',undefined,'row');
        const field=add(label,'input');
        field.type='checkbox';
        field.checked=goal.goalId===detail.goalId;
        field.value=goal.goalId;
        goals.push({field, requires:goal.inputIds.map(id=>inputs.get(id))});
        add(label,'span',goal.title+' · '+goal.goalId);
      }
    }
  } else {
    add(p,'p','交付整体目标 · '+node.targetGoalIds.join('、'),'muted');
    if (node.prerequisiteGoalIds?.length) {
      const role=db.assets.find(a=>a.assetTypeId===node.assetTypeId);
      const goalTitles=new Map([role,...(role?.components || [])].flatMap(g=>g.goals.map(x=>[x.goalId,x.title])));
      add(p,'p','默认复用前置目标结果 · '+node.prerequisiteGoalIds.map(id=>goalTitles.get(id) || id).join('、'),'muted');
      const extraBox=add(p,'details');
      add(extraBox,'summary','顺手补验前置目标（可选）');
      for(const gid of node.prerequisiteGoalIds) {
        const label=add(extraBox,'label',undefined,'row');
        const field=add(label,'input');
        field.type='checkbox';
        field.value=gid;
        extraGoals.push(field);
        add(label,'span',(goalTitles.get(gid) || gid)+' · '+gid);
      }
    }
  }
  renderTaskCreate(p,node.scope,goals,extraGoals);
}

function renderEditorView({ id }) {
  const t = db.tasks.find(row => row.id === id);
  click(B, '← 返回任务', () => showPage('tasks'));
  if (!t) { add(B, 'p', '任务已不在当前项目。', 'muted'); return; }
  step = t.step;
  const node = db.targets[step - 1];
  if (!node) { add(B, 'p', '此任务的交付或目标已不可用。', 'muted'); return; }
  const p = add(B, 'section', undefined, 'detail-panel');
  p.dataset.view = 'editor';

  add(p, 'small', node.assetTitle + ' · ' + node.title, 'accent');
  add(p, 'h1', t.issue || t.id);
  add(p, 'p', t.id + ' · ' + t.state + (t.version ? ' · v' + t.version : ''), 'muted');

  add(p,'p','资产 ' + t.assetId + ' · ' + t.targetGoalIds.join('、'));
  add(p, 'h3', '可编辑的源文件与工具');
  renderEditableSection(p, node, [t]);
  const contract = add(p,'details');
  add(contract,'summary','查看交付或目标输入与验收契约');
  add(contract,'p','本次核验目标 · ' + t.targetGoalIds.join('、'));
  if (t.prerequisiteGoalIds?.length)
    add(contract,'p','复用前置目标 · ' + t.prerequisiteGoalIds.join('、'),'muted');
  add(contract,'h3','输入要求');
  add(contract,'p',t.requiredDeliverableIds.join('、') || '无必需的上游交付');
  if (node.scope === 'table')
    for (const a of db.adoptedSources || []) if (!a.kind || a.kind === 'text') adoptedCard(contract, a);
  add(contract,'h3','验收标准与证据方式');
  add(contract,'strong','Validation 标准');
  const criteria = add(contract,'ol');
  for (const item of t.checks) add(criteria,'li',item.text + '。证据 · ' + item.evidence);
  if (node.deliverableId) {
    add(contract,'p','最终验收：' + (node.finalReviewer === 'human' ? '本机人工' : 'Agent'));
    add(contract,'h3','交付契约');
    const badges = add(contract,'div',undefined,'row');
    for (const key of node.exports) add(badges,'span',artifactTypes()[key]?.label || key,'badge');
  } else add(contract,'p','记录核验结果后结束，无需终审和发布。');

  renderTaskRecord(B,t,node.exports);
}


function renderTaskCreate(q,scopeMode,goals,extraGoals=[]){
    const a = add(q, 'textarea');
    a.placeholder = '描述要修改的内容和预期验证结果';
    a.value = draft;
    a.oninput = () => (draft = a.value);
    const selectedRefs = referenceChoices(q);
    const scopeFields = {},
      known = db.adoptedSources?.[0]?.scope || {};
    let selectedShots;
    if (scopeMode === 'table' || scopeMode === 'shot') {
      const choices = add(q, 'div', null, 'row');
      for (const [key, label] of [
        ['act', '幕'],
        ['scene', '场'],
        ['shot_table', '镜表 ID'],
        ['shot_table_version', '镜表版本'],
        ['shot', '镜号'],
      ]) {
        if (key === 'shot' && scopeMode === 'table') continue;
        const field = add(choices, 'input');
        field.setAttribute('aria-label', label);
        field.placeholder = label;
        field.maxLength = 64;
        scopeFields[key] = field;
      }
      if (known.act)
        click(q, '填入已采用镜表范围', () => {
          for (const [key, value] of Object.entries(known))
            if (scopeFields[key]) scopeFields[key].value = value;
        });
    }
    if (scopeMode === 'assembly') {
      selectedShots = add(q, 'input');
      selectedShots.setAttribute('aria-label', '剪辑镜头顺序');
      selectedShots.placeholder = '按剪辑顺序输入任务 ID，空格分隔';
      for (const shot of db.shotChoices || [])
        click(q, shot.scope.shot + ' · v' + shot.version, () => {
          const values = selectedShots.value.trim().split(/\s+/).filter(Boolean);
          if (!values.includes(shot.id)) selectedShots.value = [...values, shot.id].join(' ');
        });
    }
    click(
      q,
      '发起人工任务',
      () =>
        change('create', '', {
          reference_ids: selectedRefs(),
          ...(goals.length?{target_goal_ids:goals.filter(g=>g.field.checked).map(g=>g.field.value)}:{}),
          ...(extraGoals.some(f=>f.checked)?{extra_goal_ids:extraGoals.filter(f=>f.checked).map(f=>f.value)}:{}),
          ...(Object.keys(scopeFields).length
            ? {
                scope: Object.fromEntries(
                  Object.entries(scopeFields).map(([key, f]) => [key, f.value.trim()]),
                ),
              }
            : {}),
          ...(selectedShots && selectedShots.value.trim()
            ? { shot_inputs: selectedShots.value.trim().split(/\s+/).filter(Boolean) }
            : {}),
        }),
      false,
      'primary',
    );
    if (!scopeMode) {
      const warning=add(q,'p','上游尚未发布。可记录任务，发布后可在任务中提取输入。','muted');
      function updateWarning() {
        const inputs=db.inputs[step-1];
        const required=goals.length ? goals.filter(g=>g.field.checked).flatMap(g=>g.requires) : Object.keys(inputs);
        warning.hidden=!required.some(id=>inputs[id]===null);
      }
      for (const {field} of goals) field.onchange=updateWarning;
      updateWarning();
    }
}
function renderTaskRecord(container,t,outputIds) {
    const card = add(container, 'section', undefined, 'detail-panel');
    add(card, 'h2', '任务记录');
    refs(card, t.inputs);
    for (const r of t.reference_inputs || []) add(card, "small", "参考输入："+r.title+" · "+r.input_path);
    for (const r of t.source_members || []) if (r.workspace) add(card,"small","原生编辑工程："+r.workspace);
    if (t.scope) add(card, 'small', Object.values(t.scope).join(' / '));
    if (t.input_blocker) add(card, 'p', t.input_blocker, 'muted');
    if (t.source_error) add(card, 'p', '原生可编辑源不可用：'+t.source_error, 'muted');
    add(card, 'small', '当前可编辑源');
    add(card, 'div', t.source.join(' · ') || '尚未放入源文件');
    add(card, 'code', db.directory + '/Pipeline/' + t.id + '/');
    add(
        card,
        'p',
        !outputIds.length ? '将核验材料放入 Evidence。目标核验不产生交付文件。' : '源文件放入 Source，交付文件按产物类型放入 Output/' +
          outputIds.join('、Output/') +
          '/，验收证据放入 Evidence。提交时按类型形状校验并冻结。',
        'muted',
      );
    if (t.reconstruction || t.migration || t.provenance?.kind === "historical_reconstruction")
      add(card, 'small', '历史工程补录，不代表已验收或发布');
    if (t.working_files) {
      for (const [folder,label] of [['Output','候选交付'],['Evidence','验收依据']]) {
        for (const name of t.working_files[folder] || []) add(card,'div',label+'：'+name,'muted');
      }
    }
    renderTaskFiles(card, t);

    renderActions(card, t, project, { add, click, change });
}
