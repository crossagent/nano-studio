function render(container, data, { add, click }) {
  const mode = data.mode || 'inline';
  const payload = data.payload || null;
  const wrap = add(container, 'div', undefined, 'preview-image-wrap preview-mode-' + mode);
  if (!payload || !payload.image) {
    add(wrap, 'p', '尚未加载预览画面，点击上方按钮读取当前源。', 'muted');
    return;
  }
  let fullScale = false;
  const stage = add(wrap, 'div', undefined, 'preview-image-frame');
  const img = add(stage, 'img');
  img.alt = data.source || data.label || '预览画面';
  img.src = payload.image;
  if (mode === 'stage') {
    const bar = add(wrap, 'div', undefined, 'row');
    const toggle = click(bar, '100% 原始尺寸', () => {
      fullScale = !fullScale;
      img.className = fullScale ? 'preview-image-actual' : 'preview-image-fit';
      toggle.textContent = fullScale ? '适应画布' : '100% 原始尺寸';
    });
    img.className = 'preview-image-fit';
    const meta = [];
    if (payload.provider) meta.push('提供者 · ' + payload.provider);
    if (payload.sha256) meta.push('SHA-256 · ' + payload.sha256.slice(0, 12));
    if (payload.params && Object.keys(payload.params).length) {
      meta.push(
        Object.entries(payload.params)
          .map(([k, v]) => k + '=' + v)
          .join(' · '),
      );
    }
    if (meta.length) add(wrap, 'small', meta.join(' · '), 'muted');
  } else {
    img.className = 'preview-image-inline';
  }
}
