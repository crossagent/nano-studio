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
function button(parent,title,action,active=false) {
  const b=add(parent,"button",title);
  b.type="button";
  b.setAttribute("aria-pressed",String(active));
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
function phase(task){
  const names={active:"待制作",pending:"待验收",human:"待人工确认",
               rejected:"未获批准，待调度决定",success:"通过",fail:"未通过",historical:"历史记录"};
  return (names[task.state]||task.state)+" · "+task.state;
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
              document.getElementById(t.id)?.scrollIntoView();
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
    for(const t of a.threads??[])add(area,"small",context(t.context)+" · "+t.roles.map(r=>labels[r]).join("、"));
    const plans=info.plans.filter(p=>p.activity===a.id);
    if(!plans.length)add(area,"small","尚未启动计划");
    for(const p of plans){
      const group=add(area,"article");
      row(group,p.planId,"Plan v"+p.version);
      const cps=p.plan.checkpoints;
      let done=0;

      for(const cp of cps){
        const tasks=info.tasks.filter(t=>t.planId===p.planId&&t.checkpoint===cp.id&&t.aligned);
        const passed=tasks.some(t=>t.state==="success");
        if(passed)done++;
        const box=add(group,"article");
        row(box,cp.id,cp.human?"需人工确认":"无需人工确认");
        add(box,"p",cp.goal);
        if(cp.executionRequirement?.criteria===null)add(box,"p","制作标准缺失，补齐前不可开工","tag");
        const counts={};
        for(const task of tasks)counts[phase(task)]=(counts[phase(task)]||0)+1;
        add(box,"small",cp.blockedReason||Object.entries(counts).map(([state,n])=>state+" × "+n).join(" · ")||"未开始");
        for(const task of tasks){
          const anchor=add(box,"a",task.id+" · "+phase(task));
          anchor.href="#"+task.id;
          for(const file of Object.values(task.files.artifacts??{}))add(box,"small",formatFile(file));
        }
        const details=add(box,"details");
        add(details,"summary",cp.executionRequirement?"制作与验收标准":"仅验收已有产物");
        for(const [name,req] of [["制作",cp.executionRequirement],["验收",cp.validationRequirement]]){
          if(!req)continue;
          add(details,"h3",name+"标准");
          if(req.criteria){
            const list=add(details,"ol");
            for(const text of req.criteria)add(list,"li",text);
          }else add(details,"p","尚未声明");
          add(details,"p",name+"能力 · "+req.ability+" · 等级 "+req.abilityLevel,"meta");
          for(const f of req.inputs)need(details,name+"输入",f);
        }
        for(const f of cp.outputs)need(details,"预期交付",f);
        if(cp.dependsOn.length)add(details,"small","前置 · "+cp.dependsOn.join(" / "));
      }
      add(group,"small","已通过 "+done+" / "+cps.length);
    }
  }
  const tasks=add(root,"section");
  add(tasks,"h2","实际任务 · "+info.tasks.length);
  for(const task of info.tasks){
    const box=add(tasks,"article");
    box.id=task.id;
    row(box,task.id,phase(task));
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
