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
function projectName(p){return p.name||p.project;}
function context(c){return [c.harness,c.scope,c.session].join(" / ");}
function formatFile(f){return f.repository+" / "+f.file+(f.version?" @ "+f.version:"");}
function levels(a){return Object.entries(a).map(([k,v])=>k+" L"+v).join("、")||"未报告";}
function button(parent,title,action,active) {
  const b=add(parent,"button",title);
  b.type="button";
  if(active!==undefined)b.setAttribute("aria-pressed",String(active));
  b.addEventListener("click",action);
  return b;
}
const snapshot=embedded?JSON.parse(embedded.textContent):null;
let nextId=10, pending=null;
const pages=[["project","项目","Project"],["activity","活动","Activity"],["plan","计划","Plan"],["task","任务","Task"]];
function openProject(project, page="project", target=null){
  if(embedded){
    const selected=snapshot.projects.find(item=>item.project===project);
    if(selected)render({...selected,projects:snapshot.projects},page,target);
    else if(!project)render({projects:snapshot.projects},page,target);
    return;
  }
  pending={id:++nextId, page, target};
  send({id:pending.id,method:"tools/call",params:{name:"studio_workbench_open",arguments:project?{project}:{}}});
}
function settings(info,group){
  const cards=add(root,"section");
  const profiles=info.settings.profiles.filter(p=>p.capabilities[group]);
  add(cards,"h1",group==="work"?"Working Tools":"Validation Tools");
  add(cards,"p","Task Agent 在当前阶段可选的能力与使用规则。","meta");
  if(!profiles.length)add(cards,"p","尚未配置此阶段的能力。");
  for(const p of profiles){
    const box=add(cards,"article");
    row(box,p.label,p.id);
    add(box,"p",levels(p.capabilities[group]));
    add(box,"small",p.rules[group]);
  }
}
const unfinished=t=>["working","validating"].includes(t.state);
const stateLabels = {
  working:"制作中", validating:"验收中", success:"通过", fail:"失败", cancelled:"已取消"
};
function taskLabel(task) {
  const detail = task.state==="validating" && task.validation ? " · 待人工确认" :
                 task.state==="working" && task.validation ? " · 返工" : "";
  const note = task.meta?.block ? " · 受阻" : task.meta?.cleanupException ? " · 清理异常" : "";
  return stateLabels[task.state]+detail+note;
}
function taskStatus(task) {
  return taskLabel(task)+" · "+task.state;
}
function statusBadge(parent,task) {
  const badge = add(parent,"span",taskLabel(task),"state");
  badge.dataset.state = task.state;
}
const flowObserver = new ResizeObserver(entries => {
  for (const entry of entries) {
    if (entry.target.isConnected && entry.contentRect.width) entry.target.redraw();
  }
});
function cardLink(parent,id,tag,action,description){
  const box=add(parent,"article",undefined,"link-card");
  const line=add(box,"div",undefined,"row");
  button(line,id,action).className="destination";
  if(tag)add(line,"span",tag,"tag");
  if(description)add(box,"p",description);
  return box;
}
function heading(parent,kind,description){
  const header=add(parent,"header");
  add(header,"p",kind,"eyebrow");
  add(header,"h1",description);
  return header;
}
function render(info,page="project",target=null){
  flowObserver.disconnect();
  root.replaceChildren();
  root.dataset.page=page;
  const nav=add(root,"nav");
  nav.setAttribute("aria-label","工作台");
  const routes=add(nav,"div",undefined,"routes");
  const tools=add(nav,"div",undefined,"utilities");
  function navigate(key,next=null){
    pending=null; // Ignore an obsolete in-flight project read after another navigation.
    render(info,key,next);
    // Details are replaced on local navigation. Keep the keyboard in this page.
    if(!next?.id) root.querySelector(".detail-heading, [data-page-link="+key+"]")?.focus({preventScroll:true});
  }
  for(const [key,label,eng] of pages){
    const b=button(routes,label,()=>navigate(key),page===key);
    b.dataset.pageLink=key;
    b.title=eng;
    if(key===page)b.setAttribute("aria-current","page");
  }
  if(info.settings){
    button(tools,"Working Tools",()=>navigate("work"),page==="work");
    button(tools,"Validation Tools",()=>navigate("validation"),page==="validation");
  }
  if(info.project && page!=="project"){
    button(tools,"切换项目",()=>openProject(null,page,{choose:true}));
  }
  if(info.project)button(tools,"Project Settings",()=>navigate("repositories"),page==="repositories");
  button(tools,"刷新",()=>embedded?location.reload():openProject(info.project,page,target));
  if(embedded && location.protocol==="https:"){
    const form=add(tools,"form");
    form.method="post";
    form.action="/workbench/logout";
    const logout=add(form,"button","退出登录");
    logout.type="submit";
  }
  if(page==="work"||page==="validation")return settings(info,page);
  if(page==="repositories"&&info.project){
    heading(root,"Project Settings",projectName(info));
    for(const name of info.repositories)add(root,"article",name);
    return;
  }

  const wide=matchMedia("(min-width:760px)").matches;
  function frame(label,showDetail,hasProject=false){
    const layout=add(root,"div",undefined,"entity-layout");
    layout.dataset.detail=showDetail?"yes":"no";
    const list=add(layout,"aside",undefined,"entity-list");
    list.setAttribute("aria-label",label+"列表");
    const head=add(list,"div",undefined,"list-heading");
    add(head,"h2",label+"列表");
    if(hasProject)add(head,"small",projectName(info));
    const view=add(layout,"section",undefined,"entity-view");
    view.setAttribute("aria-label",label+"详情");
    if(showDetail)button(view,"返回"+label+"列表",()=>{
      if(label==="项目")openProject(null,"project",{choose:true});
      else navigate(page,{list:true});
    }).className="mobile-back";
    return {list,view};
  }
  function item(list,label,meta,chosen,action){
    const b=button(list,"",action);
    b.className="entity-item";
    b.setAttribute("aria-label",label);
    if(chosen)b.setAttribute("aria-current","true");
    add(b,"strong",label);
    if(meta)add(b,"small",meta);
  }
  function detailHeader(view,section,name){
    const h=heading(view,section,name).querySelector("h1");
    h.className="detail-heading";
    h.tabIndex=-1;
  }
  // The MCP summary contains authorized project IDs, not their details. Load
  // exactly one selected project with the same read-only tool, never fan out.
  if(!info.project || page==="project"){
    const selected=info.project||null;
    const {list,view}=frame("项目",!!selected);
    for(const p of info.projects)item(list,projectName(p),p.goal,p.project===selected,()=>openProject(p.project,page));
    if(!selected){
      if(!info.projects.length)add(list,"p","尚无可查看的项目","empty");
      detailHeader(view,"Project · 项目目标","选择项目");
      add(view,"p",info.projects.length?"选择一个项目，查看其目标和相关活动。":"尚无可查看的项目","meta");
      if(wide && !target?.choose && info.projects.length && !pending)openProject(info.projects[0].project,page);
      return;
    }
    detailHeader(view,"Project · 项目目标",projectName(info));
    add(view,"small","ID: "+info.project,"meta");
    add(view,"p",info.goal,"page-goal");
    const children=add(view,"section",undefined,"children");
    add(children,"h2","关联活动 · "+info.activities.length);
    if(!info.activities.length)add(children,"p","尚无 Activity","empty");
    for(const a of info.activities)
      cardLink(children,a.id,info.plans.filter(p=>p.activity===a.id).length+" 个计划",
        ()=>navigate("activity",{activity:a.id}),a.purpose);
    return;
  }
  if(page==="activity"){
    const selected=info.activities.find(a=>a.id===target?.activity) || (wide?info.activities[0]:null);
    const {list,view}=frame("活动",!!selected,true);
    for(const a of info.activities)item(list,a.id,a.purpose,a===selected,()=>navigate("activity",{activity:a.id}));
    if(!selected){
      if(!info.activities.length)add(list,"p","尚无 Activity","empty");
      detailHeader(view,"Activity · 沟通背景","选择活动");
      return;
    }
    detailHeader(view,"Activity · 沟通背景",selected.id);
    add(view,"p",selected.purpose,"page-goal");
    const references=add(view,"section",undefined,"thread-refs");
    add(references,"h2","原生会话引用");
    if(!Array.isArray(selected.threads))add(references,"p","此视图不提供会话引用。","meta");
    else if(!selected.threads.length)add(references,"p","尚未关联 Thread。","meta");
    else for(const t of selected.threads){
      const ref=add(references,"article");
      add(ref,"small","Harness / Scope / Session");
      add(ref,"strong",context(t.context));
    }
    const children=add(view,"section",undefined,"children");
    const plans=info.plans.filter(p=>p.activity===selected.id);
    add(children,"h2","研发计划 · "+plans.length);
    if(!plans.length)add(children,"p","尚无 Plan；Activity 可以独立存在。","empty");
    for(const p of plans)cardLink(children,p.planId,"Plan v"+p.version,()=>navigate("plan",{planId:p.planId}),
      p.plan.checkpoints.length+" 个 Checkpoint");
    return;
  }
  if(page==="plan"){
    const selected=info.plans.find(p=>p.planId===target?.planId) || (wide?info.plans[0]:null);
    const {list,view}=frame("计划",!!selected,true);
    for(const p of info.plans)item(list,p.planId,p.activity+" · v"+p.version,p===selected,()=>navigate("plan",{planId:p.planId}));
    if(!selected){
      if(!info.plans.length)add(list,"p","尚无 Plan","empty");
      detailHeader(view,"Plan · 研发计划","选择计划");
      return;
    }
    detailHeader(view,"Plan · 研发计划",selected.planId);
    const links=add(view,"div",undefined,"breadcrumbs");
    button(links,"所属活动："+selected.activity,()=>navigate("activity",{activity:selected.activity}));
    button(links,"关联任务",()=>navigate("task",{planId:selected.planId}));
    showPlan(view,selected,info.tasks,chosen=>navigate("task",chosen),flowObserver);
    return;
  }
  if(page==="task"){
    heading(root,"Task · 执行观察","任务");
    add(root,"p","仅显示已登记的任务、交付和验收结果；状态不反映 Agent 是否在线。","meta");
    const panel=add(root,"div",undefined,"task-list");
    const locate=taskList(panel,info.tasks,target);
    if(target)locate(target);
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
  if(pending!==null&&id===pending.id){
    const {page,target}=pending;
    pending=null;
    if(!result||result.isError){add(root,"p","刷新失败，请重新打开工作台。");return;}
    render(result.structuredContent??JSON.parse(result.content[0].text),page,target);
  }
  if(method==="ui/notifications/tool-result"){
    // Initial tool result. Subsequent explicit navigation uses its correlated request.
    if(pending!==null)return;
    try{
      if(params.isError)throw Error();
      render(params.structuredContent??JSON.parse(params.content[0].text));
    }catch{root.textContent="无法读取项目，请核对项目 ID。";}
  }
});
send({id:1,method:"ui/initialize",params:{appInfo:{name:"Nano Studio",version:"1.0.0"},
  appCapabilities:{},protocolVersion:"2026-01-26"}});
}
