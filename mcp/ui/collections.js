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


const collectionSort = {};
const sortCollator = new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'});
const compactDate = new Intl.DateTimeFormat('sv-SE',{
  year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',
});
function stableDate(value) {
  if (typeof value !== 'string' || !/T.*(?:Z|[+-]\d\d:\d\d)$/.test(value)) return null;
  const epoch = Date.parse(value);
  return Number.isFinite(epoch) ? epoch : null;
}
function renderCollectionTable(host, label, columns, rows, empty) {
  const category = host.dataset.collection;
  host.replaceChildren();
  host.tabIndex = 0;
  host.setAttribute('role','region');
  host.setAttribute('aria-label',label+'（可横向滚动）');
  const table = add(host,'table',undefined,'collection-table');
  table.setAttribute('aria-label',label);
  const head = add(add(table,'thead'),'tr');
  const headingNodes = columns.map(column => {
    const th = add(head,'th');
    th.setAttribute('scope','col');
    th.dataset.column = column.key;
    if (column.hint) th.title = column.hint;
    if (!column.sort) add(th,'span',column.label);
    else {
      const button = click(th,column.label,() => {
        const previous = collectionSort[category];
        collectionSort[category] = {
          key:column.key,
          dir:previous?.key===column.key ? -previous.dir : (column.type==='date' ? -1 : 1),
        };
        drawRows();
      },false,'collection-sort');
      button.setAttribute('aria-label','按'+column.label+'排序');
    }
    return th;
  });
  const body = add(table,'tbody');
  function drawRows() {
    const sort = collectionSort[category];
    const column = columns.find(c => c.sort && c.key===sort?.key);
    for (const [i, th] of headingNodes.entries()) {
      if (columns[i] === column && column)
        th.setAttribute('aria-sort',sort.dir===1 ? 'ascending' : 'descending');
      else th.removeAttribute('aria-sort');
    }
    const view = column ? [...rows].sort((a,b) => {
      const value = row => column.type==='date' ? stableDate(row[column.key]) : row[column.key];
      const x=value(a), y=value(b);
      if (x == null || x==='' || y == null || y==='') {
        const missing = v => v == null || v==='';
        return Number(missing(x)) - Number(missing(y));
      }
      return sort.dir * (typeof x==='number' && typeof y==='number' ? x-y : sortCollator.compare(x,y));
    }) : rows;
    body.replaceChildren();
    if (!view.length) {
      const cell = add(add(body,'tr'),'td',empty,'muted');
      cell.colSpan = columns.length;
      return;
    }
    for (const row of view) {
      const tr = add(body,'tr');
      for (const col of columns) {
        const cell = add(tr,'td');
        cell.dataset.column = col.key;
        const value = row[col.key];
        if (col.type==='action') {
          const btn = click(cell,row.actionLabel,row.open,false,'list-open');
          btn.setAttribute('aria-label',row.actionLabel+'：'+row.title);
        } else if (col.type==='date') {
          const date = stableDate(value);
          if (date===null) add(cell,'span','—','muted');
          else {
            const stamp = add(cell,'time',compactDate.format(date));
            stamp.dateTime = value;
            stamp.title = value + '（UTC）';
          }
        } else if (col.type==='id') add(cell,'code',value || '—');
        else if (col.type==='state') add(cell,'span',value || '—','badge');
        else if (col.key==='title') {
          add(cell,'strong',value || '—');
          if (row.subtitle) add(cell,'small',row.subtitle,'list-subtitle');
        } else add(cell,'span',value || '—');
      }
    }
  }
  drawRows();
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
