// Form C preview shell: inline preview inside Editor View + dedicated Preview View stage.
const previewCache = new Map();
const previewMediaCache = new Map();

function previewCacheKey(taskId, sourceType, source) {
  return [project, taskId, sourceType, source].join('::');
}

async function loadPreviewMedia(media) {
  if (!media || !media.token) throw Error('缺少临时媒体令牌');
  if (previewMediaCache.has(media.token)) return previewMediaCache.get(media.token);
  const chunks = [];
  let offset = 0;
  let mimeType = media.mimeType || 'application/octet-stream';
  while (true) {
    const res = await tool(
      'studio_preview_media_read',
      { token: media.token, offset, max_bytes: 1572864 },
      { timeoutMs: 120000 },
    );
    const bin = atob(res.dataBase64 || '');
    if (res.offset !== offset || bin.length !== res.length || !res.length)
      throw Error('媒体分块读取异常，请刷新预览');
    const buf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    chunks.push(buf);
    mimeType = res.mimeType || mimeType;
    offset += res.length || 0;
    if (res.eof) break;
  }
  if (offset !== media.bytes) throw Error('媒体不完整，请刷新预览');
  const url = URL.createObjectURL(new Blob(chunks, { type: mimeType }));
  previewMediaCache.set(media.token, url);
  if (previewMediaCache.size > 4) {
    const oldest = previewMediaCache.keys().next().value;
    URL.revokeObjectURL(previewMediaCache.get(oldest));
    previewMediaCache.delete(oldest);
  }
  return url;
}

function renderPreviewParamControls(container, protocol, initialParams = {}) {
  const schema = protocol?.paramsSchema || {};
  const properties = schema.properties || {};
  const props = protocol?.viewProps || {};
  const readers = [];
  let preset;
  let yaw;
  for (const [key, def] of Object.entries(properties)) {
    if (protocol.qualifiedId === 'metahuman/ue_character_preview' && ['fitTarget','fitLayer','poseView','fitStyle','fitPoint'].includes(key)) continue;
    const value = Object.hasOwn(initialParams, key) ? initialParams[key] : def.default;
    if (key === 'yaw' && Array.isArray(props.presetAngles) && props.presetAngles.length) {
      const sel = add(container, 'select');
      yaw = sel;
      sel.setAttribute('aria-label', '预览角度');
      for (const angle of props.presetAngles) add(sel, 'option', angle + '°').value = String(angle);
      sel.value = String(value ?? 0);
      readers.push(() => [key, Number(sel.value)]);
    } else if (key === 'preset' && def.enum?.includes('head_alignment')) {
      preset = add(container, 'select');
      preset.setAttribute('aria-label', '场景模板');
      const labels = { viewport: '通用灰模', scene: '工程相机与材质', head_alignment: '头模对齐叠图' };
      for (const opt of def.enum) add(preset, 'option', labels[opt] || opt).value = opt;
      preset.value = value;
      readers.push(() => [key, preset.value]);
    } else if (Array.isArray(def.enum)) {
      const sel = add(container, 'select');
      sel.setAttribute('aria-label', key);
      for (const opt of def.enum) add(sel, 'option', String(opt)).value = String(opt);
      if (value !== undefined) sel.value = String(value);
      readers.push(() => [key, def.type === 'integer' || def.type === 'number' ? Number(sel.value) : sel.value]);
    } else if (def.type === 'integer' || def.type === 'number') {
      const input = add(container, 'input');
      input.type = 'number';
      input.setAttribute('aria-label', key);
      if (def.minimum !== undefined) input.min = String(def.minimum);
      if (def.maximum !== undefined) input.max = String(def.maximum);
      input.value = String(value ?? 0);
      readers.push(() => [key, Number(input.value)]);
    } else if (def.type === 'boolean') {
      const label = add(container, 'label', undefined, 'row');
      const input = add(label, 'input');
      input.type = 'checkbox';
      input.checked = Boolean(value);
      add(label, 'span', key);
      readers.push(() => [key, Boolean(input.checked)]);
    } else if (def.type === 'array') {
      const input = add(container, 'input');
      input.setAttribute('aria-label', key);
      input.placeholder = key + ' (e.g. 0,10,20)';
      input.value = Array.isArray(value) ? value.join(',') : '';
      readers.push(() => {
        const raw = input.value.trim();
        if (!raw) return null;
        return [key, raw.split(',').map((s) => Number(s.trim())).filter((n) => Number.isFinite(n))];
      });
    } else {
      const input = add(container, 'input');
      input.setAttribute('aria-label', key);
      input.value = value !== undefined ? String(value) : '';
      readers.push(() => [key, input.value]);
    }
  }
  if (preset && yaw) {
    preset.onchange = () => { yaw.hidden = preset.value !== 'viewport'; };
    preset.onchange();
  }
  return () => Object.fromEntries(readers.map((fn) => fn()).filter(Boolean));
}

function mountPreviewRenderer(mount, { protocolId, protocol, mode, source, payload, params }) {
  mount.replaceChildren();
  const viewId = protocol?.previewView;
  const renderer = PREVIEW_VIEWS[viewId] || PREVIEW_VIEWS.generic_preview;
  const data = {
    protocolId,
    label: protocol?.label || protocolId,
    mode,
    source,
    payload,
    params,
    props: protocol?.viewProps || {},
  };
  if (!renderer) {
    add(mount, 'p', '未找到预览展示组件。', 'muted');
    return;
  }
  try {
    renderer(mount, data, { add, click, renderDocument, loadMedia: loadPreviewMedia });
  } catch (error) {
    mount.replaceChildren();
    add(mount, 'p', '预览组件渲染失败：' + error.message, 'muted');
  }
}

function renderInlinePreview(container, { task, source, native, adapterIds }) {
  const types = editableTypes();
  const protocols = previewTypes();
  const box = add(container, 'div', undefined, 'preview-inline-box');
  const controls = add(box, 'div', undefined, 'row');
  let activeAdapter = adapterIds[0];
  let adapterSelect = null;
  if (adapterIds.length > 1) {
    adapterSelect = add(controls, 'select');
    adapterSelect.setAttribute('aria-label', '选择预览适配器');
    for (const id of adapterIds) add(adapterSelect, 'option', types[id]?.label || id).value = id;
    adapterSelect.value = activeAdapter;
  }
  const paramHost = add(controls, 'div', undefined, 'row');
  const actions = add(controls, 'div', undefined, 'row');
  const output = add(box, 'div');

  function drawAdapter() {
    paramHost.replaceChildren();
    actions.replaceChildren();
    output.replaceChildren();
    const typeDef = types[activeAdapter];
    const protocolId = typeDef?.previewSlot?.previewTypeId || '';
    const protocol = protocols[protocolId];
    const cacheKey = previewCacheKey(task.id, activeAdapter, source);
    const cached = previewCache.get(cacheKey) || null;
    const alignment = task.pipeline === 'metahuman' && activeAdapter === 'blender_scene' && task.assetTypeId === 'aligned_model'
      && task.targetGoalIds?.includes('alignment') && /\.blend$/i.test(source);
    const defaults = alignment ? { preset: 'head_alignment' } : {};
    const readParams = renderPreviewParamControls(paramHost, protocol, cached?.params || defaults);
    const renderPayload = (payload) =>
      mountPreviewRenderer(output, {
        protocolId,
        protocol,
        mode: 'inline',
        source,
        payload,
        params: payload?.params || readParams(),
      });
    const documentSource = /\.md$/i.test(source);
    async function loadSource() {
      output.replaceChildren();
      add(output, 'p', '正在生成预览…', 'muted');
      try {
        const params = readParams();
        const result = await tool(
          'studio_editable_preview',
          {
            project,
            asset_id: task.assetId,
            task_id: task.id,
            source_type: activeAdapter,
            source: native ? 'native:' + source : source,
            params,
          },
          { timeoutMs: 500000 },
        );
        previewCache.set(cacheKey, result);
        renderPayload(result);
      } catch (error) {
        output.replaceChildren();
        add(output, 'p', error.message, 'muted');
      }
    }
    if (documentSource) loadSource();
    else if (cached) renderPayload(cached);
    click(actions, documentSource ? '刷新文稿' : source.startsWith('Work/') ? '预览候选视频' : '预览源 · ' + source, loadSource);
    click(actions, '独立预览', () => {
      detail = {
        id: task.id,
        preview: {
          sourceType: activeAdapter,
          source,
          native,
          params: readParams(),
        },
      };
      draw();
    });
  }

  if (adapterSelect) {
    adapterSelect.onchange = () => {
      activeAdapter = adapterSelect.value;
      drawAdapter();
    };
  }
  drawAdapter();
}

function renderPreviewView({ id, preview: targetPreview }) {
  const t = db.tasks.find((row) => row.id === id);
  click(B, '← 返回任务', () => {
    detail = { id };
    draw();
  });
  if (!t) {
    add(B, 'p', '任务已不在当前项目。', 'muted');
    return;
  }
  const typeDef = editableTypes()[targetPreview.sourceType];
  const protocolId = typeDef?.previewSlot?.previewTypeId || '';
  const protocol = previewTypes()[protocolId];
  const panel = add(B, 'section', undefined, 'detail-panel');
  panel.dataset.view = 'preview';
  add(panel, 'small', '独立预览 · ' + (protocol?.label || protocolId || targetPreview.sourceType), 'accent');
  add(panel, 'h1', targetPreview.source);
  add(
    panel,
    'p',
    '资产 ' + t.assetId + ' · 任务 ' + t.id + ' · 适配器 ' + (typeDef?.label || targetPreview.sourceType),
    'muted',
  );
  const cacheKey = previewCacheKey(t.id, targetPreview.sourceType, targetPreview.source);
  const cached = previewCache.get(cacheKey) || null;
  const controls = add(panel, 'div', undefined, 'row');
  const readParams = renderPreviewParamControls(
    controls,
    protocol,
    targetPreview.params || cached?.params || {},
  );
  const stage = add(panel, 'div');
  const drawStage = (payload) =>
    mountPreviewRenderer(stage, {
      protocolId,
      protocol,
      mode: 'stage',
      source: targetPreview.source,
      payload,
      params: payload?.params || readParams(),
    });
  const documentSource = /\.md$/i.test(targetPreview.source);
  async function loadStage() {
    stage.replaceChildren();
    add(stage, 'p', '正在生成预览…', 'muted');
    try {
      const params = readParams();
      const result = await tool(
        'studio_editable_preview',
        {
          project,
          asset_id: t.assetId,
          task_id: t.id,
          source_type: targetPreview.sourceType,
          source: targetPreview.native ? 'native:' + targetPreview.source : targetPreview.source,
          params,
        },
        { timeoutMs: 500000 },
      );
      previewCache.set(cacheKey, result);
      drawStage(result);
    } catch (error) {
      stage.replaceChildren();
      add(stage, 'p', error.message, 'muted');
    }
  }
  click(controls, cached || documentSource ? '刷新预览' : '加载预览', loadStage, false, 'primary');
  if (documentSource) loadStage();
  else drawStage(cached);
}
