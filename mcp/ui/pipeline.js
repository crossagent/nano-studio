// Show the recorded checklist verdict separately from the status of neighboring nodes.
const statusNames = {unknown:'待核验', passed:'通过', failed:'未通过', stale:'需复核'};

function renderCheckpointGuide(host, cp, tasks = []) {
  if (!cp) return;
  if (cp.views.some(v => v.viewId === 'pose_file')) {
    const box = add(host, 'section');
    add(box, 'strong', cp.goal);
    const linked = new Set(tasks.flatMap(t => (t.source_members || []).map(m => m.path)));
    const files = (db.assetFiles || []).filter(f => linked.has(f.path) && /\.dna$/i.test(f.path));
    if (!files.length) add(box, 'p', '尚未关联已登记的 .dna 文件', 'muted');
    for (const file of files) {
      const exists = db.existingAssetPaths?.includes(file.path);
      add(box, 'p', exists ? '✓ DNA 文件已存在' : '未找到 DNA 文件', exists ? 'accent' : 'muted');
      add(box, 'code', db.directory + '/' + file.path).style.overflowWrap = 'anywhere';
    }
    return;
  }
  const guide = add(host, 'details');
  add(guide, 'summary', '制作方法与验收视图 · ' + cp.goal);
  for (const skill of cp.skills) {
    add(guide, 'strong', skill.title + ' · ' + skill.when);
    add(guide, 'p', skill.instructions);
    add(guide, 'small', '复验项 · ' + skill.checkIds.join('、'));
  }
  for (const view of cp.views) {
    add(guide, 'p', view.title + ' · ' + view.instructions);
    if (view.preview) {
      for (const task of tasks) {
        const box = add(guide, 'details');
        add(box, 'summary', view.title + ' · ' + task.id);
        renderCheckpointPreview(box, task, cp.checkpointId, view);
        if (view.preview.referenceFileId && view.preview.params.poseView === 'initial') {
          const creator = add(box,'details');
          add(creator,'summary','MetaHuman Creator · 自由查看当前登记源');
          renderFitPreview(creator, task, view.preview.referenceFileId);
        }
      }
    } else if (['neutral_compare','pose_overlap'].includes(view.viewId)) {
      for (const task of tasks) {
        const box = add(guide, 'details');
        const initial = view.viewId === 'neutral_compare';
        add(box, 'summary', (initial ? '初始拟合姿态' : 'Save Pose 基准网格') + ' · ' + task.id);
        renderPoseEvidence(box, task, initial);
        if (task.source_members?.some(m => /\/MHC_[^/]+\.uasset$/i.test(m.path))) {
          const creator = add(box,'details');
          add(creator,'summary','MetaHuman Creator · 初始姿态机位、灯光与材质');
          renderFitPreview(creator, task);
        }
      }
    }
    add(guide, 'small', '对应检查 · ' + view.checkIds.join('、'));
  }
}

function renderCheckpointPreview(box, task, checkpointId, view) {
  const bound = project;
  const row = add(box, 'div', undefined, 'row');
  const stage = add(box, 'div');
  let request = 0;
  let mode = 'auto';
  let selected = view.preview.angles.includes(0) ? 0 : view.preview.angles[0];
  const origins = {draft:'任务留证 · 未冻结', frozen:'已冻结留证', live:'当前登记源 · 实时'};
  async function show(angle, nextMode) {
    const current = ++request;
    selected = angle;
    mode = nextMode;
    stage.replaceChildren();
    const status = add(stage,'small','正在读取验收视图…');
    try {
      const result = await tool('studio_checkpoint_preview', {
        project:bound, task_id:task.id, checkpoint_id:checkpointId, view_id:view.viewId, angle, mode,
      }, {timeoutMs:500000});
      if (current !== request) return;
      if (!result.image) throw Error('未返回原生图像');
      mode = result.origin === 'live' ? 'live' : 'evidence';
      status.textContent = [origins[result.origin], angle+'°', result.source].join(' · ');
      const img = add(stage,'img');
      img.alt = view.title + ' · ' + angle + '°';
      img.style.cssText='display:block;width:100%;max-width:768px;height:auto';
      img.src = result.image;
      const info = add(stage, 'details');
      add(info, 'summary', '来源与预览参数');
      const {image, ...metadata} = result;
      add(info, 'pre', JSON.stringify(metadata, null, 2));
    } catch (error) {
      if (current === request) status.textContent = '验收预览失败 · ' + error.message;
    }
  }
  for (const angle of view.preview.angles) {
    click(row, angle === 0 ? '正面' : angle+'°', () => show(angle, mode));
  }
  if (view.preview.evidenceFolder) click(row, '查看任务留证', () => show(selected, 'evidence'));
  click(row, '实时渲染登记源', () => show(selected, 'live'));
  box.ontoggle = () => { if (box.open && !request) return show(selected, 'auto'); };
}

function renderPoseEvidence(box, task, initial) {
  const folder = initial ? 'SolveUE' : 'AnchorUE';
  const bound = project;
  const frames = [-90,-45,0,45,90].map((angle,i) => ({
    angle, item:(task.files || []).find(f => f.path === 'Evidence/' + folder + '/frames/frame_000' + i + '.png')
  }));
  if (!frames[2].item) {
    add(box,'p','缺少已归档的 UE 原生正交帧，无法显示此姿态。','muted');
    return;
  }
  add(box,'p','UE 原生正交 · 橙色外部头模 / 蓝色' + (initial ? '提交前 LOD0' : 'DNA 基准网格'),'muted');
  const snapshot = task.files?.find(f => f.path === 'Evidence/save_pose.txt');
  if (!initial && snapshot) {
    const details = add(box,'details');
    add(details,'summary','快照时间、校验值与偏差');
    details.ontoggle = async () => {
      if (!details.open || details.querySelector('pre')) return;
      const pre = add(details,'pre','正在读取记录…');
      pre.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere';
      try {
        const r = await tool('studio_artifact_preview',{project:bound,task_id:task.id,key:snapshot.key});
        pre.textContent = r.text;
      } catch (e) { pre.textContent = e.message; }
    };
  }
  const row = add(box,'div',undefined,'row');
  const stage = add(box,'div');
  let request = 0;
  async function show({angle,item}) {
    const current = ++request;
    stage.replaceChildren();
    const status = add(stage,'small','读取原生帧…');
    try {
      const result = await tool('studio_artifact_preview',{project:bound,task_id:task.id,key:item.key});
      if (current !== request) return;
      if (!result.image) throw Error('未返回图像');
      status.textContent = angle + '° · SHA-256 ' + item.key.slice(0,12);
      const img = add(stage,'img');
      img.alt = folder + ' · ' + angle + '°';
      img.style.cssText = 'display:block;width:100%;max-width:768px;height:auto';
      img.src = result.image;
    } catch (err) { status.textContent = '读取失败 · ' + err.message; }
  }
  for (const f of frames) if (f.item) click(row,f.angle ? f.angle+'°' : '正面',()=>show(f));
  box.ontoggle = () => { if (box.open && !request) show(frames[2]); };
}

function renderFitPreview(box, task, referenceId) {
  const bound = project;
  const assets = (task.source_members || []).filter(m => (m.workspace || (task.fileId && referenceId)) && /\.uasset$/i.test(m.path));
  const ref = referenceId && db.assetFiles?.find(f => f.fileId === referenceId && f.assetTypeId === task.assetTypeId);
  if (task.fileId && ref && !assets.some(m => m.path === ref.path)) assets.push(ref);
  if (assets.length < 2) {
    add(box, 'p', '请先登记同一 UE 工程中的角色与外部头模。');
    return;
  }
  add(box, 'p', '从 Head Mesh 恢复 Import 姿态。双色验收固定正交机位，Creator 材质使用透视取景。', 'muted');
  function select(label, values) {
    const row = add(box, 'label', label + ' ');
    const field = add(row, 'select');
    for (const [key, title] of values) add(field, 'option', title).value = key;
    return field;
  }
  const options = assets.filter(m => !/\/(DNA|SKM|SKEL|PHYS)_/i.test(m.path) && !/_(DNA|SKM|Skeleton|PhysicsAsset)\.uasset$/i.test(m.path)).map(m => [m.path, m.path.split('/').pop()]);
  if (options.length < 2) { add(box,'p','没有可用的角色和头模组合。'); return; }
  const role = select('拟合角色', options);
  const target = select('外部头模', options);
  role.value = options.find(([,name]) => /^MHC_/i.test(name))?.[0] || options[0][0];
  target.value = options.find(([path]) => path !== role.value)[0];
  if (task.fileId && ref) {
    role.value = task.source_members[0].path;
    target.value = ref.path;
    role.disabled = target.disabled = true;
  }
  const style = select('模型样式', [['comparison','双色验收'],['topology','Topology · 拓扑'],['editable','Skin · 皮肤'],['clay','Clay · 泥塑']]);
  const camera = select('机位', [['auto','Auto · 自动'],['face','Face · 面部'],['body','Body · 全身'],['far','Far · 远景'],['hands','Hands · 双手'],['feet','Feet · 双脚'],['selected_point','Selected Point · 选点']]);
  const light = select('光照', [['studio','Studio'],['split','Split'],['fireside','Fireside'],['moonlight','Moonlight'],['tungsten','Tungsten'],['portrait','Portrait'],['red_lantern','Red Lantern'],['texture_booth','Texture Booth']]);
  const rotation = select('灯光旋转', [-180,-135,-90,-45,0,45,90,135,180].map(x=>[x,x+'°']));
  rotation.value='0';
  const point = select('焦点', [['nose','鼻尖'],['eyes','眼部'],['mouth','嘴唇'],['neck','颈部']]);
  const layer = select('显示', [['both','双网格穿插'],['external','仅外部'],['fitted','仅拟合']]);
  const controls = add(box,'div',undefined,'row');
  const output = add(box,'div');
  function refreshControls(){
    output.replaceChildren();
    camera.disabled = style.value === 'comparison';
    point.disabled = camera.disabled || camera.value !== 'selected_point';
    layer.disabled = !camera.disabled;
  }
  for (const field of [role,target,layer,camera,style,light,rotation,point]) field.onchange = refreshControls;
  refreshControls();
  for (const angle of [0,45,90,135,180,-135,-90,-45]) {
    click(controls, angle === 0 ? '正面' : angle + '°', async () => {
      const source = 'native:' + role.value;
      const params = {mode:'still', yaw:angle, fitTarget:target.value, fitLayer:layer.disabled?'fitted':layer.value,
        poseView:'initial',fitStyle:style.value,lighting:light.value,lightRotation:Number(rotation.value),
        cameraFrame:camera.disabled?'face':camera.value,fitPoint:point.value,pitch:!camera.disabled && camera.value==='feet'?-45:0};
      output.replaceChildren();
      const msg = add(output,'p','正在启动 Unreal 并渲染当前源…','muted');
      try {
        const payload = await tool('studio_editable_preview', {
          project:bound, asset_id:task.assetId, task_id:task.id, source_type:'ue_project', source, params,
        }, {timeoutMs:500000});
        if (source !== 'native:' + role.value || params.fitTarget !== target.value || !msg.isConnected) return;
        if (!payload.telemetry?.fit || !payload.targetSha256 || payload.telemetry.poseView !== 'initial') throw Error('服务未返回双网格原生渲染记录，请更新 Unreal 预览服务。');
        msg.textContent = [payload.provider, params.lighting, style.selectedOptions[0].textContent, camera.disabled?'正交 28 cm':camera.selectedOptions[0].textContent, angle+'°'].join(' · ');
        mountPreviewRenderer(add(output,'div'), {protocolId:payload.protocol, protocol:previewTypes()[payload.protocol],
          mode:'inline', source, payload, params:payload.params});
        const record = add(output,'details');
        add(record,'summary','源文件、变换与 SHA-256');
        add(record,'pre',JSON.stringify({...payload.telemetry.fit,sha256:payload.sha256,targetSha256:payload.targetSha256}, null, 2));
      } catch (error) { msg.textContent = 'UE 预览失败 · ' + error.message; }
    });
  }
}

function renderPipeline(view) {
  const progress = view === 'progress';
  add(B,'h1',progress ? '工程进度' : project + ' · 交付标准');
  if (progress) {
    const states = db.assets.flatMap(role => Object.values(role.instances)
      .flatMap(instance => Object.values(instance.goalStatuses)));
    const summary = add(B,'div',undefined,'row');
    if (db.pipelineVersion === 5)
      add(summary, 'strong', '检查点通过 ' + states.filter(s => s.status === 'passed').length + ' / ' + states.length);
    if(!db.tasks.length) add(summary,'span','尚未开始 · 0 个任务','badge');
    else for (const [status,label] of Object.entries(statusNames))
      add(summary,'span',label+' '+states.filter(s=>s.status===status).length,'badge');
    add(B,'p',db.pipelineVersion === 5
      ? '箭头表示前置关系。每个检查点只显示自身的核验结果，选择节点可查看上下游和证据。'
      : '箭头从前置条件指向下游。选择节点查看关联、核验结果或发布版本。','muted');
  } else {
    add(B,'p','当前项目的交付要求、质量目标和验收证据。','muted');
  }
  add(B,'p',db.pipeline + ' · ' + db.assets.length + ' 类资产 · ' + db.deliverables.length + ' 项交付','muted');
  const nodes=[];
  const checkpoints = new Map();
  for (const asset of db.assets) {
    for (const group of [asset, ...asset.components]) {
      for (const cp of group.checkpoints || []) {
        if (cp.prerequisiteCheckpointIds) checkpoints.set(cp.checkpointId, {
          asset: asset.assetTypeId, title: cp.goal,
          status: Object.values(asset.instances || {}).length &&
            Object.values(asset.instances).every(i => i.goalStatuses[cp.checkpointId]?.status === 'passed')
              ? 'passed' : 'unknown',
        });
      }
    }
  }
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
    const key=id=>(checkpoints.get(id)?.asset || role.assetTypeId)+':'+id;
    const checks=new Map(sections.flatMap(s=>s.checks.map(c=>[c.checkId,c])));
    const goals=new Map(sections.flatMap(s=>s.goals.map(g=>[g.goalId,g.title])));
    const inputs=new Map(sections.flatMap(s=>s.inputs.map(i=>[i.inputId,i.deliverableId])));
    const names=ids=>ids.map(id=>checkpoints.get(id)?.title || goals.get(id)).join('、');
    for (const section of sections) {
      const group=add(panel,'article');
      const component=section.componentId;
      add(group,'strong',component ? parts.get(component) + ' · '+component : '资产整体');
      if (!progress) for (const input of section.inputs)
        add(group,'div','输入 '+input.inputId+' ← '+input.deliverableId,'muted');
      if(progress) group.hidden=true;
      for(const goal of section.goals) {
        const details=add(group,'details');
        const parents = goal.prerequisiteCheckpointIds || goal.requiredGoalIds;
        const initial=parents.length || goal.inputIds.length ? '等待前置条件' : '未开始';
        const cp = checkpoints.get(goal.goalId);
        const pending = cp && parents.filter(id => checkpoints.get(id)?.status !== 'passed');
        const mandatory = goal.checkIds.filter(id => checks.get(id).severity !== 'warning');
        const completed = cp && progress
          ? mandatory.filter(id => instances[0]?.checkResults[id]?.status === 'passed').length : 0;
        details.dataset.goal=goal.goalId;
        const summary=add(details,'summary',goal.title+' · '+goal.checkIds.length+' 项检查');
        if(progress && cp && instances.length===1) add(summary,'span',completed+' / '+mandatory.length+' 项通过','badge');
        else if(progress && !db.tasks.length) add(summary,'span',initial,'badge');
        else if(instances.length===1) add(summary,'span',statusNames[instances[0].goalStatuses[goal.goalId].status],'badge');
        if(instances.length>1) {
          const passed=instances.filter(i=>i.goalStatuses[goal.goalId].status==='passed').length;
          add(summary,'span',passed+' / '+instances.length+' 通过','badge');
        }
        if(progress) {
          const states=instances.map(i=>i.goalStatuses[goal.goalId]);
          const passed=states.filter(s=>s.status==='passed').length;
          const state=['failed','stale','unknown','passed'].find(k=>states.some(s=>s.status===k));
          let label=!db.tasks.length?initial:!state?'暂无实例':statusNames[state]+(states.length>1?' · '+passed+'/'+states.length+' 通过':'');
          if (cp && state === 'unknown' && instances.length===1) {
            const active = db.tasks.find(t => t.assetTypeId === cp.asset && t.targetGoalIds.includes(goal.goalId)
              && !t.published && t.state !== '已完成');
            label = active?.state || (completed ? '待核验' : pending.length ? '等待前置条件' : '未开始');
          }
          nodes.push({key:key(goal.goalId),title:goal.title,state,label,panel,links,goalId:goal.goalId,group,content:details,
            from:[...parents.map(key),...goal.inputIds.map(id=>'delivery:'+inputs.get(id))]});
        }
        if(!progress) add(details,'code',goal.goalId);
        if (section.checkpoints) renderCheckpointGuide(details, section.checkpoints.find(c => c.checkpointId === goal.goalId),
          progress ? db.tasks.filter(t => t.assetTypeId === cp?.asset && t.targetGoalIds.includes(goal.goalId)) : []);
        if(parents.length && !(progress && cp))
          add(details,'p',(cp ? '前置检查点 · ' : '前置目标 · ')+names(parents));
        if(goal.inputIds.length) add(details,'p','依赖交付 · '+goal.inputIds.map(id=>inputs.get(id)).join('、'));
        for(const instance of instances) {
          if(!db.tasks.length || (cp && instances.length===1)) continue;
          const status=instance.goalStatuses[goal.goalId];
          add(details,'p',instance.assetId+' · '+statusNames[status.status]+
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
            for(const req of check.evidenceRequirements) add(details,'div','所需证据 · '+req,'muted');
            for(const instance of instances) {
              const result=instance.checkResults[id];
              if(result) click(details,instance.assetId+' · '+statusNames[result.status]+' · '+result.reason,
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
      const prerequisites=d.prerequisiteCheckpointIds || d.requiredGoalIds;
      if (!(progress && d.prerequisiteCheckpointIds))
        add(row,'p',(d.prerequisiteCheckpointIds ? '前置检查点 · ' : '必要目标 · ')+names(prerequisites));
      add(row,'p','导出 · '+d.exportIds.join(' / ')+' · '+(d.finalReviewer==='human'?'人工终审':'Agent 终审'));
      if(!progress) continue;
      const releases=instances.map(i=>i.published[d.deliverableId]).filter(Boolean);
      const waiting = d.prerequisiteCheckpointIds?.some(id => checkpoints.get(id)?.status !== 'passed');
      const label=!db.tasks.length || (!releases.length && waiting)?'等待前置条件':!instances.length?'暂无实例':!releases.length?'未发布':
        instances.length===1?'已发布 v'+releases[0].version:releases.length+'/'+instances.length+' 已发布';
      nodes.push({key:'delivery:'+d.deliverableId,title:d.title,panel,links,delivery:d.deliverableId,content:row,label,
        state:releases.length && releases.length===instances.length?'published':'pending',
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
    add(button,'small',(n.group ? (db.pipelineVersion === 5 ? '检查点' : '目标') : '交付')+' · '+n.label);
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
  if (db.pipelineVersion === 5) {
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
