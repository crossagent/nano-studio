function renderEditorShell(container, ctx, metaTags) {
  const { typeId, typeDef, target, sources } = ctx;
  const card = add(container, 'article');
  const head = add(card, 'header');
  add(head, 'strong', typeDef.label + ' (' + typeId + ')');
  const badges = add(head, 'div', null, 'row');
  add(badges, 'span', typeDef.editorView || '文件', 'badge');
  for (const tag of metaTags.filter(Boolean)) add(badges, 'span', tag, 'badge');
  add(card, 'small', '允许扩展名 · ' + typeDef.extensions.join(' / '));
  if (sources.length) {
    for (const path of sources) add(card, 'div', path, 'muted');
  } else {
    const box = add(card, 'div', null, 'empty-box');
    add(box, 'b', '空状态 · 待生成或导入源文件');
  }
  if (sources.length) {
    const handoff = add(card,'button','在创作工具中打开（预留）');
    handoff.disabled = true;
  }
}

function renderEditableSection(container, target, rows) {
  const types = editableTypes();
  const selector = rows.length > 1 ? add(container, 'select') : null;
  const body = add(container, 'div');
  if (selector) {
    selector.setAttribute('aria-label', '选择编辑源所属任务');
    for (const t of rows) add(selector, 'option', t.id + ' · ' + t.issue).value = t.id;
    selector.onchange = () => show(rows.find((t) => t.id === selector.value));
  }
  function show(task) {
    body.replaceChildren();
    const { resources, workspaces } = task.taskWorkspace;
    const targets = workspaces.flatMap(w => w.targets);
    const members = resource => targets.filter(t => t.sourceTypes.includes(resource.sourceType));
    add(body, 'small', '任务 ' + task.id);
    const inline = new Map();
    for (const resource of resources) {
      for (const { path, native } of members(resource)) {
        if (native && resource.checkpointPreview && resource.qualifiedId === 'metahuman/ue_project') continue;
        const key = JSON.stringify([path, native]);
        if (!inline.has(key)) inline.set(key, { task, source: path, native, adapterIds: [] });
        inline.get(key).adapterIds.push(resource.sourceType);
      }
    }
    if (!task.viewValidationId) {
      for (const preview of inline.values()) renderInlinePreview(body, preview);
    }
    for (const resource of resources) {
      const typeId = resource.sourceType;
      const typeDef = types[typeId];
      if (!typeDef) {
        add(body, 'p', '未注册的可编辑类型：' + typeId, 'muted');
        continue;
      }
      const sources = members(resource).map(item => item.path);
      if (resources.some(r => r.checkpointPreview) && !resource.checkpointPreview && !sources.length) continue;
      const renderer = EDITOR_VIEWS[typeDef.editorView];
      const mount = add(body, 'div');
      const shell = (tags) => renderEditorShell(mount, { typeId, typeDef, target, sources }, tags);
      if (!renderer) {
        shell(['通用展示']);
        continue;
      }
      try {
        renderer(
          mount,
          { typeId, label: typeDef.label, props: typeDef.viewProps || {}, sources, taskId: task?.id },
          { add, click, shell },
        );
      } catch (error) {
        mount.replaceChildren();
        add(mount, 'small', '编辑器加载失败。' + error.message);
        shell(['通用展示']);
      }
    }
  }
  show(rows[0]);
}
