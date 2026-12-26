// Bind to the version displayed, even if another review begins before the click.
function artifactPreviewArgs(task, item, projectId = project) {
  return {project: projectId, task_id: task.id, path: item.path,
    ...(task.viewValidationId ? {validation_id: task.viewValidationId} : {})};
}

function renderArtifactFile(p, t, a) {
  const d = add(p, 'details');
  add(d, 'summary', a.path);
  add(d, 'code', a.gitCommit ? 'Git · ' + a.gitCommit.slice(0,12) : a.path);
  if (/\.(png|jpe?g|webp)$/i.test(a.path))
    click(d, '查看图片', async () => {
      const r = await tool('studio_artifact_preview', artifactPreviewArgs(t, a));
      (d.querySelector('img') || add(d, 'img')).src = r.image;
    });
  else if (/\.(md|txt)$/i.test(a.path))
    d.ontoggle = () => {
      if (!d.open) return;
      d.ontoggle = null;
      const args = artifactPreviewArgs(t, a);
      return loadDocument(d, a.path, () => tool('studio_artifact_preview', args));
    };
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
    tool('studio_artifact_preview', artifactPreviewArgs(task, item));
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
