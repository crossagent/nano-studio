function render(container, { typeId, label, shape, files, props }, { add, click, file, preview }) {
  const card = add(container, 'article');
  const head = add(card, 'header');
  add(head, 'strong', label + ' (' + typeId + ')');
  add(head, 'span', 'PAIR · ' + files.length + ' 文件 · ' + 'image_pair_compare', 'badge');
  const modes = Array.isArray(props.modes) ? props.modes : ['side-by-side', 'overlay'];
  const labels =
    Array.isArray(props.labels) && props.labels.length === 2 ? props.labels : ['图像 A', '图像 B'];
  if (files.length === 2) {
    const stage = add(card, 'div');
    let mode = modes.includes('side-by-side') ? 'side-by-side' : 'overlay',
      loaded = null;
    const renderCompare = () => {
      if (!loaded) return;
      stage.replaceChildren();
      const ctrl = add(stage, 'div', null, 'row');
      if (modes.includes('side-by-side'))
        click(
          ctrl,
          '并排对比',
          () => {
            mode = 'side-by-side';
            renderCompare();
          },
          mode === 'side-by-side',
        );
      if (modes.includes('overlay'))
        click(
          ctrl,
          '叠图对比',
          () => {
            mode = 'overlay';
            renderCompare();
          },
          mode === 'overlay',
        );
      if (mode === 'side-by-side') {
        const g = add(stage, 'div', null, 'pair-grid');
        loaded.forEach((src, idx) => {
          const cell = add(g, 'div', null, 'pair-cell');
          add(cell, 'small', labels[idx] + ' · ' + files[idx].path.split('/').pop());
          const img = add(cell, 'img');
          img.src = src;
          img.alt = labels[idx];
        });
      } else {
        const wrap = add(stage, 'div', null, 'pair-overlay');
        const base = add(wrap, 'img');
        base.src = loaded[0];
        base.alt = labels[0];
        const top = add(wrap, 'img', undefined, 'top');
        top.src = loaded[1];
        top.alt = labels[1];
        top.style.opacity = '0.5';
        const sliderRow = add(stage, 'div', null, 'row');
        add(sliderRow, 'small', labels[0]);
        const slider = add(sliderRow, 'input');
        slider.type = 'range';
        slider.min = '0';
        slider.max = '100';
        slider.value = '50';
        slider.oninput = () => {
          top.style.opacity = String(+slider.value / 100);
        };
        add(sliderRow, 'small', labels[1]);
      }
    };
    click(
      card,
      '加载双图对比',
      async () => {
        const [r0, r1] = await Promise.all(files.map(preview));
        if (!r0.image || !r1.image) throw Error('两份文件都必须是可预览图像');
        loaded = [r0.image, r1.image];
        renderCompare();
      },
      false,
      'primary',
    );
  }
  for (const a of files) file(card, a);
}
