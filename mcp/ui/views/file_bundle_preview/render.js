function render(container, { typeId, label, shape, files, props }, { add, click, file, preview }) {
  const card = add(container, 'article');
  const head = add(card, 'header');
  add(head, 'strong', label + ' (' + typeId + ')');
  add(head, 'span', (props.category || shape) + ' · ' + files.length + ' 文件', 'badge');
  for (const a of files) file(card, a);
}
