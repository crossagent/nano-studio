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
function rpc(method, params) {
  const k = ++id;
  return new Promise((ok, no) => {
    const timer = setTimeout(() => {
      pending.delete(k);
      no(Error('工作台连接超时；请刷新确认任务状态，不要重复提交。'));
    }, 240000);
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
async function tool(name, args = {}) {
  const params = { name, arguments: args };
  const r = await rpc('tools/call', params);
  const t = r.content?.find((c) => c.type === 'text')?.text;
  if (r.isError) throw Error(t || '工具执行失败');
  if (r.structuredContent) return r.structuredContent;
  return JSON.parse(t);
}
async function change(action, task_id = '', extra = {}) {
  if (action === 'create') {
    await tool('studio_task_create', { project, step, issue: draft, ...extra });
    draft = '';
  } else if (action === 'prepare') await tool('studio_task_pull_inputs', { project, step, task_id });
  else if (action === 'submit') await tool('studio_task_submit', { project, step, task_id });
  else if (action === 'approve' || action === 'reject')
    await tool('studio_task_review', { project, step, task_id, decision: action, ...extra });
  else if (action === 'publish') await tool('studio_task_publish', { project, step, task_id });
  else throw Error('不支持的任务操作 ' + action);
  await load();
}
