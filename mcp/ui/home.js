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
      async () => {
        project = name;
        step = 1;
        referenceTab = edit = delivery = false;
        draft = '';
        await load();
      },
      false,
      'primary',
    );
  }
  const p = add(B, 'section');
  add(p, 'h2', '新建项目');
  const row = add(p, 'div', null, 'row'),
    name = add(row, 'input');
  name.placeholder = '项目名称';
  const intro = add(row, 'input');
  intro.placeholder = '项目简介';
  const template = add(row, 'select'),
    directory = add(row, 'select'),
    choices = add(p, 'div');
  template.setAttribute('aria-label', '流程');
  directory.setAttribute('aria-label', '项目根目录');
  for (const key of db.pipelines) add(template, 'option', key).value = key;
  for (const [prefix, root] of Object.entries(db.roots))
    add(directory, 'option', root.path).value = prefix;
  template.onchange = () => {
    choices.replaceChildren();
    for (const [key, text] of Object.entries(db.options[template.value] || {})) {
      const label = add(choices, 'label'),
        box = add(label, 'input');
      box.type = 'checkbox';
      box.value = key;
      label.append(' ' + text);
    }
  };
  directory.onchange = () => {
    template.value = db.roots[directory.value].default;
    template.onchange();
  };
  directory.onchange();
  click(p, '创建项目', async () => {
    await tool('studio_project_init', {
      name: name.value.trim(),
      description: intro.value.trim(),
      prefix: directory.value,
      template: template.value,
      enabled: Array.from(choices.querySelectorAll('input:checked'), (b) => b.value),
    });
    await load();
  });
}
