function referenceGallery() {
  const section=add(B,'section');
  add(section,'h2','项目参考资料');
  const refs=db.references || [];
  if (db.reference_error) add(section,"p","参考目录无法读取："+db.reference_error,"muted");
  else if (!refs.length) add(section,'p','尚未登记参考资料。参考与任务交付分开管理。','muted');
  const gallery=add(section,'div',undefined,'studio-gallery');
  for (const r of refs) {
    const card=add(gallery,'article');
    add(card,'strong',r.title); add(card,'small',[r.category,r.extension,r.id].filter(Boolean).join(' · '));
    if (r.description) add(card,'p',r.description);
    if (r.origin) add(card,'p','来源：'+r.origin);
    add(card,'code',r.path);
    const uses=db.tasks.filter(t=>(t.reference_inputs||[]).some(input=>input.id===r.id));
    add(card,'small',uses.length ? '引用任务：'+uses.map(t=>t.id).join('、') : '暂无任务引用');
    const preview=add(card,'div');
    if (r.available === false) { add(card,'p','文件不可用，请核对项目内登记位置。','muted'); continue; }
    click(card,'预览参考',async()=>{
      const result=await tool('studio_reference_preview',{project,reference_id:r.id});
      preview.replaceChildren();
      if(result.image) { const image=add(preview,'img'); image.alt=r.title; image.src=result.image; image.style.maxWidth='100%'; }
      else add(preview,'pre',result.text ?? result.info ?? '暂无预览');
    });
  }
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
