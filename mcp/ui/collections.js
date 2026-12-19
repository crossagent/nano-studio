// Collection mode and transport are independent of the detail routes.
const modeDefaults = { reference: 'gallery', task: 'list', artifact: 'gallery' };
const rememberedMode = {};
function collectionMode(category) {
  if (rememberedMode[category]) return rememberedMode[category];
  try {
    const mode = localStorage.getItem('studio.collection.v1.' + category);
    if (mode === 'gallery' || mode === 'list') return mode;
  } catch { /* Some App Hosts sandbox storage. */ }
  return modeDefaults[category];
}
function renderCollectionMode(container, category, onChange = draw) {
  const mode = collectionMode(category);
  const group = add(container,'div',undefined,'row collection-mode-controls');
  group.setAttribute('role','group');
  group.setAttribute('aria-label','展示方式');
  for (const [value,label] of [['gallery','画廊'],['list','列表']]) {
    const button = click(group,label,()=>{
      if (mode === value) return;
      rememberedMode[category] = value;
      try { localStorage.setItem('studio.collection.v1.' + category,value); } catch {}
      onChange();
    },mode===value);
    button.setAttribute('aria-pressed',String(mode===value));
  }
  return mode;
}
function collectionBody(container, category, mode) {
  const grid = add(container,'div',undefined,mode==='gallery' ? 'studio-gallery' : 'studio-list');
  grid.dataset.collection = category;
  grid.dataset.mode = mode;
  return grid;
}

const thumbnailEntries = new WeakMap();
const thumbnailQueue = new Set(), thumbnailWatch = new Map();
let thumbnailInFlight = 0;
const thumbnailObserver = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(events => {
  for (const event of events) {
    const item = thumbnailWatch.get(event.target);
    if (!item) continue;
    if (event.isIntersecting) thumbnailQueue.add(item);
    else thumbnailQueue.delete(item);
  }
  drainThumbnails();
});
function resetCardPreviewQueue() {
  thumbnailObserver?.disconnect();
  thumbnailWatch.clear();
  thumbnailQueue.clear();
}
function removeCardPreview(target) {
  const card = target.parentElement;
  if (!card) return;
  thumbnailObserver?.unobserve(card);
  const item = thumbnailWatch.get(card);
  if (item) thumbnailQueue.delete(item);
  thumbnailWatch.delete(card);
}
function setCardPreview(target, result) {
  if (!target.isConnected || !result?.image || result.image.length > 34000 ||
    !/^data:image\/(?:webp|png);base64,/.test(result.image)) return;
  const image = add(target,'img');
  image.alt = result.label;
  image.src = result.image;
  image.decoding = 'async';
  add(target,'small',result.label);
  target.classList.add('card-preview-ready');
}
function drainThumbnails() {
  while (thumbnailInFlight < 2 && thumbnailQueue.size) {
    const item = thumbnailQueue.values().next().value;
    removeCardPreview(item.target);
    if (!item.target.isConnected) continue;
    const {target,expected,params,key,cache} = item;
    if (cache.has(key)) { setCardPreview(target,cache.get(key)); continue; }
    ++thumbnailInFlight;
    tool('studio_card_preview',{ project:expected,...params },{timeoutMs:12000})
      .then(result => {
        if (result?.image && cache.size < 96) cache.set(key,result);
        setCardPreview(target,result);
      })
      .catch(()=>{/* A slow or unsupported thumbnail must not block the collection. */})
      .finally(()=>{--thumbnailInFlight;drainThumbnails();});
  }
}
const previewablePath = path => /\.(?:png|jpe?g|webp|glb|mp4|mov|mkv|webm)$/i.test(path || '');
function queueCardPreview(container, params) {
  // Reserve geometry immediately; only a generated frame adds actual content and a label.
  const target = add(container,'span',undefined,'card-preview');
  if (!thumbnailObserver) return;
  const snapshot = db, expected = project;
  if (!thumbnailEntries.has(snapshot)) thumbnailEntries.set(snapshot,new Map());
  const cache = thumbnailEntries.get(snapshot), key = JSON.stringify(params);
  if (cache.has(key)) { setCardPreview(target,cache.get(key)); return; }
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if (!target.isConnected || expected !== project || snapshot !== db) return;
    thumbnailWatch.set(container,{target,expected,params,key,cache});
    thumbnailObserver.observe(container);
  }));
}
