function render(container, { typeId, label, shape, files, props }, { add, click, file, preview }) {
  const card = add(container, 'article');
  const head = add(card, 'header');
  add(head, 'strong', label + ' (' + typeId + ')');
  add(head, 'span', shape + ' · ' + 'markdown_preview', 'badge');
  for (const a of files) file(card, a);
}
