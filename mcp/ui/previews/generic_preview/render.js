function render(container, data, { add }) {
  const payload = data.payload || null;
  const wrap = add(container, 'div', undefined, 'preview-generic-wrap');
  if (!payload) {
    add(wrap, 'p', '尚未加载预览内容，点击上方按钮读取当前源。', 'muted');
    return;
  }
  if (payload.text !== undefined) {
    add(wrap, 'pre', payload.text, 'view-text');
  } else if (payload.image) {
    const img = add(wrap, 'img');
    img.alt = data.source || data.label || '预览画面';
    img.style.maxWidth = '100%';
    img.src = payload.image;
  } else {
    add(wrap, 'pre', JSON.stringify(payload, null, 2), 'view-text');
  }
  if (data.mode === 'stage' && payload.provider) {
    add(
      wrap,
      'small',
      '提供者 · ' + payload.provider + (payload.sha256 ? ' · SHA-256 · ' + payload.sha256.slice(0, 12) : ''),
      'muted',
    );
  }
}
