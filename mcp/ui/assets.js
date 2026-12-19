function refs(p, map) {
  for (const [n, id] of Object.entries(map)) {
    const t = db.tasks.find((t) => t.id === id);
    const legacy = (db.adoptedSources || []).find((a) => a.id + '@' + a.sha256 === id);
    const [node, order] = n.split(':');
    const d = add(p, 'details');
    add(
      d,
      'summary',
      '第 ' +
        node +
        ' 关 ' +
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
function assets() {
  const adopted = db.adoptedSources || [];
  if (adopted.length) {
    const section = add(B, 'section');
    add(section, 'h2', '项目已采用成果');
    for (const a of adopted) adoptedCard(section, a);
  }
  const publishedTasks = db.tasks.filter((t) => t.published);
  if (!publishedTasks.length && !adopted.length) {
    add(B, 'section', '暂无已发布版本。任务通过验收后，在节点编辑器中发布。');
    return;
  }
  const aTypes = artifactTypes();
  const byType = new Map();
  for (const t of publishedTasks) {
    const taskGroups = new Map();
    for (const a of t.files) {
      if (!a.path.startsWith('Output/')) continue;
      if (!taskGroups.has(a.kind)) taskGroups.set(a.kind, []);
      taskGroups.get(a.kind).push(a);
    }
    for (const [kind, group] of taskGroups.entries()) {
      if (!byType.has(kind)) byType.set(kind, []);
      byType.get(kind).push({ t, files: group });
    }
  }
  for (const [kind, entries] of byType.entries()) {
    const def = aTypes[kind];
    const s = add(B, 'section');
    add(s, 'h2', def ? def.label + ' (' + kind + ')' : kind);
    for (const { t, files } of entries) {
      add(s, 'small', '第 ' + t.step + ' 关 · v' + t.version + ' · ' + t.id);
      renderArtifactGroup(s, kind, t, files);
    }
  }
}
