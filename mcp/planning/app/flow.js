// Group checkpoints into columns by longest prerequisite path. The planning
// contract guarantees an acyclic graph, but not a topological input order.
function planGraph(plan, tasks) {
  const nodes = new Map(plan.plan.checkpoints.map(cp =>
    [cp.id, {cp, parents:[], next:[], tasks:[]}]));
  for (const node of nodes.values()) {
    for (const id of node.cp.dependsOn) {
      const parent = nodes.get(id);
      parent.next.push(node);
      node.parents.push(parent);
    }
  }
  for (const t of tasks) {
    if (t.planId === plan.planId && t.aligned) nodes.get(t.checkpoint)?.tasks.push(t);
  }
  const columns = [];
  let passed = 0;
  function depth(node) {
    if (node.depth === undefined) {
      node.depth = node.parents.length ? 1 + Math.max(...node.parents.map(depth)) : 0;
    }
    return node.depth;
  }
  for (const node of nodes.values()) {
    node.passed = node.tasks.some(t => t.state === "success");
    if (node.passed) passed++;
    (columns[depth(node)] ??= []).push(node);
  }
  return {nodes, columns, passed};
}

function checkpointStatus(card, {cp, tasks, parents}) {
  // Task order is creation order. Keep retry history in the disclosure.
  const latest = tasks.at(-1);
  if (latest) {
    statusBadge(card,latest);
    card.title = latest.id+" · "+taskStatus(latest);
    const outstanding = tasks.slice(0,-1).filter(unfinished).length;
    if (outstanding) add(card,"small","另有 "+outstanding+" 项未结");
  } else {
    const blocked = cp.blockedReason || cp.executionRequirement?.criteria === null;
    const text = blocked ? "已阻塞" : parents.some(p => !p.passed) ? "等待前置" : "未开始";
    add(card,"span",text,"state").dataset.state = blocked ? "blocked" : "idle";
  }
}

function showRequirements(panel, cp) {
  const goal = add(panel,"div",undefined,"goal");
  add(goal,"h4","目标");
  add(goal,"p",cp.goal);
  if (cp.blockedReason) add(goal,"p",cp.blockedReason,"warning");
  const standards = add(panel,"div",undefined,"standards");
  for (const [name,req] of [["制作",cp.executionRequirement],["验收",cp.validationRequirement]]) {
    const item = add(standards,"div");
    add(item,"h4",name+"标准");
    if (!req) {
      add(item,"p","仅验收已有产物","meta");
      continue;
    }
    if (req.criteria) {
      const list = add(item,"ol");
      for (const text of req.criteria) add(list,"li",text);
    } else {
      add(item,"p","制作标准缺失，补齐前不可开工","warning");
    }
    for (const file of req.inputs) need(item,name+"输入",file);
  }
  for (const file of cp.outputs) need(panel,"预期交付",file);
}

// HTML buttons keep their natural size and keyboard behavior. SVG only draws
// the dependency edges. Coordinates are relative to the scrolling diagram.
function drawEdges(canvas, edges) {
  const rect = canvas.getBoundingClientRect();
  const vertical = getComputedStyle(canvas).flexDirection === "column";
  const positions = new Map();
  for (const {node,parent} of edges) {
    for (const n of [parent,node]) {
      if (!positions.has(n)) positions.set(n,n.card.getBoundingClientRect());
    }
  }
  const center = r => vertical ? r.left + r.width/2 - rect.left : r.top + r.height/2 - rect.top;
  const xy = (x,y) => vertical ? y+","+x : x+","+y;
  for (const {node,parent,path} of edges) {
    const a = positions.get(parent);
    const b = positions.get(node);
    const start = vertical ? a.bottom - rect.top : a.right - rect.left;
    const end = vertical ? b.top - rect.top : b.left - rect.left;
    const from = center(a);
    const to = center(b);
    const mid = (start+end)/2;
    let d = "M"+xy(start,from);
    if (node.depth === parent.depth+1) {
      d += " C"+xy(mid,from)+" "+xy(mid,to)+" "+xy(end-2,to);
    } else {
      // Bypass intermediate nodes through the outer gutter.
      d += " L"+xy(start+12,from)+" "+xy(start+12,9)+" "+xy(end-15,9)
        +" "+xy(end-15,to)+" "+xy(end-2,to);
    }
    d += " M"+xy(end-7,to-4)+" L"+xy(end-2,to)+" "+xy(end-7,to+4);
    path.setAttribute("d",d);
  }
}

function showPlan(area, plan, tasks, openTasks, observer, names) {
  const {nodes,columns,passed} = planGraph(plan,tasks);
  const group = add(area,"div",undefined,"plan");
  const header = add(group,"div",undefined,"plan-head");
  add(header,"h3","检查点进度");
  add(header,"span","版本 "+plan.version,"version");
  const count = add(header,"div",undefined,"plan-count");
  const bar = add(count,"progress");
  bar.max = nodes.size;
  bar.value = passed;
  bar.setAttribute("aria-label","检查点通过进度");
  add(count,"span","已通过 "+passed+" / "+nodes.size);

  const viewport = add(group,"div",undefined,"flow-scroll");
  viewport.setAttribute("role","group");
  viewport.setAttribute("aria-label",names.plan(plan.planId)+" 检查点流程");
  const canvas = add(viewport,"div",undefined,"flow");
  const panel = add(group,"div",undefined,"cp-body");
  panel.hidden = true;
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("aria-hidden","true");
  svg.classList.add("edges");
  canvas.append(svg);
  const edges = [];
  let selected;

  function select(node) {
    if (selected) selected.card.setAttribute("aria-expanded","false");
    selected = node;
    panel.replaceChildren();
    panel.hidden = !node;
    for (const edge of edges) {
      edge.path.classList.toggle("related",edge.node === node || edge.parent === node);
    }
    if (!node) return;
    node.card.setAttribute("aria-expanded","true");
    const title = add(panel,"div",undefined,"panel-head");
    add(title,"strong",names.checkpoint(plan.planId,node.cp.id));
    add(title,"small","ID: "+node.cp.id);
    button(title,"收起",()=>{ select(null); node.card.focus(); });
    showRequirements(panel,node.cp);
    for (const [label,neighbors] of [["前置",node.parents],["后续",node.next]]) {
      if (!neighbors.length) continue;
      const links = add(panel,"div",undefined,"dependencies");
      add(links,"small",label);
      for (const other of neighbors) button(links,names.checkpoint(plan.planId,other.cp.id),()=>{
        select(other);
        other.card.focus({preventScroll:true});
        other.card.scrollIntoView({block:"nearest",inline:"center"});
      });
    }
    {
      const attempts = add(panel,"div",undefined,"attempts");
      const line = add(attempts,"div",undefined,"panel-head");
      add(line,"h4","关联任务");
      button(line,"在清单中筛选",()=>openTasks({planId:plan.planId, checkpoint:node.cp.id}));
      if (!node.tasks.length) add(attempts,"p","暂无对齐当前标准的任务记录","meta");
      for (const t of node.tasks.slice().reverse()) {
        const link = add(attempts,"a",names.task(t)+" · "+taskStatus(t));
        link.href = "#"+t.id;
        link.title=t.id;
        link.addEventListener("click",event=>{
          // srcdoc fragments can resolve against the host page.
          event.preventDefault();
          openTasks({id:t.id});
        });
        for (const file of Object.values(t.files.artifacts ?? {})) add(attempts,"small",formatFile(file));
      }
    }
  }

  for (const column of columns) {
    const lane = add(canvas,"div",undefined,"lane");
    for (const node of column) {
      const card = node.card = button(lane,"",()=>select(selected === node ? null : node));
      card.className = "checkpoint";
      card.setAttribute("aria-expanded","false");
      const name = add(card,"span",undefined,"cp-name");
      add(name,"strong",names.checkpoint(plan.planId,node.cp.id));
      card.title=node.cp.id;
      if (node.cp.human) add(card,"small","需人工确认","human-gate");
      checkpointStatus(card,node);
      for (const parent of node.parents) {
        const path = document.createElementNS(svg.namespaceURI,"path");
        svg.append(path);
        edges.push({parent,node,path});
      }
    }
  }
  if (!edges.length) canvas.classList.add("independent");
  else {
    canvas.redraw = () => drawEdges(canvas,edges);
    observer.observe(canvas);
  }
}
