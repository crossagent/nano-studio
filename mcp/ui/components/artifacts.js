function renderArtifactFile(p, t, a) {
  const d = add(p, 'details');
  add(d, 'summary', a.path);
  add(d, 'code', a.gitCommit ? 'Git · ' + a.gitCommit.slice(0,12) : a.path);
  if (/\.(png|jpe?g|webp)$/i.test(a.path))
    click(d, '查看图片', async () => {
      const r = await tool('studio_artifact_preview', { project, task_id: t.id, path: a.path });
      (d.querySelector('img') || add(d, 'img')).src = r.image;
    });
  else if (/\.(md|txt)$/i.test(a.path))
    click(d, '阅读文稿', async () => {
      const r = await tool('studio_artifact_preview', { project, task_id: t.id, path: a.path });
      const pre = d.querySelector('pre') || add(d, 'pre');
      pre.style.whiteSpace = 'pre-wrap';
      pre.textContent = r.text || '';
    });
}

function renderArtifactGroup(container, typeId, task, files) {
  const typeDef = artifactTypes()[typeId];
  const renderer = typeDef && ARTIFACT_VIEWS[typeDef.artifactView];
  const file = (parent, item) => renderArtifactFile(parent, task, item);
  if (!renderer) {
    for (const item of files) file(container, item);
    return;
  }
  const preview = (item) =>
    tool('studio_artifact_preview', { project, task_id: task.id, path: item.path });
  const { label, shape, viewProps = {} } = typeDef;
  const mount = add(container, 'div');
  try {
    renderer(mount, { typeId, label, shape, props: viewProps, files }, { add, click, file, preview });
  } catch (error) {
    mount.replaceChildren();
    add(mount, 'small', label + ' 视图加载失败，已切换为文件列表。' + error.message);
    for (const item of files) file(mount, item);
  }
}

function renderTaskFiles(container, task) {
  const byKind = new Map(),
    others = [];
  for (const a of task.files || []) {
    if (a.path.startsWith('Output/')) {
      if (!byKind.has(a.kind)) byKind.set(a.kind, []);
      byKind.get(a.kind).push(a);
    } else others.push(a);
  }
  for (const [kind, group] of byKind.entries()) renderArtifactGroup(container, kind, task, group);
  for (const a of others) renderArtifactFile(container, task, a);
}
