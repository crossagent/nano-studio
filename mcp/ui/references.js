function renderReferenceCollection() {
  const section = add(B, 'section');
  add(section, 'h2', '项目参考资料');
  const refs = db.references || [];
  if (db.reference_error) add(section, 'p', '参考目录无法读取：' + db.reference_error, 'muted');
  else if (!refs.length)
    add(section, 'p', '尚未登记参考资料。参考与任务交付分开管理。', 'muted');
  const mode = renderCollectionMode(section, 'reference');
  const gallery = collectionBody(section, 'reference', mode);
  const open = reference => { detail = {id:reference.id}; draw(); };
  if (mode === 'list') {
    return renderCollectionTable(gallery,'参考列表',[
      {key:'title',label:'名称',sort:true},
      {key:'id',label:'参考 ID',type:'id',sort:true},
      {key:'format',label:'类型',sort:true},
      {key:'origin',label:'来源'},
      {key:'updated',label:'文件更新',hint:'登记的参考文件修改时间，按此设备时区显示。',type:'date',sort:true},
      {key:'action',label:'操作',type:'action'},
    ],refs.map(reference=>({
      title:reference.title, id:reference.id, updated:reference.file_modified_utc,
      subtitle:reference.available===false ? '文件不可用' : reference.category,
      format:reference.extension?.slice(1).toUpperCase(),origin:reference.origin,
      actionLabel:'打开参考',open:()=>open(reference),
    })),'尚未登记参考资料。');
  }
  for (const reference of refs) {
    const card = add(gallery, 'article');
    if (mode === 'gallery' && reference.available !== false && previewablePath(reference.path))
      queueCardPreview(card,{ category:'reference', id:reference.id });
    add(card, 'strong', reference.title);
    renderReferenceMetadata(card, reference);
    click(card, '打开参考', () => open(reference));
  }
}

function renderReferenceMetadata(container, reference) {
  add(container, 'small', [reference.category, reference.extension, reference.id].filter(Boolean).join(' · '));
  if (reference.description) add(container, 'p', reference.description);
  if (reference.origin) add(container, 'p', '来源：' + reference.origin);
  add(container, 'code', reference.path);
  const uses = db.tasks.filter(t => (t.reference_inputs || []).some(input => input.id === reference.id));
  add(container, 'small', uses.length ? '引用任务：' + uses.map(t => t.id).join('、') : '暂无任务引用');
  if (reference.available === false)
    add(container, 'p', '文件不可用，请核对项目内登记位置。', 'muted');
}

function renderReferenceView({ id }) {
  click(B, '← 返回参考', () => showPage('references'));
  const section = add(B, 'section', undefined, 'detail-panel');
  section.dataset.view = 'reference';
  const reference = (db.references || []).find(r => r.id === id);
  if (!reference) {
    add(section, 'p', db.reference_error || '参考资料已不在当前项目。', 'muted');
    return;
  }
  add(section, 'h1', reference.title);
  if (reference.available !== false) {
    const content = add(section, 'div');
    const status = add(content, 'p', '正在读取参考资料…', 'muted');
    const selectedProject = project;
    tool('studio_reference_preview', { project: selectedProject, reference_id: id })
      .then(result => {
        if (!content.isConnected) return;
        status.remove();
        if (result.image) {
          const image = add(content, 'img');
          image.alt = reference.title;
          image.src = result.image;
        } else if (result.text !== undefined) add(content, 'pre', result.text, 'view-text');
        else add(content, 'p', result.info || '此文件暂不可在线查看。', 'muted');
      })
      .catch(error => {
        if (content.isConnected) status.textContent = '参考资料无法读取：' + error.message;
      });
  }
  renderReferenceMetadata(section, reference);
}

function referenceChoices(container) {
  const inputs=[];
  if ((db.references||[]).length) {
    const field=add(container,'fieldset');
    add(field,'legend','本次实际使用的项目参考（可多选）');
    for (const r of db.references) {
      const label=add(field,'label'), box=add(label,'input');
      box.type='checkbox'; box.value=r.id; box.disabled=r.available===false;
      add(label,'span',r.title+(box.disabled?'（文件不可用）':'')); inputs.push(box);
    }
  }
  return ()=>inputs.filter(x=>x.checked).map(x=>x.value);
}
