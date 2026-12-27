"use strict";
const root=document.querySelector("main");
const embedded=document.getElementById("snapshot");
function add(parent,kind,text,cls) {
  const node=document.createElement(kind);
  if(text!==undefined)node.textContent=text;
  if(cls)node.className=cls;
  parent.append(node);
  return node;
}
function row(parent,headline,tag){
  const line=add(parent,"div",undefined,"row");
  add(line,"h3",headline);
  add(line,"span",tag,"tag");
}
function context(c){return [c.harness,c.scope,c.session].join(" / ");}
const labels={discussion:"讨论",work:"工作",validation:"验收"};
function formatFile(f){return f.repository+" / "+f.file+(f.version?" @ "+f.version:"");}
function levels(a){return Object.entries(a).map(([k,v])=>k+" L"+v).join("、")||"未报告";}
function button(parent,title,action,active) {
  const b=add(parent,"button",title);
  b.type="button";
  if(active!==undefined)b.setAttribute("aria-pressed",String(active));
  b.addEventListener("click",action);
}
const snapshot=embedded?JSON.parse(embedded.textContent):null;
let nextId=10, pending=null;
function openProject(project){
  if(embedded){
    const selected=snapshot.projects.find(item=>item.project===project);
    if(selected)render({...selected,projects:snapshot.projects});
    return;
  }
  pending=++nextId;
  send({id:pending,method:"tools/call",params:{name:"studio_workbench_open",arguments:project?{project}:{}}});
}
function settings(info,role){
  const cards=add(root,"section");
  const profiles=info.settings.profiles.filter(p=>p.capabilities[role]);
  add(cards,"h1",role==="work"?"Working Agent":"Validation Agent");
  add(cards,"p","静态能力与使用规则。执行安排由外部决定。","meta");
  if(!profiles.length)add(cards,"p","尚未配置此角色。");
  for(const p of profiles){
    const box=add(cards,"article");
    row(box,p.label,p.id);
    add(box,"p",levels(p.capabilities[role]));
    add(box,"small",p.rules[role]);
  }
}
const active=t=>["active","pending","human","rejected"].includes(t.state);
const stateLabels = {
  active:"待制作", pending:"待验收", human:"待人工确认", rejected:"待调度决定",
  success:"通过", fail:"未通过", historical:"历史记录"
};
function phase(task) {
  const label = task.state === "rejected" ? "未获批准，待调度决定" : stateLabels[task.state];
  return (label || task.state)+" · "+task.state;
}

// A Plan is a DAG. Attach each checkpoint to its deepest prerequisite for
// display, and keep every edge available as a link at a join.
function planTree(checkpoints) {
  const nodes = new Map(checkpoints.map(cp => [cp.id, {cp, children:[], tasks:[]}]));
  const roots = [];
  function depth(node) {
    if (node.depth === undefined) {
      node.depth = node.parents.length ? 1 + Math.max(...node.parents.map(depth)) : 0;
    }
    return node.depth;
  }
  for (const node of nodes.values()) {
    node.parents = node.cp.dependsOn.map(id => nodes.get(id));
  }
  for (const node of nodes.values()) {
    const parent = node.parents.find(p => depth(p) === depth(node) - 1);
    (parent ? parent.children : roots).push(node);
  }
  return {nodes, roots};
}

function showStatus(summary, node) {
  const {cp, tasks, parents} = node;
  // The store orders tasks by creation. Retry history belongs in the
  // disclosure, while other outstanding attempts must remain visible.
  const latest = tasks.at(-1);
  if (latest) {
    const label = add(summary,"span",latest.id,"task-ref");
    label.title = latest.id;
    const outstanding = tasks.slice(0,-1).filter(active);
    if (outstanding.length) add(summary,"small","另有 "+outstanding.length+" 项未结");
    const badge = add(summary,"span",stateLabels[latest.state] || latest.state,"state");
    badge.dataset.state = latest.state;
  } else {
    const blocked = cp.blockedReason || cp.executionRequirement?.criteria === null;
    const text = blocked ? "已阻塞" : parents.some(p => !p.passed) ? "等待前置" : "未开始";
    add(summary,"span",text,"state").dataset.state = blocked ? "blocked" : "idle";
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
    add(item,"small",name+"能力 · "+req.ability+" · 等级 "+req.abilityLevel);
    for (const file of req.inputs) need(item,name+"输入",file);
  }
  for (const file of cp.outputs) need(panel,"预期交付",file);
}

function showPlan(area, plan, tasks) {
  const {nodes, roots} = planTree(plan.plan.checkpoints);
  for (const task of tasks) {
    if (task.planId === plan.planId && task.aligned) nodes.get(task.checkpoint)?.tasks.push(task);
  }
  let passed = 0;
  for (const node of nodes.values()) {
    node.passed = node.tasks.some(t => t.state === "success");
    if (node.passed) passed++;
  }

  const group = add(area,"div",undefined,"plan");
  const header = add(group,"div",undefined,"plan-head");
  add(header,"h3",plan.planId);
  add(header,"span","Plan v"+plan.version,"version");
  const count = add(header,"div",undefined,"plan-count");
  const bar = add(count,"progress");
  bar.max = nodes.size;
  bar.value = passed;
  bar.setAttribute("aria-label","检查点通过进度");
  add(count,"span","已通过 "+passed+" / "+nodes.size);

  // Limit indentation on narrow hosts, but keep explicit parent links past the limit.
  const maxIndent = 5;
  function branch(container, children, level) {
    const list = add(container,"ul",undefined,"branches");
    if (level >= maxIndent) list.classList.add("deep");
    for (const node of children) {
      const {cp,parents,tasks} = node;
      const li = add(list,"li");
      const details = add(li,"details",undefined,"checkpoint");
      const summary = add(details,"summary");
      node.summary = summary;
      add(summary,"strong",cp.id);
      if (cp.human) add(summary,"span","需人工确认","human-gate");
      showStatus(summary,node);

      const panel = add(details,"div",undefined,"cp-body");
      showRequirements(panel,cp);
      if (tasks.length) {
        const attempts = add(panel,"div",undefined,"attempts");
        add(attempts,"h4","关联任务");
        for (const t of tasks.slice().reverse()) {
          const link = add(attempts,"a",t.id+" · "+phase(t));
          link.href = "#"+t.id;
          for (const file of Object.values(t.files.artifacts ?? {})) {
            add(attempts,"small",formatFile(file));
          }
          link.addEventListener("click",event => {
            const record = revealTask(t.id);
            // A fragment in a host-provided srcdoc can resolve to the parent URL.
            if (!embedded && record) {
              event.preventDefault();
              record.querySelector("summary").focus({preventScroll:true});
              record.scrollIntoView({block:"start"});
            }
          });
        }
      }
      if (parents.length > 1 || level >= maxIndent) {
        const links = add(li,"div",undefined,"dependencies");
        add(links,"small","前置");
        for (const p of parents) {
          button(links,p.cp.id,()=>{
            p.summary.parentElement.open = true;
            p.summary.focus({preventScroll:true});
            p.summary.scrollIntoView({block:"center"});
          });
        }
      }
      if (node.children.length) branch(li,node.children,level+1);
    }
  }
  branch(group,roots,0);
}

function revealTask(id) {
  const record = document.getElementById(id);
  if (record) record.querySelector("details").open = true;
  return record;
}

function render(info,tab=info.project?"overview":"home"){
  root.replaceChildren();
  const nav=add(root,"nav");
  const tabs=[["home","Projects"]];
  if(info.settings)tabs.push(["work","Working Agent"],["validation","Validation Agent"]);
  if(info.project)tabs.splice(1,0,["overview","项目进度"],["repositories","Project Settings"]);
  for(const [key,label] of tabs)button(nav,label,()=>render(info,key),tab===key);
  button(nav,"刷新",()=>embedded?location.reload():openProject(info.project));
  if(tab==="home"){
    add(root,"h1","Nano Studio");
    if(embedded){
      const total=info.projects.reduce((n,p)=>n+p.tasks.filter(active).length,0);
      add(root,"p",info.projects.length+" 个项目 · "+total+" 个进行中的任务","meta");
    }
    const list=add(root,"section");
    if(!info.projects.length)add(list,"p","尚无可查看的项目");
    for(const p of info.projects){
      const box=add(list,"article");
      const line=add(box,"div",undefined,"row");
      button(line,p.project,()=>openProject(p.project));
      add(line,"span",p.status,"tag");
      add(box,"p",p.goal);
      if(embedded){
        for(const a of p.activities){
          const open=p.tasks.filter(t=>t.activity===a.id&&active(t));
          add(box,"small","Activity · "+a.id+" · "+a.purpose+" · 进行中 "+open.length);
          for(const t of open){
            const line=add(box,"div",undefined,"row");
            button(line,t.planId+" / "+t.checkpoint+" · "+t.id,()=>{
              openProject(p.project);
              revealTask(t.id)?.scrollIntoView();
            });
            add(line,"span",phase(t),"tag");
          }
        }
      }
    }
    return;
  }
  if(tab==="work"||tab==="validation")return settings(info,tab);
  add(root,"h1",info.project);
  add(root,"p",info.goal);
  if(tab==="repositories"){
    add(root,"h2","Repository references");
    for(const name of info.repositories)add(root,"article",name);
    return;
  }
  if(!info.activities.length)add(root,"p","尚无 Activity");
  for(const a of info.activities){
    const area=add(root,"section");
    add(area,"h2","Activity · "+a.id);
    add(area,"p",a.purpose);
    if(a.threads?.length){
      const threads=add(area,"details",undefined,"threads");
      add(threads,"summary","关联会话 · "+a.threads.length);
      for(const t of a.threads)add(threads,"small",context(t.context)+" · "+t.roles.map(r=>labels[r]).join("、"));
    }
    const plans=info.plans.filter(p=>p.activity===a.id);
    if(!plans.length)add(area,"small","尚未启动计划");
    for(const plan of plans)showPlan(area,plan,info.tasks);
  }
  const tasks=add(root,"section");
  add(tasks,"h2","实际任务 · "+info.tasks.length);
  for(const task of info.tasks){
    const record=add(tasks,"article",undefined,"task-record");
    record.id=task.id;
    const box=add(record,"details");
    const title=add(box,"summary");
    add(title,"strong",task.id);
    add(title,"span",phase(task),"tag");
    add(title,"small",task.planId+" / "+task.checkpoint);

    add(box,"p",task.goal);
    add(box,"small",[task.activity,task.planId,task.checkpoint,"Plan v"+task.workVersion].join(" / "));
    if(!task.aligned)add(box,"small",task.state==="active"?"标准已变，需重新对齐":"历史标准");
    if(task.failure)add(box,"p",task.failure.reason);
    const bindings=add(box,"details");
    if(task.files.artifacts)bindings.open=true;
    add(bindings,"summary","实际文件与版本");
    if(task.files.source)add(bindings,"p","源文件 · "+formatFile(task.files.source));
    for(const [slot,f] of Object.entries(task.files.artifacts??{}))add(bindings,"p","Artifact · "+slot+" · "+formatFile(f));
    for(const [key,name] of [["inputs","输入"],["references","验收参考"],["outputs","交付目标"],["bases","基线"]])
      for(const [slot,f] of Object.entries(task.files[key]??{}))add(bindings,"p",name+" · "+slot+" · "+formatFile(f));
    if(task.submission){
      const delivery=add(box,"article");
      row(delivery,"提交","Plan v"+task.submission.planVersion);
      if(task.submission.source)add(delivery,"p","已保存 · "+formatFile(task.submission.source));
      for(const ref of task.submission.outputs)add(delivery,"p","交付 · "+formatFile(ref));
      add(delivery,"small",task.submission.submitted);
      if(!task.aligned){
        add(delivery,"h3","提交时的验收标准");
        const list=add(delivery,"ol");
        for(const criterion of task.submission.criteria)add(list,"li",criterion);
      }
    }
    if(task.validation){
      const review=add(box,"article");
      row(review,"验收",task.validation.reviewed);
      for(const d of task.validation.decisions)add(review,"p",[d.passed?"通过":"未通过",d.criterion,d.reason].join(" · "));
      for(const [label,items] of [["检查文件",task.validation.observations],["验收产物",task.validation.artifacts]]){
        for(const file of items)add(review,"small",label+" · "+formatFile(file.ref)+" · SHA-256 "+file.sha256+" · "+file.bytes+" bytes");
      }
      if(task.approved!==undefined)add(review,"p",task.approved?"人工复核通过":"人工复核未通过");
    }
  }
}
function need(parent,label,f){
  add(parent,"p",[label,f.slot,f.purpose,f.formats.join(" / "),f.upstream&&f.upstream.checkpoint+" / "+f.upstream.slot].filter(Boolean).join(" · "));
}
function send(msg){parent.postMessage({jsonrpc:"2.0",...msg},"*");}
if(embedded){
  render(snapshot);
}else{
window.addEventListener("message",event=>{
  if(event.source!==parent||event.data?.jsonrpc!=="2.0")return;
  const {id,result,method,params}=event.data;
  if(id===1&&result){
    send({method:"ui/notifications/initialized",params:{}});
    new ResizeObserver(()=>send({method:"ui/notifications/size-changed",
      params:{height:Math.ceil(root.getBoundingClientRect().height)}})).observe(root);
  }
  if(pending!==null&&id===pending){
    pending=null;
    if(!result||result.isError){add(root,"p","刷新失败，请重新打开工作台。");return;}
    render(result.structuredContent??JSON.parse(result.content[0].text));
  }
  if(method==="ui/notifications/tool-result"){
    try{
      if(params.isError)throw Error();
      render(params.structuredContent??JSON.parse(params.content[0].text));
    }catch{root.textContent="无法读取项目，请核对项目 ID。";}
  }
});
send({id:1,method:"ui/initialize",params:{appInfo:{name:"Nano Studio",version:"1.0.0"},
  appCapabilities:{},protocolVersion:"2026-01-26"}});
}
