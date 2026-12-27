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
  return b;
}
const snapshot=embedded?JSON.parse(embedded.textContent):null;
let nextId=10, pending=null;
function openProject(project,taskId){
  if(embedded){
    const selected=snapshot.projects.find(item=>item.project===project);
    if(selected)render({...selected,projects:snapshot.projects},taskId?"tasks":"overview",taskId);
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

function statusBadge(parent,task) {
  const badge = add(parent,"span",stateLabels[task.state] || task.state,"state");
  badge.dataset.state = task.state;
}

const flowObserver = new ResizeObserver(entries => {
  for (const entry of entries) {
    if (entry.contentRect.width) entry.target.redraw();
  }
});

function render(info,tab=info.project?"overview":"home",taskId){
  flowObserver.disconnect();
  root.replaceChildren();
  const nav=add(root,"nav");
  const tabs=[["home","Projects"]];
  if(info.settings)tabs.push(["work","Working Agent"],["validation","Validation Agent"]);
  if(info.project)tabs.splice(1,0,["overview","项目进度"],["tasks","任务清单"],["repositories","Project Settings"]);
  const links = new Map();
  const panels = new Map();
  let locate;
  function navigate(key,target) {
    if (!panels.has(key)) return render(info,key);
    for (const [name,panel] of panels) {
      panel.hidden = name !== key;
      links.get(name).setAttribute("aria-pressed",String(name === key));
    }
    if (key === "tasks") {
      if (!locate) locate = taskList(panels.get("tasks"),info.tasks);
      if (target) locate(target);
    }
  }
  for(const [key,label] of tabs)links.set(key,button(nav,label,()=>navigate(key),tab===key));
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
              openProject(p.project,t.id);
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
  const overview = add(root,"div",undefined,"overview");
  panels.set("overview",overview);
  panels.set("tasks",add(root,"div",undefined,"task-list"));
  if(!info.activities.length)add(overview,"p","尚无 Activity");
  for(const a of info.activities){
    const area=add(overview,"section");
    add(area,"h2","Activity · "+a.id);
    add(area,"p",a.purpose);
    if(a.threads?.length){
      const threads=add(area,"details",undefined,"threads");
      add(threads,"summary","关联会话 · "+a.threads.length);
      for(const t of a.threads)add(threads,"small",context(t.context)+" · "+t.roles.map(r=>labels[r]).join("、"));
    }
    const plans=info.plans.filter(p=>p.activity===a.id);
    if(!plans.length)add(area,"small","尚未启动计划");
    for(const plan of plans)showPlan(area,plan,info.tasks,target=>navigate("tasks",target),flowObserver);
  }
  navigate(tab,taskId?{id:taskId}:null);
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
