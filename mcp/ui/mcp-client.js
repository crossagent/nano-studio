let id = 0;
const pending = new Map();
const origin = (() => {
  try {
    return document.referrer ? new URL(document.referrer).origin : '*';
  } catch {
    return '*';
  }
})();
function send(x) {
  parent.postMessage({ jsonrpc: '2.0', ...x }, origin === 'null' ? '*' : origin);
}
function rpc(method, params, timeoutMs = 240000) {
  const k = ++id;
  return new Promise((ok, no) => {
    const timer = setTimeout(() => {
      pending.delete(k);
      no(Error('工作台连接超时；请刷新确认任务状态，不要重复提交。'));
    }, timeoutMs);
    pending.set(k, { ok, no, timer });
    send({ id: k, method, params });
  });
}
window.addEventListener('message', (e) => {
  if (e.source !== parent) return;
  const m = e.data || {};
  if (m.jsonrpc !== '2.0') return;
  const p = pending.get(m.id);
  if (!p) return;
  clearTimeout(p.timer);
  pending.delete(m.id);
  if (m.error) p.no(Error(m.error.message));
  else p.ok(m.result);
});
async function tool(name, args = {}, {timeoutMs} = {}) {
  const allowed = ['studio_project_list','studio_project_get','studio_reference_preview','studio_review_list','studio_plan_get',
    'studio_service_list','studio_credential_begin','studio_credential_save',
    'studio_card_preview','studio_artifact_preview','studio_editable_preview',
    'studio_video_candidates','studio_preview_media_read'];
  if (!allowed.includes(name)) throw Error('工作台仅支持查阅、预览和加密凭证录入');
  const params = { name, arguments: args };
  const r = await rpc('tools/call', params, timeoutMs);
  const t = r.content?.find((c) => c.type === 'text')?.text;
  if (r.isError) throw Error(t || '工具执行失败');
  if (r.structuredContent) return r.structuredContent;
  return JSON.parse(t);
}
let hostCapabilities = {};
async function downloadArtifact(name, content) {
  const [mimeType, bytes] = content.model
    ? ['model/gltf-binary',content.model]
    : (/^data:([^;]+);base64,([A-Za-z0-9+/=]+)$/.exec(content.image || '') || []).slice(1);
  if (!mimeType || !bytes || !Object.hasOwn(hostCapabilities,'downloadFile'))
    throw Error('当前宿主不支持下载，请使用 Nano Studio 本机产物导出。');
  const reply = await rpc('ui/download-file',{contents:[{
    uri:'artifact://studio/'+encodeURIComponent(name), mimeType, blob:bytes,
  }]});
  if (reply?.isError) throw Error('宿主没有完成下载，请重试或使用 Nano Studio 本机产物导出。');
}
