// Show the recorded checklist verdict separately from the status of neighboring nodes.
const statusNames = {unknown:'待核验', passed:'通过', failed:'未通过', stale:'需复核'};

// A submitted checkpoint is an evidence snapshot, never a live environment.
function renderCheckpointGuide(host, cp, tasks = [], guidance = {}) {
  if (!cp) return;
  const guide = add(host,'details');
  const work=cp.workEnvironment, validation=cp.validation;
  const frozen=!!tasks.length && tasks.every(t=>t.viewValidationId);
  const label=frozen ? cp.checkpointId : cp.goal?.description || cp.checkpointId;
  add(guide,'summary',(frozen ? '验收视图 · ' : '制作方法与验收视图 · ') + label);
  const list=(items, fallback)=>items.length ? items.join('、') : fallback;
  const resources=(parent, request)=>{
    add(parent,'small','Resource 需求','muted');
    add(parent,'code',Object.keys(request).length ? JSON.stringify(request) : '未指定');
  };
  if (work && !frozen) {
    const box=add(guide,'section');
    box.dataset.contract='work';
    add(box,'strong','制作环境要求');
    add(box,'p','Source File 类型 · '+list(work.sourceFile.types,'未指定'));
    resources(box,work.resource);
    for(const skill of guidance.skills || []) {
      add(box,'strong',skill.title+' · '+skill.when);
      add(box,'p',skill.instructions);
      add(box,'small','复验项 · '+skill.checkIds.join('、'));
    }
  }
  if(validation && !frozen) {
    const box=add(guide,'section');
    box.dataset.contract='validation';
    add(box,'strong','验收要求');
    resources(box,validation.resource);
    add(box,'small','只审核提交的交付版本，不打开源文件。','muted');
  }
  const views=frozen ? [] : guidance.evidenceViews || [];
  for(const view of views) {
    if(tasks.length && (view.editablePreview || view.artifactPreview)) continue;
    add(guide,'p',view.title+' · '+view.instructions);
    if(!view.editablePreview && !view.artifactPreview) add(guide,'small','未配置预览 · '+view.viewId,'muted');
    add(guide,'small','对应检查 · '+view.checkIds.join('、'));
  }
  for(const task of tasks) {
    const recorded=task.checkpoints?.find(c=>c.checkpointId===cp.checkpointId);
    if(task.viewValidationId && !task.validation?.viewSnapshot) {
      add(guide,'small',task.id+' · 旧验收没有视图快照，请按路径查看验收文件。');
      continue;
    }
    if(!task.viewValidationId) {
      renderPreviewGroup(guide,task,cp.checkpointId,guidance.workViews || [],'editablePreview','工作预览');
    }
    renderPreviewGroup(guide,task,cp.checkpointId,task.viewValidationId ? recorded?.views || [] : views,
      'artifactPreview',task.viewValidationId ? '验收留证 · 已冻结' : '验收留证 · 草稿');
  }
}

function renderPreviewGroup(host, task, checkpointId, views, field, title) {
  const declared = views.filter(view => view[field]);
  if (!declared.length) return;
  // Frozen evidence comes from that validation's Git manifest, never from today's working files.
  const files = field === 'artifactPreview' && !task.viewValidationId && task.working_files?.Evidence;
  const available = !files ? declared : declared.filter(({artifactPreview: binding}) => {
    const prefix = 'Evidence/' + (binding.evidenceFolder ? binding.evidenceFolder + '/' : '');
    if (binding.layout !== 'file') return files.some(path => path.startsWith(prefix));
    return [binding.params.filename, binding.params.compareFilename].filter(Boolean)
      .every(file => files.includes(prefix + file));
  });
  if (!available.length) {
    add(host,'small',task.id + ' · 尚无对应留证','muted');
    return;
  }
  const group = add(host, 'details');
  group.dataset.preview = field;
  add(group, 'summary', title + ' · ' + task.id);
  const select = available.length > 1 && add(group,'select');
  if (select) {
    select.setAttribute('aria-label',title);
    for (const view of available) add(select,'option',view.title).value = view.viewId;
    select.value = available[0].viewId;
  }
  const panel = add(group,'div');
  function draw() {
    const view = select ? available.find(v => v.viewId === select.value) : available[0];
    panel.replaceChildren();
    const box = add(panel,'div');
    if (!select) add(box,'strong',view.title);
    add(box,'p',view[field].caption || view.instructions);
    add(box,'small','对应检查 · ' + view.checkIds.join('、'),'muted');
    const load = renderReviewViews(box, task, checkpointId, view, field);
    // Opening or browsing work controls must never launch a native editor.
    if (field === 'artifactPreview') {
      group.ontoggle = () => group.open && load();
      if (group.open) return load();
    }
  }
  if (select) select.onchange = draw;
  draw();
}

function renderReviewViews(box, task, checkpointId, view, field = 'editablePreview') {
  const bound = project;
  const binding = view[field];
  const live = field === 'editablePreview' && binding;
  const saved = !live && binding;
  const row = add(box, 'div', undefined, 'row');
  const body = live?.bodyReview;
  const controls = add(box, 'div', undefined, 'row');
  function choose(label, values, parent = controls) {
    const select = add(add(parent, 'label', label+' '), 'select');
    for (const [value, title] of Object.entries(values)) add(select,'option',title).value = value;
    return select;
  }
  const labels = {body:'全身',neck:'肩颈',hands:'双手',feet:'双脚',clay:'灰模',topology:'几何',editable:'材质'};
  const options = keys => Object.fromEntries(keys.map(k => [k,labels[k]]));
  const sources = task.candidatesByType ? (task.candidatesByType[live?.sourceType] || []) : (task.editableCandidates || []);
  const sessionFrames = live?.sessionFrames;
  const canRead = sessionFrames && task.editableResources?.some(resource =>
    resource.sourceType === live.sourceType && resource.operations?.engine_action?.includes(live.params.cameraFrame));
  const choices = live && (live.allowCandidates ?? !!body) ? sources : [];
  const originalSettings = live && !sessionFrames && add(controls,'div',undefined,'row');
  const model = (canRead || choices.length) && choose(sessionFrames ? '预览来源' : '实时源',{
    ...(canRead ? {'@session':'Creator 常驻视口'} : {}),
    '':live.source?'任务源':'登记源',...Object.fromEntries(choices.map(n=>[n,n]))
  });
  if (model) model.value = canRead ? '@session' : '';
  const settings = originalSettings || (sessionFrames && add(controls,'div',undefined,'row'));
  function configure() {
    settings.replaceChildren();
    const current = model?.value === '@session';
    const frame = body && choose('机位',options(current ? sessionFrames : body.frames),settings);
    if (frame) frame.value = live.params.cameraFrame;
    if (current) {
      return () => ({useSession:true,...(frame ? {cameraFrame:frame.value} : {})});
    }
    const skin = body && body.skins.length > 1 && choose('显示',options(body.skins),settings);
    if (skin) skin.value = live.params.skinMode;
    const selectors = Object.entries(live.options || {}).map(([key, values]) => {
      const select = choose(key === 'skinMode' ? '显示' : key, Object.fromEntries(values.map((value, index) => [index, labels[value] || String(value)])),settings);
      const protocol = db.types?.editableTypes?.[live.sourceType]?.previewSlot?.previewTypeId;
      const value = live.params[key] ?? db.types?.previewTypes?.[protocol]?.paramsSchema?.properties?.[key]?.default;
      select.value = String(Math.max(0, values.indexOf(value)));
      return () => [key, values[Number(select.value)]];
    });
    return () => ({
      ...(sessionFrames ? {useSession:false} : {}),
      ...Object.fromEntries(selectors.map(read => read())),
      ...(body ? {cameraFrame:frame.value,skinMode:skin ? skin.value : live.params.skinMode} : {}),
      ...(model?.value ? {candidate:model.value} : {})
    });
  }
  let workParams = live && configure();
  if (live && task.candidateError) add(box,'small',task.candidateError);
  let candidate, compare;
  const stage = add(box, 'div');
  let request = 0;
  let selected = binding.angles.includes(0) ? 0 : binding.angles[0];
  const origins = {draft:'任务留证 · 未冻结', frozen:'已冻结留证', live:live?.params?.playOriginal?'当前实录 · 回放':live?.source || live?.reviewFile?'当前任务源 · 实时':'当前登记源 · 实时'};
  async function show(angle) {
    const current = ++request;
    selected = angle;
    stage.replaceChildren();
    const status = add(stage,'small',live ? '正在加载工作预览…' : '正在读取留证…');
    try {
      const load = name => tool(live ? 'studio_editable_preview' : 'studio_artifact_preview', {
        project:bound, task_id:task.id, checkpoint_id:checkpointId, view_id:view.viewId,
        ...(saved && task.viewValidationId ? {validation_id:task.viewValidationId} : {}),
        params:{angle,...(live ? workParams() : name ? {candidate:name} : {})},
      }, {timeoutMs:500000});
      const result = await load(candidate?.value);
      if (current !== request) return;
      const multi = binding.angles.length > 1;
      const shot = live && result.telemetry?.session && result.telemetry;
      status.textContent = shot
        ? ['Creator', shot.fromCandidate || '登记源', '版本 '+shot.revision, shot.dirty && '未保存', angle+'°'].filter(Boolean).join(' · ')
        : [result.source?.startsWith('candidate:')?'可编辑候选 · 实时':origins[result.origin], multi ? angle+'°' : '', result.source].filter(Boolean).join(' · ');
      if (result.text !== undefined) {
        renderDocument(stage, result.source || (live ? live.source : saved.params?.filename), result.text);
        return;
      }
      if (result.video || result.audio) {
        const url = await loadPreviewMedia(result.video || result.audio);
        if (current !== request) return;
        const player = add(stage, result.video ? 'video' : 'audio');
        player.controls = true;
        player.style.maxWidth = '100%';
        player.src = url;
        return;
      }
      if (!result.image) throw Error('未返回可展示的载荷');
      if (result.rowLabels) {
        const legend = add(stage,'ol');
        for (const label of result.rowLabels) add(legend,'li',label);
      }
      const images = add(stage,'div');
      const img = add(images,'img');
      img.alt = view.title + (multi ? ' · ' + angle + '°' : '');
      img.style.cssText='display:block;width:100%;max-width:768px;height:auto';
      img.src = result.image;
      if (result.rowLabels) {
        img.alt = result.rowLabels.join(' / ') + ' · 正面、侧面、背面';
        images.style.overflow = 'auto';
        img.style.cursor = 'zoom-in';
        img.onclick = () => {
          const zoom = img.style.cursor === 'zoom-in';
          img.style.width = zoom ? 'auto' : '100%';
          img.style.maxWidth = zoom ? 'none' : '768px';
          img.style.cursor = zoom ? 'zoom-out' : 'zoom-in';
        };
      }
      if (result.comparison?.image) {
        images.style.display = 'flex';
        const other = add(images, 'img');
        other.src = result.comparison.image;
        other.alt = result.comparison.source;
        img.style.width = other.style.width = '50%';
      }
      if (saved && result.candidates) {
        if (!candidate) {
          const names = Object.fromEntries(result.candidates.map(n=>[n,n]));
          candidate = choose('留证候选',names);
          candidate.value = result.candidate;
          compare = choose('同机位对照',{'':'关闭',...names});
          candidate.onchange = compare.onchange = () => show(selected);
        }
        const pair = compare.value && compare.value !== result.candidate ? await load(compare.value) : null;
        if (current !== request) return;
        images.style.cssText='display:flex;position:relative;max-width:100%';
        if (pair) {
          status.textContent += ' · 对照 '+pair.candidate;
          const ref = add(images,'img');
          ref.src = pair.image;
          ref.alt = pair.candidate;
          img.style.width = ref.style.width = '50%';
          const slider = add(add(stage,'label','叠图透明度（0 为并排）'),'input');
          slider.type='range'; slider.min=0; slider.max=100; slider.value=0;
          slider.oninput = () => {
            const alpha = Number(slider.value)/100;
            images.style.maxWidth = alpha ? '768px' : '100%';
            img.style.width = ref.style.width = alpha ? '100%' : '50%';
            Object.assign(ref.style,{inset:'0',position:alpha?'absolute':'static',opacity:alpha||1});
          };
        }
        const table = add(stage,'table');
        const header = add(table,'tr');
        add(header,'th','Creator 参数 · 实际值（锁定目标）');
        const items = pair ? [result,pair] : [result];
        for (const item of items) add(header,'th',item.candidate);
        for (const key of Object.keys(result.measurements)) {
          const tr = add(table,'tr');
          add(tr,'td',key);
          for (const item of items) {
            const m = item.measurements[key];
            add(tr,'td',m ? m.actual.toFixed(2)+(m.pinned?' ('+m.target.toFixed(2)+')':'') : '—');
          }
        }
      }
      const info = add(stage, 'details');
      add(info, 'summary', '来源与预览参数');
      const {image, comparison, ...metadata} = result;
      if (comparison) metadata.comparison = comparison.source;
      add(info, 'pre', JSON.stringify(metadata, null, 2));
    } catch (error) {
      if (current === request) status.textContent = (live ? '工作预览失败 · ' : '读取留证失败 · ') + error.message;
    }
  }
  if (binding.angles.length > 1) {
    for (const angle of binding.angles) {
      const label = (body || saved?.layout === 'body_compare') && ({90:'侧面',180:'背面',45:'斜侧面'})[angle];
      click(row, label || (angle === 0 ? '正面' : angle+'°'), () => show(angle));
    }
  }
  if (live) {
    const title = model ? '实时渲染所选源' : live.params?.playOriginal ? '回放当前实录' :
      live.source || live.reviewFile ? '预览任务源' : '实时渲染登记源';
    const refresh = click(row, canRead ? '读取常驻视口' : title, () => show(selected));
    if (model && sessionFrames) model.onchange = () => {
      ++request;
      stage.replaceChildren();
      workParams = configure();
      refresh.textContent = model.value === '@session' ? '读取常驻视口' : title;
    };
  } else if (!task.viewValidationId) {
    click(row, '刷新留证', () => show(selected));
  }
  return () => !request && show(selected);
}

function renderPipeline(view) {
  const progress = view === 'progress';
  add(B,'h1',progress ? '工程进度' : project + ' · 交付标准');
  if (progress) {
    const states = db.progress.flatMap(row => Object.values(row.goalStatuses));
    const summary = add(B,'div',undefined,'row');
    add(summary, 'strong', '检查点通过 ' + states.filter(s => s.status === 'passed').length + ' / ' + states.length);
    if(!db.tasks.length) add(summary,'span','尚未开始 · 0 个任务','badge');
    else for (const [status,label] of Object.entries(statusNames))
      add(summary,'span',label+' '+states.filter(s=>s.status===status).length,'badge');
    add(B,'p','箭头表示前置关系。每个检查点只显示自身的核验结果，选择节点可查看上下游和证据。','muted');
  } else {
    add(B,'p','当前项目的交付要求、质量目标和验收证据。','muted');
  }
  add(B,'p',db.pipeline + ' · ' + db.assetTypes.length + ' 类资产 · ' + db.deliverables.length + ' 项交付','muted');
  const nodes=[];
  const checkpoints = new Map();
  const rowsFor = typeId => db.progress.filter(row => row.assetTypeId === typeId);
  for (const asset of db.assetTypes) {
    const rows = progress ? rowsFor(asset.assetTypeId) : [];
    for (const group of [asset, ...asset.components]) {
      for (const cp of group.checkpoints || []) {
        if (cp.goal?.prerequisiteCheckpointIds) checkpoints.set(cp.checkpointId, {
          asset: asset.assetTypeId, title: cp.goal.description,
          status: rows.length &&
            rows.every(i => i.goalStatuses[cp.checkpointId]?.status === 'passed')
              ? 'passed' : 'unknown',
        });
      }
    }
  }
  const layout=progress ? add(B,'div',undefined,'flow-layout') : B;
  const graph=progress && add(layout,'div',undefined,'flow-graph');
  const inspector=progress ? add(layout,'div',undefined,'flow-info') : B;
  for (const role of db.assetTypes) {
    const panel=add(inspector,'section',undefined,'detail-panel');
    panel.dataset.asset=role.assetTypeId;
    const head=add(panel,'header');
    add(head,'strong',role.title);
    add(head,'code',role.assetTypeId);
    const scopes=progress ? rowsFor(role.assetTypeId) : [];
    if(progress && db.tasks.length && !scopes.length) add(head,'span','尚无任务','badge');
    const links=progress && add(panel,'div',undefined,'flow-links');
    const parts=new Map(role.contract.components.map(c=>[c.componentId,c.title]));
    const sections=[role,...role.components];
    const key=id=>(checkpoints.get(id)?.asset || role.assetTypeId)+':'+id;
    const checks=new Map(sections.flatMap(s=>s.checks.map(c=>[c.checkId,c])));
    const goals=new Map(sections.flatMap(s=>s.goals.map(g=>[g.goalId,g.title])));
    const names=ids=>ids.map(id=>checkpoints.get(id)?.title || goals.get(id)).join('、');
    for (const section of sections) {
      const group=add(panel,'article');
      const component=section.componentId;
      add(group,'strong',component ? parts.get(component) + ' · '+component : '资产整体');
      if(progress) group.hidden=true;
      for(const goal of section.goals) {
        const details=add(group,'details');
        const parents = goal.prerequisiteCheckpointIds;
        const initial=parents.length ? '等待前置条件' : '未开始';
        const cp = checkpoints.get(goal.goalId);
        const pending = cp && parents.filter(id => checkpoints.get(id)?.status !== 'passed');
        const mandatory = goal.checkIds.filter(id => checks.get(id).severity !== 'warning');
        const completed = cp && progress
          ? mandatory.filter(id => scopes[0]?.checkResults[id]?.status === 'passed').length : 0;
        details.dataset.goal=goal.goalId;
        const summary=add(details,'summary',goal.title+' · '+goal.checkIds.length+' 项检查');
        if(progress && cp && scopes.length===1) add(summary,'span',completed+' / '+mandatory.length+' 项通过','badge');
        else if(progress && !db.tasks.length) add(summary,'span',initial,'badge');
        else if(scopes.length===1) add(summary,'span',statusNames[scopes[0].goalStatuses[goal.goalId].status],'badge');
        if(scopes.length>1) {
          const passed=scopes.filter(i=>i.goalStatuses[goal.goalId].status==='passed').length;
          add(summary,'span',passed+' / '+scopes.length+' 通过','badge');
        }
        if(progress) {
          const states=scopes.map(i=>i.goalStatuses[goal.goalId]);
          const passed=states.filter(s=>s.status==='passed').length;
          const state=['failed','stale','unknown','passed'].find(k=>states.some(s=>s.status===k));
          let label=!db.tasks.length?initial:!state?'尚无任务':statusNames[state]+(states.length>1?' · '+passed+'/'+states.length+' 通过':'');
          if (cp && state === 'unknown' && scopes.length===1) {
            const active = db.tasks.find(t => t.assetTypeId === cp.asset && t.targetGoalIds.includes(goal.goalId)
              && !t.published && t.state !== '已完成');
            label = active?.state || (completed ? '待核验' : pending.length ? '等待前置条件' : '未开始');
          }
          nodes.push({key:key(goal.goalId),title:goal.title,state,label,panel,links,goalId:goal.goalId,group,content:details,
            from:parents.map(key)});
        }
        if(!progress) add(details,'code',goal.goalId);
        if (section.checkpoints) renderCheckpointGuide(details, section.checkpoints.find(c => c.checkpointId === goal.goalId),
          progress ? db.tasks.filter(t => t.assetTypeId === cp?.asset && t.targetGoalIds.includes(goal.goalId)) : [], role.checkpointGuidance?.[goal.goalId]);
        if(parents.length && !progress) add(details,'p','前置检查点 · '+names(parents));
        for(const row of scopes) {
          if(!db.tasks.length || (cp && scopes.length===1)) continue;
          const status=row.goalStatuses[goal.goalId];
          add(details,'p',(row.fileId || '未绑定文件')+' · '+statusNames[status.status]+
            (status.blockedByGoalIds?.length?' · 等待 '+names(status.blockedByGoalIds):''));
        }
        for(const mode of ['automatic','subjective',undefined]) {
          const ids=goal.checkIds.filter(id=>checks.get(id).mode===mode);
          if(!ids.length) continue;
          if(mode) add(details,'h4',mode==='automatic'?'自动检查':'主观检查');
          for(const id of ids) {
            const check=checks.get(id);
            add(details,'p',(check.severity==='warning'?'提示 · ':'')+id+' · '+check.criteria);
            if(check.validator) add(details,'small',check.validator.validatorId+' · v'+check.validator.version);
            if(check.reviewer) add(details,'small',check.reviewer==='human'?'本机人工核对':'Agent 核对');
            for(const req of check.facts || []) add(details,'div','核验事实 · '+req,'muted');
            for(const row of scopes) {
              const result=row.checkResults[id];
              if(result) click(details,(row.fileId || '未绑定文件')+' · '+statusNames[result.status]+' · '+result.reason,
                ()=>openReport('tasks',{id:result.taskId}));
            }
          }
        }
      }
    }
    if(!progress) add(panel,'h3','交付要求');
    for(const d of db.deliverables.filter(d=>d.assetTypeId===role.assetTypeId)) {
      const row=add(panel,'article');
      add(row,'strong',d.title+' · '+d.deliverableId);
      const prerequisites=d.prerequisiteCheckpointIds;
      if (!progress) add(row,'p','前置检查点 · '+names(prerequisites));
      add(row,'p','导出 · '+d.exportIds.join(' / ')+' · '+(d.finalReviewer==='human'?'人工终审':'Agent 终审'));
      if(!progress) continue;
      const releases=scopes.map(i=>i.published[d.deliverableId]).filter(Boolean);
      const waiting = d.prerequisiteCheckpointIds?.some(id => checkpoints.get(id)?.status !== 'passed');
      const label=!db.tasks.length || (!releases.length && waiting)?'等待前置条件':!scopes.length?'尚无任务':!releases.length?'未发布':
        scopes.length===1?'已发布 v'+releases[0].version:releases.length+'/'+scopes.length+' 已发布';
      nodes.push({key:'delivery:'+d.deliverableId,title:d.title,panel,links,delivery:d.deliverableId,content:row,label,
        state:releases.length && releases.length===scopes.length?'published':'pending',
        from:prerequisites.map(key)});
    }
  }
  if(progress) drawProgressGraph(graph,nodes);
}

function drawProgressGraph(container, nodes) {
  const byKey = new Map(nodes.map(n => [n.key,n]));
  const levels = [];
  function rank(node) {
    if (node.rank !== undefined) return node.rank;
    node.rank = 0;
    node.parents = [...new Set(node.from)].map(id => byKey.get(id)).filter(Boolean);
    node.rank = Math.max(0,...node.parents.map(p => rank(p)+1));
    (levels[node.rank] ??= []).push(node);
    return node.rank;
  }
  nodes.forEach(rank);
  if (!nodes.length) return;
  const width = Math.max(1,...levels.map(row => row.length))*192+64;
  const height = levels.length*124;
  const board = add(container,'div',undefined,'flow-board');
  board.style.width=width+'px';
  board.style.height=height+'px';
  levels.forEach((row,i) => row.forEach((n,j) => {
    n.x=width/2+(j-(row.length-1)/2)*192;
    n.y=18+i*124;
    n.port=10+18*(j+1)/(row.length+1);
  }));
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('width',width);
  svg.setAttribute('height',height);
  svg.setAttribute('aria-hidden','true');
  board.append(svg);
  const edges=[];
  for(const n of nodes) for(const p of n.parents) {
    const edge=document.createElementNS(svg.namespaceURI,'path');
    const start=p.y+80, end=n.y-5;
    const offset=6+((p.rank*3+levels[p.rank].indexOf(p))%6)*4;
    const lane=p.x<=width/2 ? offset : width-offset;
    const line=n.rank===p.rank+1
      ? ' C'+p.x+' '+(start+24)+' '+n.x+' '+(end-24)+' '+n.x+' '+end
      : ' v'+p.port+' H'+lane+' V'+(end-13)+' H'+n.x+' V'+end;
    edge.setAttribute('d','M'+p.x+' '+start+line+' m-4 -4 l4 5 4 -5');
    svg.append(edge);
    edges.push({edge,p,n});
  }
  function select(node) {
    progressKey=node.key;
    renderProgressLinks(node, nodes, jump);
    node.panel.parentElement.scrollTop=0;
    for(const {edge,p,n} of edges) edge.classList.toggle('active',p===node || n===node);
    for(const item of nodes) {
      const active=item===node;
      item.button.setAttribute('aria-pressed',String(active));
      item.content.hidden=!active;
      item.panel.hidden=item.panel!==node.panel;
      if(item.group) item.group.hidden=item.group!==node.group;
      if(active && item.group) item.content.open=true;
    }
  }
  for(const n of levels.flat()) {
    const button=n.button=click(board,'',()=>select(n),false,'flow-node');
    button.style.left=(n.x-88)+'px';
    button.style.top=n.y+'px';
    button.dataset.kind=n.group?'goal':'delivery';
    button.dataset.key=n.key;
    button.dataset.state=n.state;
    button.title=n.title;
    add(button,'small',(n.group ? '检查点' : '交付')+' · '+n.label);
    add(button,'span',n.title);
  }
  function jump(node) {
    select(node);
    container.scrollTop=Math.max(0,node.y-container.clientHeight/2);
    container.scrollLeft=Math.max(0,node.x-container.clientWidth/2);
  }
  jump(byKey.get(progressKey) || levels[0][0]);
}

function openReport(destination, item) {
  page=destination;
  detail={...item,fromProgress:true};
  draw();
}

function renderProgressLinks(node, nodes, jump) {
  const box=node.links;
  box.replaceChildren();
  const children = nodes.filter(n => n.parents.includes(node));
  for (const [title, neighbors] of [['前置检查点', node.parents], ['后续检查点与交付', children]]) {
    if (!neighbors.length) continue;
    add(box, 'h3', title);
    for (const n of neighbors) {
      const link = click(box, '', () => jump(n));
      add(link, 'small', n.panel.dataset.asset + ' · ' + n.label);
      add(link, 'span', n.title);
    }
  }
  const related=db.tasks.filter(t=>t.assetTypeId===node.panel.dataset.asset &&
    (node.delivery ? t.deliverableId===node.delivery :
      t.targetGoalIds.includes(node.goalId) || t.extraGoalIds?.includes(node.goalId)));
  const active=related.filter(t=>!t.published && t.state!=='已完成');
  const history=related.filter(t=>!active.includes(t));
  const ids=new Set(history.map(t=>t.id));
  const entries=artifactEntries().filter(e=>e.t && ids.has(e.taskId))
    .sort((a,b)=>b.t.version-a.t.version);
  if(entries.length) {
    add(box,'h3','相关产物');
    for(const e of entries) {
      const label='查看相关产物 · '+e.title+' · v'+e.t.version;
      const b=click(box,label,()=>openReport('artifacts',{taskId:e.taskId,kind:e.kind}));

    }
  }
  function taskLink(parent,t) {
    const b=click(parent,'',()=>openReport('tasks',{id:t.id}));
    add(b,'small',t.state+(t.version?' · v'+t.version:'')+' · '+t.id);
    add(b,'span',t.issue || t.id);
    b.title=t.issue || t.id;
  }
  if(active.length) {
    add(box,'h3','在办任务 · '+active.length);
    for(const t of active) taskLink(box,t);
  }
  if(history.length) {
    const list=add(box,'details');
    add(list,'summary','查看相关任务 · 已结束 '+history.length);
    for(const t of history) taskLink(list,t);
  }
  if(!related.length) add(box,'p','暂无相关任务','muted');
}
