function renderTaskCollection() {
  add(B, 'h1', '任务');
  if (db.description) add(B, 'p', db.description, 'muted');
  const filters = add(B, 'div', undefined, 'row gallery-controls');
  const assetLabel = add(filters,'label','资产类型');
  const asset = add(filters,'select');
  asset.id = 'task-asset-filter';
  assetLabel.htmlFor = asset.id;
  add(asset,'option','全部类型').value = '';
  for (const role of db.assetTypes) add(asset,'option',role.title).value = role.assetTypeId;
  asset.value = taskFilterProject === project ? assetFilter : '';
  const stageLabel = add(filters, 'label', '任务目标');
  stageLabel.htmlFor = 'task-stage-filter';
  const cp = add(filters, 'select');
  cp.id = 'task-stage-filter';
  function stages() {
    cp.replaceChildren();
    add(cp,'option','全部任务目标').value = '';
    for (const role of db.assetTypes) {
      if (asset.value && role.assetTypeId !== asset.value) continue;
      const group = add(cp,'optgroup');
      group.label = role.title;
      db.targets.forEach((node,i)=>{
        if(node.assetTypeId===role.assetTypeId) add(group,'option',node.title).value=i+1;
      });
    }
    const archived = db.tasks.filter(t => t.taskTarget?.archivedTarget &&
      (!asset.value || t.assetTypeId === asset.value));
    if (archived.length) {
      const group = add(cp,'optgroup');
      group.label = '历史交付';
      for(const id of new Set(archived.map(t=>t.taskTarget.id)))
        add(group,'option',id+' · 无当前目标关联').value='archive:'+id;
    }
  }
  stages();
  asset.onchange = () => { stages(); render(); };
  cp.value = taskFilterProject === project ? taskFilter : '';
  const mode = renderCollectionMode(filters,'task');
  const grid = collectionBody(B,'task',mode);
  function render() {
    taskFilterProject = project;
    assetFilter = asset.value;
    taskFilter = cp.value;
    for (const slot of grid.querySelectorAll?.('.card-preview') || []) removeCardPreview(slot);
    grid.replaceChildren();
    const rows = db.tasks.filter(t => (!asset.value || t.assetTypeId === asset.value) &&
      (!cp.value || (t.taskTarget?.archivedTarget
        ? cp.value === 'archive:'+t.taskTarget.id
        : String(t.step) === cp.value)));
    if (mode === 'list') {
      return renderCollectionTable(grid,'任务列表',[
        {key:'id',label:'任务 ID',type:'id',sort:true},
        {key:'title',label:'任务名称',sort:true},
        {key:'updated',label:'任务记录更新',hint:'任务记录的更新时间，按此设备时区显示；不是制作时间。',type:'date',sort:true},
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
      add(b, 'small', (t.fileId || t.assetTypeId) + ' · ' + (t.taskTarget || db.targets[t.step - 1]).title);
      add(b, 'strong', t.issue || t.id);
      add(b, 'span', t.state, 'badge');
      add(b, 'small', t.id);
    }
  }
  cp.onchange = render;
  render();
}
let assetFilter = '', taskFilter = '', taskFilterProject = '';

function renderEditorView({ id }) {
  const t = db.tasks.find(row => row.id === id);
  if(detail?.fromReview) click(B,'← 返回全局审核',showReview);
  if(detail?.fromProgress) click(B,'← 返回进度',()=>showPage('progress'));
  click(B, '← 返回任务', () => showPage('tasks'));
  if (!t) { add(B, 'p', '任务已不在当前项目。', 'muted'); return; }
  const node = t.taskTarget || db.targets[t.step - 1];
  if (!node) { add(B, 'p', '此任务的交付或目标已不可用。', 'muted'); return; }
  const p = add(B, 'section', undefined, 'detail-panel');
  p.dataset.view = 'editor';

  add(p, 'small', node.assetTitle + ' · ' + node.title + (node.archivedTarget ? ' · 历史交付' : ''), 'accent');
  add(p, 'h1', t.issue || t.id);
  add(p, 'p', t.id + ' · ' + t.state + (t.version ? ' · v' + t.version : ''), 'muted');

  add(p,'p',(t.fileId ? '登记源 ' + t.fileId : '类型 ' + t.assetTypeId) + ' · ' + t.targetGoalIds.join('、'));
  if (t.viewValidationId) {
    p.dataset.view = 'review';
    add(p, 'h3', '审核已提交的交付版本');
    add(p, 'p', '按提交时的交付和检查点审核，无需打开制作环境。', 'muted');
  } else {
    if (db.pipeline === 'video' && node.editable.includes('timeline_edit')) renderVideoCandidates(p, t);
    add(p, 'h3', '可编辑的源文件与工具');
    renderEditableSection(p, node, [t]);
  }
  for (const cp of t.checkpoints || []) renderCheckpointGuide(p, cp, [t], t.checkpointGuidance?.[cp.checkpointId]);
  const contract = add(p,'details');
  add(contract,'summary','查看交付或目标输入与验收契约');
  add(contract,'p','本次核验目标 · ' + t.targetGoalIds.join('、'));
  add(contract,'h3','输入要求');
  add(contract,'p',t.requiredDeliverableIds.join('、') || '无必需的上游交付');
  add(contract,'h3','验收标准与证据方式');
  add(contract,'strong','Validation 标准');
  if (t.validation && !t.editable) {
    add(contract,'h4','已记录的验收标准与结果');
    for(const criterion of t.validation.criteria) {
      const result=t.validation.results[criterion.id];
      add(contract,'p',criterion.text+' · '+(result?.outcome||'未记录')+' · '+(result?.reason||''));
    }
  }
  for (const mode of ['automatic','subjective',undefined]) {
    const items = t.checks.filter(c => c.mode === mode);
    if (!items.length) continue;
    if (mode) add(contract,'h4',mode === 'automatic' ? '自动检查' : '主观检查');
    const criteria = add(contract,'ol');
    for (const item of items) {
      const row = add(criteria,'li',(item.severity === 'warning' ? '提示 · ' : '') + item.text + (item.facts?.length ? '。核验事实 · ' + item.facts.join('、') : ''));
      if (!mode) continue;
      const result = t.checkResults?.[item.id];
      const labels = {passed:'通过',failed:'未通过',error:'执行异常',pending:'待检查',stale:'已失效'};
      add(row,'p',(labels[result?.status] || '待检查') + (result?.reason ? ' · '+result.reason : ''));
      if (!result) continue;
      for (const [name,value] of Object.entries(result.metrics || {})) add(row,'div',name+' = '+value,'muted');
      if (result.findings?.length) {
        const list = add(row,'details');
        add(list,'summary','查看异常位置');
        for (const f of result.findings)
          add(list,'p',f.issue + (f.world ? ' · 面 '+f.face+' · ('+f.world.join(', ')+')' : ''));
      }
    }
  }
  if (node.deliverableId) {
    add(contract,'p','最终验收：' + (node.finalReviewer === 'human' ? '本机人工' : 'Agent'));
    add(contract,'h3','交付契约');
    const badges = add(contract,'div',undefined,'row');
    for (const key of node.exports) add(badges,'span',artifactTypes()[key]?.label || key,'badge');
  } else add(contract,'p','记录核验结果后结束，无需终审和发布。');

  renderTaskRecord(B,t);
}


function renderVideoCandidates(container, task) {
  const bar = add(container, 'div', undefined, 'row');
  const host = add(container, 'div');
  const refresh = click(bar, '查看候选视频', async () => {
    host.replaceChildren();
    add(host, 'p', '正在查找已取回的视频…', 'muted');
    try {
      const { candidates } = await tool('studio_video_candidates', { project, task_id: task.id });
      host.replaceChildren();
      refresh.textContent = '刷新候选视频';
      if (!candidates.length) {
        add(host, 'p', '此任务尚无已取回的候选视频。', 'muted');
        return;
      }
      const select = add(host, 'select');
      select.setAttribute('aria-label', '选择候选视频');
      for (const item of candidates) {
        const when = new Date(item.modifiedMs).toLocaleString('zh-CN');
        add(select, 'option', when + ' · ' + item.runId.slice(0, 8) + ' · ' +
          (item.bytes / 1048576).toFixed(2) + ' MB').value = item.source;
      }
      select.value = candidates[0].source;
      const mount = add(host, 'div');
      select.onchange = () => {
        mount.replaceChildren();
        renderInlinePreview(mount, { task, source: select.value, adapterIds: ['timeline_edit'] });
      };
      select.onchange();
    } catch (error) {
      host.replaceChildren();
      add(host, 'p', error.message, 'muted');
    }
  });
}

function renderTaskRecord(container,t) {
    const card = add(container, 'section', undefined, 'detail-panel');
    add(card, 'h2', '任务记录');
    refs(card, t.inputs);
    for (const r of t.reference_inputs || []) add(card, "small", "参考输入："+r.title+" · "+r.input_path);
    const sources = t.editableSources;
    if (t.gitCommit) add(card, 'small', '编辑起点 ' + t.fileId + ' · ' + t.gitCommit.slice(0, 12));
    const entries = sources.filter(s => s.native && s.nativeDocument && s.path !== s.nativeDocument).map(s => s.nativeDocument);
    for (const entry of new Set(entries)) add(card, 'small', '原生工程文件：' + entry);
    if (sources.some(s => !s.nativeDocument)) add(card, 'small', '尚未确定唯一的原生工程入口');

    if (t.input_blocker) add(card, 'p', t.input_blocker, 'muted');
    if (t.source_error) add(card, 'p', '原生可编辑源不可用：'+t.source_error, 'muted');
    if (!t.viewValidationId) {
      add(card, 'small', '当前可编辑源');
      add(card, 'div', t.source.join(' · ') || '尚未放入源文件');
    } else if (t.validation?.sourceVersion) {
      const v = t.validation.sourceVersion;
      add(card, 'small', '提交时的源版本 · ' + v.fileId + ' · ' + v.gitCommit);
    }
    add(card, 'code', db.directory + '/Tasks/' + t.id + '/');
    if (t.reconstruction || t.migration || t.provenance?.kind === "historical_reconstruction")
      add(card, 'small', '历史工程补录，不代表已验收或发布');
    if (t.working_files) {
      for (const [folder,label] of [['Output','候选交付'],['Evidence','验收依据']]) {
        for (const name of t.working_files[folder] || []) add(card,'div',label+'：'+name,'muted');
      }
    }
    renderTaskFiles(card, t);

    renderReviewReport(card,t);
}

function renderReviewReport(card, task) {
  if (task.planOrphaned) add(card,'p',task.validation?.planCommit && ['待终审','已通过'].includes(task.state) ? '旧检查点已移出当前 Plan，按提交时的 Plan 终审。' : '当前 Plan 已无此任务的目标关联；保留任务与实际验收、产物。','muted');
  if (task.planChangedSinceValidation && !task.published && task.state!=='已完成')
    add(card,'p','当前 Plan 标准已调整，历史核验仍保留；继续交付前须复验。','muted');
  if (task.staleCheckIds?.length)
    add(card,'p','本次验收的证据已失效 · '+task.staleCheckIds.join('、'),'muted');
  const humanChecks = (task.checks || []).filter(c=>c.reviewer==='human' && c.severity!=='warning' &&
    task.checkResults?.[c.id]?.status!=='passed');
  if (task.editable && humanChecks.length) {
    add(card,'p','待人工检查 · '+humanChecks.map(c=>c.id).join('、'));
    add(card,'code', '.venv/Scripts/python.exe mcp/review_local.py '+JSON.stringify(project)+' '+task.id+' check');
  }
  if (task.availableActions?.some(a=>a.id==='approve' && a.localOnly)) {
    add(card,'p','最终验收必须由本机操作员确认。');
    add(card,'code', '.venv/Scripts/python.exe mcp/review_local.py '+JSON.stringify(project)+' '+task.id+' approve');
  }
  if (task.validation) {
    add(card,'p','本次 Validation：' + (task.validation.outcome === 'pass' ? '已通过' : '未通过'));
    add(card,'p',task.validation.note,'muted');
  }
  for (const v of [...(task.validation_history || []), ...(task.validation ? [task.validation] : [])]) {
    if (!v.planCommit) continue;
    const history=add(card,'details');
    add(history,'summary','验收 Plan · '+v.planCommit.slice(0,12)+' · '+v.id);
    add(history,'code',v.planCommit);
    const body=add(history,'div');
    history.ontoggle=async()=>{
      if (!history.open || body.dataset.loaded) return;
      body.dataset.loaded='1';
      try {
        const plan=await tool('studio_plan_get',{project,plan_commit:v.planCommit});
        for(const asset of plan.definition.assetTypes) for(const group of [asset,...asset.components])
          for(const cp of group.checkpoints) if(v.checkpointIds.includes(cp.checkpointId)) {
            // Historical plans are raw, byte-pinned V7 or V8 definitions.
            const goal=typeof cp.goal==='string' ? cp.goal : cp.goal.description;
            add(body,'p',cp.checkpointId+' · '+goal);
            const validation=cp.validation;
            if(validation) {
              add(body,'small','提交时的验收资源要求','muted');
              add(body,'code',Object.keys(validation.resource).length ? JSON.stringify(validation.resource) : 'Resource · 未指定');
            }
          }
      } catch(error) { add(body,'p','历史 Plan 不可用：'+error.message,'muted'); }
    };
  }
  for (const review of task.reviews || [])
    add(card,'p',[review.utc,review.action,review.note].filter(Boolean).join(' · '),'muted');
}
