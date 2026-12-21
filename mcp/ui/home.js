function home() {
  add(B, 'h1', '选择项目');
  add(B, 'p', '按项目加载流程，任务和交付保存在各自目录。', 'muted');
  click(B, '刷新项目列表', load);
  for (const [key, message] of Object.entries(db.errors)) add(B, 'p', key + ' · ' + message, 'muted');
  for (const [name, info] of Object.entries(db.projects)) {
    const p = add(B, 'section');
    add(p, 'h2', name);
    add(p, 'small', info.pipeline, 'accent');
    if (info.name !== name.split('/').pop()) add(p, 'p', info.name);
    add(p, 'p', info.description, 'muted');
    click(
      p,
      '打开工作台 →',
      () => selectProject(name),
      false,
      'primary',
    );
  }
}
