// Form C preview shell: inline preview inside Editor View + dedicated Preview View stage.
const previewCache = new Map();

function previewCacheKey(taskId, sourceType, source) {
  return [project, taskId, sourceType, source].join('::');
}

function renderPreviewParamControls(container, protocol, initialParams = {}) {
  const schema = protocol?.paramsSchema || {};
  const properties = schema.properties || {};
  const props = protocol?.viewProps || {};
  const readers = [];
  for (const [key, def] of Object.entries(properties)) {
    const value = Object.hasOwn(initialParams, key) ? initialParams[key] : def.default;
    if (key === 'yaw' && Array.isArray(props.presetAngles) && props.presetAngles.length) {
      const sel = add(container, 'select');
      sel.setAttribute('aria-label', '预览角度');
      for (const angle of props.presetAngles) add(sel, 'option', angle + '°').value = String(angle);
      sel.value = String(value ?? 0);
      readers.push(() => [key, Number(sel.value)]);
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
    } else {
      const input = add(container, 'input');
      input.setAttribute('aria-label', key);
      input.value = value !== undefined ? String(value) : '';
      readers.push(() => [key, input.value]);
    }
  }
  return () => Object.fromEntries(readers.map((fn) => fn()));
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
    renderer(mount, data, { add, click });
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
    const readParams = renderPreviewParamControls(paramHost, protocol, cached?.params || {});
    const renderPayload = (payload) =>
      mountPreviewRenderer(output, {
        protocolId,
        protocol,
        mode: 'inline',
        source,
        payload,
        params: payload?.params || readParams(),
      });
    if (cached) renderPayload(cached);
    click(actions, '预览源 · ' + source, async () => {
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
    });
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
  if (typeDef?.previewSlot) {
    renderServiceSlotRow(panel, typeDef.previewSlot.id, typeDef.previewSlot.title);
  }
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
  click(
    controls,
    cached ? '刷新预览' : '加载预览',
    async () => {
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
    },
    false,
    'primary',
  );
  drawStage(cached);
}
