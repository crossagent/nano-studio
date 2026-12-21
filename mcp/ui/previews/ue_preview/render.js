function render(container, data, { add, click, loadMedia }) {
  const mode = data.mode || 'inline';
  const payload = data.payload || null;
  const wrap = add(container, 'div', undefined, 'ue-preview-wrap ue-mode-' + mode);
  if (!payload || (!payload.image && !payload.video)) {
    add(wrap, 'p', data.protocolId === 'video_preview' ? '点击加载预览读取原视频。' :
      '尚未加载 Unreal 预览画面，点击上方按钮读取当前源。', 'muted');
    return;
  }

  function renderMeta(host) {
    const items = [];
    if (payload.provider) items.push('提供者 · ' + payload.provider);
    if (payload.sha256) items.push('SHA-256 · ' + payload.sha256.slice(0, 12));
    const tel = payload.telemetry || {};
    if (tel.lighting) items.push('光照 · ' + tel.lighting);
    if (tel.quality) items.push('画质 · ' + tel.quality);
    if (tel.hairStrands !== undefined) items.push(tel.hairStrands ? '发丝' : '发卡');
    if (tel.jawRangeCm !== undefined) items.push('下颌位移 · ' + tel.jawRangeCm + 'cm');
    if (tel.bodyRangeCm !== undefined) items.push('躯干位移 · ' + tel.bodyRangeCm + 'cm');
    if (payload.video) {
      if (payload.video.durationSec !== undefined) items.push(payload.video.durationSec + 's');
      if (payload.video.fps !== undefined) items.push(payload.video.fps + 'fps');
      if (payload.video.hasAudio !== undefined) items.push(payload.video.hasAudio ? '含音轨' : '无音轨');
    }
    if (items.length) add(host, 'small', items.join(' · '), 'muted');
  }

  if (payload.video) {
    const stage = add(wrap, 'div', undefined, 'ue-video-stage');
    const video = add(stage, 'video');
    video.controls = true;
    video.playsInline = true;
    video.preload = 'metadata';
    video.setAttribute('aria-label', data.source || '视频预览');
    video.className = mode === 'stage' ? 'ue-video-fit' : 'ue-video-inline';
    if (payload.poster) video.poster = payload.poster;
    const status = add(wrap, 'p', '正在通过只读临时端点准备视频…', 'muted');
    video.onerror = () => { status.textContent = '视频解码失败，请检查文件或宿主的 MP4 编解码支持。'; };
    if (typeof loadMedia === 'function' && payload.video.token) {
      loadMedia(payload.video)
        .then((blobUrl) => {
          video.src = blobUrl;
          status.textContent = '原视频 · ' + (payload.video.bytes / 1048576).toFixed(2) + ' MB';
        })
        .catch((err) => {
          status.textContent = '视频加载失败：' + (err && err.message ? err.message : String(err));
        });
    } else if (payload.video.url) {
      video.src = payload.video.url;
      status.textContent = '已绑定只读临时地址：' + payload.video.url;
    }
    if (payload.contactSheet) {
      let showSheet = mode === 'stage';
      const sheetWrap = add(wrap, 'div', undefined, 'ue-sheet-wrap');
      const sheetImg = add(sheetWrap, 'img');
      sheetImg.alt = '关键帧拼图';
      sheetImg.className = 'ue-image-fit';
      sheetImg.src = payload.contactSheet;
      sheetWrap.style.display = showSheet ? 'block' : 'none';
      const toggle = click(wrap, showSheet ? '隐藏关键帧拼图' : '显示关键帧拼图', () => {
        showSheet = !showSheet;
        sheetWrap.style.display = showSheet ? 'block' : 'none';
        toggle.textContent = showSheet ? '隐藏关键帧拼图' : '显示关键帧拼图';
      });
    }
    renderMeta(wrap);
    return;
  }

  let fullScale = false;
  const stage = add(wrap, 'div', undefined, 'ue-image-frame');
  const img = add(stage, 'img');
  img.alt = data.source || data.label || 'Unreal 预览画面';
  img.src = payload.image;
  img.className = mode === 'stage' ? 'ue-image-fit' : 'ue-image-inline';
  if (mode === 'stage') {
    const bar = add(wrap, 'div', undefined, 'row');
    const toggle = click(bar, '100% 原始尺寸', () => {
      fullScale = !fullScale;
      img.className = fullScale ? 'ue-image-actual' : 'ue-image-fit';
      toggle.textContent = fullScale ? '适应画布' : '100% 原始尺寸';
    });
  }
  renderMeta(wrap);
}
