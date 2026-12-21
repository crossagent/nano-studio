function render(container, data, { add, click }) {
  const mode = data.mode || 'inline';
  const payload = data.payload || null;
  const wrap = add(container, 'div', undefined, 'preview-image-wrap preview-mode-' + mode);
  if (!payload || !payload.image) {
    add(wrap, 'p', '尚未加载预览画面，点击上方按钮读取当前源。', 'muted');
    return;
  }
  const alignment = payload.params?.preset === 'head_alignment' && payload.scene;
  if (alignment) {
    add(wrap, 'strong', '头模对齐 · 同机位正交叠图');
    const legend = add(wrap, 'div', undefined, 'row');
    add(legend, 'span', '● 外部头模', 'alignment-external');
    add(legend, 'span', '● UE 参考头 LOD0', 'alignment-reference');
  }
  let fullScale = false;
  const stage = add(wrap, 'div', undefined, 'preview-image-frame');
  const img = add(stage, 'img');
  img.alt = data.source || data.label || '预览画面';
  img.src = payload.image;
  if (alignment) {
    img.alt = '外部头模与 UE 默认参考头的正交叠图';
    for (const mesh of alignment.meshes) {
      const ok = mesh.pivot.every(v => v === 0) && mesh.scale.every(v => v === 1);
      const line = mesh.name + ' · ' + mesh.vertices + ' 顶点 · Pivot (' + mesh.pivot.join(', ')
        + ') · Scale (' + mesh.scale.join(', ') + ')';
      add(wrap, 'small', ok ? line : '需复核 · ' + line, ok ? 'muted' : 'alignment-warning');
    }
  }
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
          .filter(([key]) => key !== "yaw" || !payload.params.preset || payload.params.preset === "viewport")
          .map(([k, v]) => k + '=' + v)
          .join(' · '),
      );
    }
    if (meta.length) add(wrap, 'small', meta.join(' · '), 'muted');
  } else {
    img.className = 'preview-image-inline';
  }
}
