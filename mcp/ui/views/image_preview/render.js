function render(container, { typeId, label, shape, files, focus }, { add, click, file, preview }) {
  if (!focus) {
    const card = add(container, 'article');
    const head = add(card, 'header');
    add(head, 'strong', label + ' (' + typeId + ')');
    add(head, 'span', shape + ' · image_preview', 'badge');
    for (const a of files) file(card, a);
    return;
  }
  const stage = add(container,'div',undefined,'artifact-zoom-stage');
  const controls = add(stage,'div',undefined,'row');
  const surface = add(stage,'div',undefined,'artifact-zoom-surface');
  const status = add(surface,'p','正在读取已发布图像…','muted');
  const item = files[0];
  let img, scale=1, fit=1;
  const pct = add(controls,'small');
  const fitScale = () => Math.min(1, Math.max(1,surface.clientWidth - 16) / img.naturalWidth,
    Math.max(1,surface.clientHeight - 16) / img.naturalHeight);
  function size(value) {
    scale = Math.max(fit / 2,Math.min(8,value));
    img.style.width = Math.round(img.naturalWidth * scale)+'px';
    pct.textContent = Math.round(scale*100)+'%';
  }
  const actions = [
    click(controls,'缩小',()=>size(scale/1.25)),
    click(controls,'适应窗口',()=>{fit=fitScale();size(fit);surface.scrollTo(0,0);}),
    click(controls,'放大',()=>size(scale*1.25)),
    click(controls,'原始尺寸',()=>size(1)),
  ];
  for (const button of actions) button.disabled=true;
  const full = add(controls,'button','全屏');
  let fillPanel = false;
  const setFill = (on) => {
    fillPanel = on;
    stage.classList.toggle('viewer-fill',on);
    full.textContent=on?'退出全屏':'全屏';
    if(img?.complete && img.naturalWidth) { fit=fitScale();size(fit); }
  };
  full.onclick=async()=>{
    if(stage.ownerDocument.fullscreenElement===stage) { await stage.ownerDocument.exitFullscreen(); return; }
    if(fillPanel) { setFill(false); return; }
    try {
      if (!stage.ownerDocument.fullscreenEnabled || !stage.requestFullscreen) { setFill(true); return; }
      await stage.requestFullscreen();
    } catch { setFill(true); }
  };
  stage.addEventListener('fullscreenchange',()=>{
    const on = stage.ownerDocument.fullscreenElement===stage;
    full.textContent=on?'退出全屏':'全屏';
    if(img?.complete && img.naturalWidth) { fit=fitScale();size(fit); }
  });
  stage.addEventListener('keydown',e=>{if(e.key==='Escape' && fillPanel)setFill(false);});
  preview(item).then(r=>{
    if(!stage.isConnected) return;
    if(!r.image) throw Error('该文件没有可预览图像');
    img=add(surface,'img');
    img.alt=item.path.split('/').pop() || label;
    img.onload=()=>{
      status.remove(); fit=fitScale();size(fit);
      for(const button of actions)button.disabled=false;
    };
    img.onerror=()=>{img.remove();status.textContent='图像无法解码；交付文件未被更改。';};
    img.src=r.image;
  }).catch(e=>{status.textContent='无法预览：'+e.message;});
}
