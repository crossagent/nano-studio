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
    const paths = task?.source || [];
    if (task) add(body, 'small', '任务 ' + task.id);
    const matchingAdapters = (path) =>
      target.editable.filter((tid) => {
        const def = types[tid];
        return def && def.extensions.some((ext) => path.toLowerCase().endsWith(ext));
      });
    if (task && paths.length) {
      const seen = new Set();
      for (const path of paths) {
        if (seen.has(path)) continue;
        seen.add(path);
        const adapterIds = matchingAdapters(path);
        if (!adapterIds.length) continue;
        const native = Boolean(task.source_members?.some((item) => item.path === path));
        renderInlinePreview(body, { task, source: path, native, adapterIds });
      }
    }
    for (const typeId of target.editable) {
      const typeDef = types[typeId];
      if (!typeDef) {
        add(body, 'p', '未注册的可编辑类型：' + typeId, 'muted');
        continue;
      }
      const sources = paths.filter((path) =>
        typeDef.extensions.some((ext) => path.toLowerCase().endsWith(ext)),
      );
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
