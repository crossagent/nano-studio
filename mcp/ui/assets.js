function refs(p, map) {
  for (const [n, id] of Object.entries(map)) {
    const t = db.tasks.find((t) => t.id === id);
    const legacy = (db.adoptedSources || []).find((a) => a.id + '@' + a.sha256 === id);
    const [node, order] = n.split(':');
    const d = add(p, 'details');
    add(
      d,
      'summary',
      db.targets.find(c => c.id === node).title +
        (order ? ' · 剪辑顺位 ' + order : '') +
        ' · ' +
        (t ? 'v' + t.version + ' · ' + id : legacy ? legacy.title : '未发布'),
    );
    if (t) {
      const byKind = new Map();
      for (const a of t.files.filter((x) => x.path.startsWith('Output/'))) {
        if (!byKind.has(a.kind)) byKind.set(a.kind, []);
        byKind.get(a.kind).push(a);
      }
      for (const [kind, group] of byKind.entries()) renderArtifactGroup(d, kind, t, group);
    }
    if (legacy) adoptedCard(d, legacy);
  }
}
function adoptedCard(p, a) {
  const card = add(p, 'article');
  add(card, 'b', a.title);
  add(card, 'div', '已采用 · 从原项目只读接入', 'muted');
  add(card, 'code', a.path);
  if (a.scope?.shot) add(card, 'small', a.scope.shot);
  const label =
    a.kind === 'video' ? '播放已发布白模' : a.kind === 'image' ? '查看图像' : '阅读表与镜头文字';
  click(card, label, async () => {
    const r = await tool('studio_artifact_preview', { project, task_id: a.id, key: a.sha256 });
    if (r.text !== undefined) {
      const text = card.querySelector('pre') || add(card, 'pre');
      text.style.whiteSpace = 'pre-wrap';
      text.textContent = r.text;
    } else if (r.image) {
      const img = card.querySelector('img') || add(card, 'img');
      img.src = r.image;
      img.alt = a.title;
    } else if (r.video) {
      const v = card.querySelector('video') || add(card, 'video');
      v.controls = true;
      v.preload = 'metadata';
      v.playsInline = true;
      v.style.maxWidth = '100%';
      v.onerror = () => {
        S.textContent = '宿主未能播放这份已发布白模；来源与校验值保留在产物卡。';
      };
      v.src = r.video;
    }
  });
}
function artifactEntries() {
  const rows = (db.adoptedSources || []).map(a => ({
    taskId: a.id, kind: a.kind, title: a.title, adopted: a,
    files: [{path:a.path,key:a.sha256}],
  }));
  for (const t of db.tasks.filter(t => t.published)) {
    const byKind = new Map();
    for (const f of t.files || []) {
      if (!f.path.startsWith('Output/')) continue;
      if (!byKind.has(f.kind)) byKind.set(f.kind,[]);
      byKind.get(f.kind).push(f);
    }
    for (const [kind,files] of byKind) rows.push({
      taskId:t.id, t, kind, files, title:artifactTypes()[kind]?.label || kind,
    });
  }
  return rows;
}
function renderArtifactCollection() {
  add(B, 'h1', '产物');
  const entries = artifactEntries();
  const mode = renderCollectionMode(B,'artifact');
  const grid = collectionBody(B,'artifact',mode);
  const open = e => { detail={taskId:e.taskId,kind:e.kind};draw(); };
  if (mode === 'list') {
    return renderCollectionTable(grid,'产物列表',[
      {key:'title',label:'名称',sort:true},
      {key:'id',label:'产物标识',type:'id',sort:true},
      {key:'kind',label:'类型',sort:true},
      {key:'published',label:'发布时间',hint:'已记录的发布事件时间，按此设备时区显示。',type:'date',sort:true},
      {key:'state',label:'状态',type:'state',sort:true},
      {key:'action',label:'操作',type:'action'},
    ],entries.map(e=>({
      title:e.title,subtitle:e.t?.issue,
      id:e.adopted ? e.taskId : e.taskId+' / '+e.kind,
      kind:e.adopted ? ({image:'图像',video:'视频',text:'文稿'}[e.kind] || e.kind) : e.kind,
      published:e.t?.published_utc,
      state:e.adopted ? '已采用' : '已发布',
      actionLabel:'打开产物',open:()=>open(e),
    })),'暂无已发布版本。任务候选件不会出现在这里。');
  }
  if (!entries.length) {
    add(B, 'p', '暂无已发布版本。任务候选件不会出现在这里。', 'muted');
    return;
  }
  for (const e of entries) {
    const b = click(grid, '', () => open(e), false, 'gallery-card');
    if (mode === 'gallery' && e.files.some(f=>previewablePath(f.path)))
      queueCardPreview(b,{category:'artifact',id:e.taskId,artifact_kind:e.kind});
    add(b, 'small', e.t ? '交付 ' + e.t.deliverableId + ' · v' + e.t.version : '已采用正式成果');
    add(b, 'strong', e.title);
    if (e.t?.issue) add(b,'small',e.t.issue);
    add(b, 'span', e.files.length + ' 文件', 'badge');
  }
}
function renderArtifactView({taskId,kind}) {
  if(detail?.fromProgress) click(B,'← 返回进度',()=>showPage('progress'));
  click(B, '← 返回产物', () => showPage('artifacts'));
  const entry = artifactEntries().find(e => e.taskId === taskId && e.kind === kind);
  if (!entry) { add(B,'p','此交付结果已不可用。','muted'); return; }
  const {title,t,adopted} = entry;
  const isGLB = f => /\.glb$/i.test(f.path);
  const files = [...entry.files].sort((a,b)=>Number(isGLB(b))-Number(isGLB(a)));
  const section = add(B,'section',undefined,'artifact-reader detail-panel');
  section.dataset.view = 'artifact';
  add(section,'h1',title);
  add(section,'p', t ? '已发布 · v' + t.version : '已采用正式成果','muted');
  const chooser = files.length > 1 ? add(section,'select') : null;
  if (chooser) {
    chooser.setAttribute('aria-label','选择交付文件');
    for (const [i,f] of files.entries()) add(chooser,'option',f.path.split('/').pop()).value=String(i);
  }
  const stage = add(section,'div');
  const downloads = add(section,'div',undefined,'artifact-download');
  const type=artifactTypes()[kind];
  if (t && files.length===2 && type?.artifactView==='image_pair_compare') {
    const compare=add(section,'details',undefined,'artifact-meta');
    add(compare,'summary','对照此交付物的两张图');
    renderArtifactGroup(compare,kind,t,files);
  }
  const display = () => {
    stage.replaceChildren();
    const item = files[Number(chooser?.value || 0)];
    const boundProject = project;
    const fileName = item.path.split('/').pop();
    downloads.replaceChildren();
    const preview = () => tool('studio_artifact_preview',{project:boundProject,task_id:taskId,key:item.key});
    const mount = add(stage,'div',undefined,'artifact-content');
    const path = item.path;
    const isImage = /\.(png|jpe?g|webp)$/i.test(path);
    const isModel = /\.glb$/i.test(path) && !adopted;
    const isText = /\.(md|txt)$/i.test(path);
    const isVideo = adopted && adopted.kind === 'video';
    if (isImage || isModel) {
      const renderer = ARTIFACT_VIEWS[isImage ? 'image_preview' : 'static_glb'];
            renderer(mount,{label:title,files:[item],focus:true},{ add,click,preview:async()=>{
        const r=await preview();
        if (mount.isConnected && (r.image || r.model)) {
          if (Object.hasOwn(hostCapabilities,'downloadFile')) {
            click(downloads,'下载原文件',()=>downloadArtifact(fileName,r));
          } else {
            add(downloads,'small','当前宿主不支持下载，请使用 Nano Studio 本机产物导出。','muted');
          }
        }
        return r;
      }});
    } else if (isText || isVideo) {
      click(mount,isVideo ? '播放已发布视频' : '阅读文稿',async()=>{
        const r=await preview();
        if(r.text !== undefined) add(mount,'pre',r.text,'view-text');
        if(r.video) {
          const v=add(mount,'video'); v.controls=true; v.playsInline=true; v.src=r.video;
        }
      });
    } else add(mount,'p','此文件需用原生工具打开，Nano Studio 不提供交互预览。','muted');
    const info = add(stage,'details',undefined,'artifact-meta');
    add(info,'summary','交付信息');
    if (t) {
      add(info,'p','来源任务：'+t.id+' · 交付 '+t.deliverableId);
      const reviewed = [...(t.reviews || [])].reverse().find(r=>r.action==='approve');
      if (reviewed?.note) add(info,'p','验收说明：'+reviewed.note);
    }
    add(info,'code',path);
    if (!adopted) add(info,'p','无法在线完整下载的文件，可由操作员使用 Nano Studio 已有的本机产物导出。','muted');
  };
  if (chooser) chooser.onchange=display;
  display();
}
