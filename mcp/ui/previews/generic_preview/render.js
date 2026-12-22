function render(container, data, { add, loadMedia, renderDocument }) {
  const payload = data.payload || null;
  const wrap = add(container, 'div', undefined, 'preview-generic-wrap');
  if (!payload) {
    add(wrap, 'p', '尚未加载预览内容，点击上方按钮读取当前源。', 'muted');
    return;
  }
  if (payload.text !== undefined) {
    renderDocument(wrap, data.source || payload.source, payload.text);
  } else if (payload.video || payload.audio) {
    const player = add(wrap, payload.video ? 'video' : 'audio');
    player.controls = true;
    player.playsInline = true;
    player.preload = 'metadata';
    player.setAttribute('aria-label', data.source || '媒体预览');
    player.style.maxWidth = '100%';
    player.onerror = () => add(wrap, 'p', '媒体解码失败，请检查源文件或宿主编解码支持。');
    loadMedia(payload.video || payload.audio).then(url => { player.src = url; })
      .catch(err => add(wrap, 'p', '媒体加载失败 · ' + err.message));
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
      '提供者 · ' + payload.provider + (payload.source ? ' · 来源 · ' + payload.source : ''),
      'muted',
    );
  }
}
