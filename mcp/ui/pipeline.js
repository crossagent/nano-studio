// Read-only projections. Quality status and dependency resolution belong to core.
const statusNames = {unknown:'待核验', passed:'通过', failed:'未通过', stale:'需复核'};

function renderPipeline(view) {
  const progress = view === 'progress';
  add(B,'h1',progress ? '工程进度' : project + ' · 交付标准');
  if (progress) {
    const states = db.assets.flatMap(role => Object.values(role.instances)
      .flatMap(instance => Object.values(instance.goalStatuses)));
    const summary = add(B,'div',undefined,'row');
    if(!db.tasks.length) add(summary,'span','尚未开始 · 0 个任务','badge');
    else for (const [status,label] of Object.entries(statusNames))
      add(summary,'span',label+' '+states.filter(s=>s.status===status).length,'badge');
    add(B,'p','箭头从前置条件指向下游。选择节点查看关联、核验结果或发布版本。','muted');
  } else {
    add(B,'p','当前项目的交付要求、质量目标和验收证据。','muted');
  }
  add(B,'p',db.pipeline + ' · ' + db.assets.length + ' 类资产 · ' + db.deliverables.length + ' 项交付','muted');
  const nodes=[];
  const layout=progress ? add(B,'div',undefined,'flow-layout') : B;
  const graph=progress && add(layout,'div',undefined,'flow-graph');
  const inspector=progress ? add(layout,'div',undefined,'flow-info') : B;
  for (const role of db.assets) {
    const panel=add(inspector,'section',undefined,'detail-panel');
    panel.dataset.asset=role.assetTypeId;
    const head=add(panel,'header');
    add(head,'strong',role.title);
    add(head,'code',role.assetTypeId);
    const instances=progress ? Object.values(role.instances) : [];
    if(progress && db.tasks.length && !instances.length) add(head,'span','暂无实例','badge');
    const links=progress && add(panel,'div',undefined,'flow-links');
    const parts=new Map(role.contract.components.map(c=>[c.componentId,c.title]));
    const sections=[role,...role.components];
    const key=id=>role.assetTypeId+':'+id;
    const checks=new Map(sections.flatMap(s=>s.checks.map(c=>[c.checkId,c])));
    const goals=new Map(sections.flatMap(s=>s.goals.map(g=>[g.goalId,g.title])));
    const inputs=new Map(sections.flatMap(s=>s.inputs.map(i=>[i.inputId,i.deliverableId])));
    const names=ids=>ids.map(id=>goals.get(id)).join('、');
    for (const section of sections) {
      const group=add(panel,'article');
      const component=section.componentId;
      add(group,'strong',component ? parts.get(component) + ' · '+component : '资产整体');
      if (!progress) for (const input of section.inputs)
        add(group,'div','输入 '+input.inputId+' ← '+input.deliverableId,'muted');
      if(progress) group.hidden=true;
      for(const goal of section.goals) {
        const details=add(group,'details');
        const initial=goal.requiredGoalIds.length || goal.inputIds.length ? '等待前置条件' : '未开始';
        details.dataset.goal=goal.goalId;
        const summary=add(details,'summary',goal.title+' · '+goal.checkIds.length+' 项检查');
        if(progress && !db.tasks.length) add(summary,'span',initial,'badge');
        else if(instances.length===1) add(summary,'span',statusNames[instances[0].goalStatuses[goal.goalId].status],'badge');
        if(instances.length>1) {
          const passed=instances.filter(i=>i.goalStatuses[goal.goalId].status==='passed').length;
          add(summary,'span',passed+' / '+instances.length+' 通过','badge');
        }
        if(progress) {
          const states=instances.map(i=>i.goalStatuses[goal.goalId]);
          const passed=states.filter(s=>s.status==='passed').length;
          const state=['failed','stale','unknown','passed'].find(k=>states.some(s=>s.status===k));
          const label=!db.tasks.length?initial:!state?'暂无实例':statusNames[state]+(states.length>1?' · '+passed+'/'+states.length+' 通过':'');
          nodes.push({key:key(goal.goalId),title:goal.title,state,label,panel,links,goalId:goal.goalId,group,content:details,
            from:[...goal.requiredGoalIds.map(key),...goal.inputIds.map(id=>'delivery:'+inputs.get(id))]});
        }
        if(!progress) add(details,'code',goal.goalId);
        if(goal.requiredGoalIds.length) add(details,'p','前置目标 · '+names(goal.requiredGoalIds));
        if(goal.inputIds.length) add(details,'p','依赖交付 · '+goal.inputIds.map(id=>inputs.get(id)).join('、'));
        for(const instance of instances) {
          if(!db.tasks.length) continue;
          const status=instance.goalStatuses[goal.goalId];
          add(details,'p',instance.assetId+' · '+statusNames[status.status]+
            (status.blockedByGoalIds.length?' · 等待 '+names(status.blockedByGoalIds):''));
        }
        for(const id of goal.checkIds) {
          const check=checks.get(id);
          add(details,'p',id+' · '+check.criteria);
          for(const req of check.evidenceRequirements) add(details,'div','所需证据 · '+req,'muted');
          for(const instance of instances) {
            const result=instance.checkResults[id];
            if(result) click(details,instance.assetId+' · '+statusNames[result.status]+' · '+result.reason,
              ()=>openReport('tasks',{id:result.taskId}));
          }
        }
      }
    }
    if(!progress) add(panel,'h3','交付要求');
    for(const d of db.deliverables.filter(d=>d.assetTypeId===role.assetTypeId)) {
      const row=add(panel,'article');
      add(row,'strong',d.title+' · '+d.deliverableId);
      add(row,'p','必要目标 · '+names(d.requiredGoalIds));
      add(row,'p','导出 · '+d.exportIds.join(' / ')+' · '+(d.finalReviewer==='human'?'人工终审':'Agent 终审'));
      if(!progress) continue;
      const releases=instances.map(i=>i.published[d.deliverableId]).filter(Boolean);
      const label=!db.tasks.length?'等待前置条件':!instances.length?'暂无实例':!releases.length?'未发布':
        instances.length===1?'已发布 v'+releases[0].version:releases.length+'/'+instances.length+' 已发布';
      nodes.push({key:'delivery:'+d.deliverableId,title:d.title,panel,links,delivery:d.deliverableId,content:row,label,
        state:releases.length && releases.length===instances.length?'published':'pending',
        from:d.requiredGoalIds.map(key)});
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
    renderProgressLinks(node);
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
    add(button,'small',(n.group?'目标':'交付')+' · '+n.label);
    add(button,'span',n.title);
  }
  const first=byKey.get(progressKey) || levels[0][0];
  select(first);
  container.scrollTop=Math.max(0,first.y-container.clientHeight/2);
  container.scrollLeft=Math.max(0,first.x-container.clientWidth/2);
}

function openReport(destination, item) {
  page=destination;
  detail={...item,fromProgress:true};
  draw();
}

function renderProgressLinks(node) {
  const box=node.links;
  box.replaceChildren();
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
      if(e.t.scope) add(b,'small',Object.values(e.t.scope).join(' / '));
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
