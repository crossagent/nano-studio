// The parser runs offline. Treat raw HTML as text and never fetch embedded resources.
const markdown = module.exports({ html: false });
markdown.renderer.rules.image = (tokens, i) => markdown.utils.escapeHtml(tokens[i].content);
markdown.renderer.rules.link_open = markdown.renderer.rules.link_close = () => '';

function renderDocument(container, path, text) {
  if (typeof text !== 'string') throw Error('未返回文稿内容');
  if (!/\.(md|markdown)$/i.test(path)) return add(container, 'pre', text, 'view-text');
  const article = add(container, 'div', undefined, 'markdown-body');
  article.innerHTML = markdown.render(text.replace(/^\uFEFF/, ''));
  return article;
}

async function loadDocument(container, path, preview) {
  const body = add(container, 'div');
  const status = add(body, 'p', '正在读取文稿…', 'muted');
  try {
    const result = await preview();
    if (result.info) throw Error(result.info);
    renderDocument(body, path, result.text);
    status.remove();
  } catch (error) {
    status.textContent = '读取文稿失败 · ' + error.message;
    click(body, '重试', () => {
      body.remove();
      return loadDocument(container, path, preview);
    });
  }
}
