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
// Names are presentation only; IDs remain the keys for every link and filter.
function shortTitle(text,fallback) {
  if(!text || !/\p{Script=Han}/u.test(text))return fallback;
  const first=text.split(/[。；\n]/u)[0].trim();
  return first.length>42?first.slice(0,41)+"…":first;
}
function projectName(p){return (p.name!==p.project && p.name) || shortTitle(p.goal,"未命名项目");}
function checkpointName(cp,index=0){return shortTitle(cp?.goal,"检查点 "+(index+1));}
function nameLookup(info){
  const activities=new Map((info.activities||[]).map((a,i)=>[a.id,a.name||shortTitle(a.purpose,"活动 "+(i+1))]));
  const plans=new Map((info.plans||[]).map((p,i)=>[p.planId,p.name||((activities.get(p.activity)||"研发")+" · 计划 "+(i+1))]));
  const checkpoints=new Map((info.plans||[]).flatMap(p=>p.plan.checkpoints.map((cp,i)=>[p.planId+"/"+cp.id,checkpointName(cp,i)])));
  return {
    activity:id=>activities.get(id)||"未命名活动",
    plan:id=>plans.get(id)||"未命名计划",
    checkpoint:(plan,id)=>checkpoints.get(plan+"/"+id)||"历史检查点",
    task:t=>shortTitle(t.goal,"任务 · "+(checkpoints.get(t.planId+"/"+t.checkpoint)||"历史检查点"))
  };
}
function context(c){return [c.harness,c.scope,c.session].join(" / ");}
function formatFile(f){return f.repository+" / "+f.file+(f.version?" @ "+f.version:"");}
const capabilityLabels={writing:"文字编辑",modeling:"建模",artifact_review:"产物验收",coding:"代码开发",editing:"编辑",video:"视频",audio:"音频"};
const ruleLabels={Preferred:"优先",Allowed:"允许",Forbidden:"禁止"};
function levels(a){return Object.entries(a).map(([k,v])=>(capabilityLabels[k]||k)+" L"+v).join("、")||"未报告";}
function button(parent,title,action,active) {
  const b=add(parent,"button",title);
  b.type="button";
  if(active!==undefined)b.setAttribute("aria-pressed",String(active));
  b.addEventListener("click",action);
  return b;
}
const snapshot=embedded?JSON.parse(embedded.textContent):null;
let nextId=10, pending=null;
const pages=[["project","项目"],["activity","活动"],["plan","计划"],["task","任务"]];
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
  add(cards,"h1",group==="work"?"制作工具":"验收工具");
  add(cards,"p","任务智能体在当前阶段可选的能力与使用规则。","meta");
  if(!profiles.length)add(cards,"p","尚未配置此阶段的能力。");
  for(const p of profiles){
    const box=add(cards,"article");
    row(box,p.label,p.id);
    add(box,"p",levels(p.capabilities[group]));
    add(box,"small",ruleLabels[p.rules[group]]||p.rules[group]);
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
  return (stateLabels[task.state]||"未知状态")+detail+note;
}
function taskStatus(task) {
  return taskLabel(task);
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
  const names=nameLookup(info);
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
  for(const [key,label] of pages){
    const b=button(routes,label,()=>navigate(key),page===key);
    b.dataset.pageLink=key;
    b.title=label;
    if(key===page)b.setAttribute("aria-current","page");
  }
  if(info.settings){
    button(tools,"制作工具",()=>navigate("work"),page==="work");
    button(tools,"验收工具",()=>navigate("validation"),page==="validation");
  }
  if(info.project && page!=="project"){
    button(tools,"切换项目",()=>openProject(null,page,{choose:true}));
  }
  if(info.project)button(tools,"项目设置",()=>navigate("repositories"),page==="repositories");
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
    heading(root,"项目设置",projectName(info));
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
      detailHeader(view,"项目目标","选择项目");
      add(view,"p",info.projects.length?"选择一个项目，查看其目标和相关活动。":"尚无可查看的项目","meta");
      if(wide && !target?.choose && info.projects.length && !pending)openProject(info.projects[0].project,page);
      return;
    }
    detailHeader(view,"项目目标",projectName(info));
    add(view,"small","ID: "+info.project,"meta");
    add(view,"p",info.goal,"page-goal");
    const children=add(view,"section",undefined,"children");
    add(children,"h2","关联活动 · "+info.activities.length);
    if(!info.activities.length)add(children,"p","尚无活动","empty");
    for(const a of info.activities)
      cardLink(children,names.activity(a.id),info.plans.filter(p=>p.activity===a.id).length+" 个计划",
        ()=>navigate("activity",{activity:a.id}),a.purpose);
    return;
  }
  if(page==="activity"){
    const selected=info.activities.find(a=>a.id===target?.activity) || (wide?info.activities[0]:null);
    const {list,view}=frame("活动",!!selected,true);
    for(const a of info.activities)item(list,names.activity(a.id),a.purpose,a===selected,()=>navigate("activity",{activity:a.id}));
    if(!selected){
      if(!info.activities.length)add(list,"p","尚无活动","empty");
      detailHeader(view,"沟通背景","选择活动");
      return;
    }
    detailHeader(view,"沟通背景",names.activity(selected.id));
    add(view,"small","ID: "+selected.id,"meta");
    add(view,"p",selected.purpose,"page-goal");
    const references=add(view,"section",undefined,"thread-refs");
    add(references,"h2","原生会话引用");
    if(!Array.isArray(selected.threads))add(references,"p","此视图不提供会话引用。","meta");
    else if(!selected.threads.length)add(references,"p","尚未关联会话。","meta");
    else for(const t of selected.threads){
      const ref=add(references,"article");
      add(ref,"small","执行平台 / 环境 / 会话 ID");
      add(ref,"strong",context(t.context));
    }
    const children=add(view,"section",undefined,"children");
    const plans=info.plans.filter(p=>p.activity===selected.id);
    add(children,"h2","研发计划 · "+plans.length);
    if(!plans.length)add(children,"p","尚无计划；活动可以独立存在。","empty");
    for(const p of plans)cardLink(children,names.plan(p.planId),"版本 "+p.version,()=>navigate("plan",{planId:p.planId}),
      p.plan.checkpoints.length+" 个检查点");
    return;
  }
  if(page==="plan"){
    const selected=info.plans.find(p=>p.planId===target?.planId) || (wide?info.plans[0]:null);
    const {list,view}=frame("计划",!!selected,true);
    for(const p of info.plans)item(list,names.plan(p.planId),names.activity(p.activity)+" · 版本 "+p.version,p===selected,()=>navigate("plan",{planId:p.planId}));
    if(!selected){
      if(!info.plans.length)add(list,"p","尚无计划","empty");
      detailHeader(view,"研发计划","选择计划");
      return;
    }
    detailHeader(view,"研发计划",names.plan(selected.planId));
    add(view,"small","ID: "+selected.planId,"meta");
    const links=add(view,"div",undefined,"breadcrumbs");
    button(links,"所属活动："+names.activity(selected.activity),()=>navigate("activity",{activity:selected.activity}));
    button(links,"关联任务",()=>navigate("task",{planId:selected.planId}));
    showPlan(view,selected,info.tasks,chosen=>navigate("task",chosen),flowObserver,names);
    return;
  }
  if(page==="task"){
    heading(root,"执行观察","任务");
    add(root,"p","仅显示已登记的任务、交付和验收结果；状态不反映智能体是否在线。","meta");
    const panel=add(root,"div",undefined,"task-list");
    const locate=taskList(panel,info.tasks,target,names);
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
