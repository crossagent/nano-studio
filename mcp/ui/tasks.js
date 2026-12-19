function renderTasks(content, rows, scopeMode, outputIds) {
  const q = add(content, 'section');
  add(q, 'h2', '任务与当前产物');
  if (edit) {
    const a = add(q, 'textarea');
    a.placeholder = '描述要修改的内容和预期验证结果';
    a.value = draft;
    a.oninput = () => (draft = a.value);
    const selectedRefs = referenceChoices(q);
    const scopeFields = {},
      known = db.adoptedSources?.[0]?.scope || {};
    let selectedShots;
    if (scopeMode === 'table' || scopeMode === 'shot') {
      const choices = add(q, 'div', null, 'row');
      for (const [key, label] of [
        ['act', '幕'],
        ['scene', '场'],
        ['shot_table', '镜表 ID'],
        ['shot_table_version', '镜表版本'],
        ['shot', '镜号'],
      ]) {
        if (key === 'shot' && scopeMode === 'table') continue;
        const field = add(choices, 'input');
        field.setAttribute('aria-label', label);
        field.placeholder = label;
        field.maxLength = 64;
        scopeFields[key] = field;
      }
      if (known.act)
        click(q, '填入已采用镜表范围', () => {
          for (const [key, value] of Object.entries(known))
            if (scopeFields[key]) scopeFields[key].value = value;
        });
    }
    if (scopeMode === 'assembly') {
      selectedShots = add(q, 'input');
      selectedShots.setAttribute('aria-label', '剪辑镜头顺序');
      selectedShots.placeholder = '按剪辑顺序输入任务 ID，空格分隔';
      for (const shot of db.shotChoices || [])
        click(q, shot.scope.shot + ' · v' + shot.version, () => {
          const values = selectedShots.value.trim().split(/\s+/).filter(Boolean);
          if (!values.includes(shot.id)) selectedShots.value = [...values, shot.id].join(' ');
        });
    }
    click(
      q,
      '发起人工任务',
      () =>
        change('create', '', {
          reference_ids: selectedRefs(),
          ...(Object.keys(scopeFields).length
            ? {
                scope: Object.fromEntries(
                  Object.entries(scopeFields).map(([key, f]) => [key, f.value.trim()]),
                ),
              }
            : {}),
          ...(selectedShots
            ? { shot_inputs: selectedShots.value.trim().split(/\s+/).filter(Boolean) }
            : {}),
        }),
      false,
      'primary',
    );
    if (!scopeMode && Object.values(db.inputs[step - 1]).includes(null))
      add(q, 'p', '上游尚未发布。可记录任务，发布后可在任务中提取输入。', 'muted');
  } else
    click(q, '进入节点编辑', () => {
      edit = true;
      draw();
    });
  if (!rows.length) add(q, 'p', '当前节点暂无人工任务。', 'muted');
  for (const t of rows) {
    const card = add(q, 'article');
    add(card, 'b', t.state + (t.version ? ' · v' + t.version : '') + '  /  ' + t.id);
    add(card, 'p', t.issue);
    refs(card, t.inputs);
    for (const r of t.reference_inputs || []) add(card, "small", "参考输入："+r.title+" · "+r.input_path);
    for (const r of t.source_members || []) if (r.workspace) add(card,"small","原生编辑工程："+r.workspace);
    if (t.scope) add(card, 'small', Object.values(t.scope).join(' / '));
    if (t.input_blocker) add(card, 'p', t.input_blocker, 'muted');
    if (t.source_error) add(card, 'p', '原生可编辑源不可用：'+t.source_error, 'muted');
    add(card, 'small', '当前可编辑源');
    add(card, 'div', t.source.join(' · ') || '尚未放入源文件');
    add(card, 'code', db.directory + '/Pipeline/' + t.id + '/');
    if (edit)
      add(
        card,
        'p',
        '源文件放入 Source，交付文件按产物类型放入 Output/' +
          outputIds.join('、Output/') +
          '/，验收证据放入 Evidence。提交时按类型形状校验并冻结。',
        'muted',
      );
    if (t.reconstruction || t.migration || t.provenance?.kind === "historical_reconstruction")
      add(card, 'small', '历史工程补录，不代表已验收或发布');
    if (t.working_files) {
      for (const [folder,label] of [['Output','候选交付'],['Evidence','验收依据']]) {
        for (const name of t.working_files[folder] || []) add(card,'div',label+'：'+name,'muted');
      }
    }
    renderTaskFiles(card, t);

    if (edit) renderActions(card, t, project, { add, click, change });
  }
}
