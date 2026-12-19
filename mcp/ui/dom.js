function el(tag, txt, cls) {
  const o = document.createElement(tag);
  if (txt !== undefined) o.textContent = txt;
  if (cls) o.className = cls;
  return o;
}
function btn(t, f, cls) {
  const b = el('button', t, cls);
  b.onclick = f;
  return b;
}
const add = (p, tag, t, c) => {
  const n = el(tag, t, c);
  p.append(n);
  return n;
};
function click(p, label, f, on = false, cls = '') {
  const b = btn(label, () => run(f), cls);
  b.dataset.on = on;
  p.append(b);
  return b;
}
async function run(f) {
  if (busy) return;
  busy = true;
  document.body.setAttribute('aria-busy', 'true');
  S.textContent = '';
  try {
    await f();
  } catch (e) {
    S.textContent = e.message;
  } finally {
    busy = false;
    document.body.removeAttribute('aria-busy');
  }
}
