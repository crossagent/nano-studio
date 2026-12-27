"""Read-only MCP App, authenticated browser view and static cloud introduction."""
import base64
import hashlib
import json
import secrets
from typing import Any

from mcp.types import ToolAnnotations
from starlette.responses import HTMLResponse

from exchange import Id

_URI = "ui://studio/workbench.html"


def register(mcp, project_get, projects, registry, dashboard):
    @mcp.resource(_URI, name="Nano Studio · 规划与验收", mime_type="text/html;profile=mcp-app",
                  meta={"ui": {"prefersBorder": False}})
    def workbench() -> str:
        return _HTML

    @mcp.tool(meta={"ui": {"resourceUri": _URI, "visibility": ["model", "app"]},
                    "ui/resourceUri": _URI},
              annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False))
    def studio_workbench_open(project: Id | None = None) -> dict[str, Any]:
        """打开项目首页与角色设置，或查看指定项目的计划、任务与历史验收。"""
        listing = projects()
        if project is None:
            return dict(projects=listing, settings=registry())
        return dict(projection(project_get(project)), projects=listing, settings=registry())

    def projection(info, *, browser=False):
        # Positive field selection keeps signed envelopes, grants, and execution context off the page.
        tasks = []
        for task in info["tasks"]:
            summary = {k: task[k] for k in ("id", "goal", "state", "checkpoint", "activity", "planId",
                                              "workVersion", "aligned", "files", "prerequisites", "created",
                                              "failure") if k in task}
            if submission := task.get("submission"):
                summary["submission"] = {k: submission[k] for k in ("planVersion", "source", "outputs",
                                                                     "submitted") if k in submission}
                summary["submission"]["criteria"] = task["submittedCriteria"]
            if validation := task.get("validation"):
                receipt = validation["receipt"]
                summary["validation"] = dict(reviewed=validation["reviewed"], decisions=receipt["decisions"],
                                             observations=receipt["files"], artifacts=receipt["artifacts"])
            if "operator" in task:
                summary["approved"] = task["operator"]["approved"]
            tasks.append(summary)
        activities = [dict(id=a["id"], purpose=a["purpose"]) for a in info["activities"]] if browser else info["activities"]
        return {**{k: info[k] for k in ("project", "goal", "repositories", "status", "plans")},
                "activities": activities, "tasks": tasks}

    def browser_view(project):
        records = dashboard() if project is None else [project_get(project)]
        summaries = [projection(record, browser=True) for record in records]
        snapshot = dict(projects=summaries)
        if project is not None:
            snapshot.update(summaries[0])
        payload = json.dumps(snapshot, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
        nonce = secrets.token_urlsafe(24)
        page = _HTML.replace("<style>", f'<style nonce="{nonce}">').replace(
            "<script>", f'<script type="application/json" id="snapshot" nonce="{nonce}">{payload}</script>'
                        f'<script nonce="{nonce}">')
        policy = (f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        return HTMLResponse(page, headers={"Vary":"Authorization", "Content-Security-Policy":policy, "Cache-Control":"private, no-store",
                                           "Referrer-Policy":"no-referrer", "X-Content-Type-Options":"nosniff",
                                           "X-Robots-Tag":"noindex, nofollow"})

    return browser_view


_HTML = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nano Studio · 规划与验收</title>
<style>
:root{color-scheme:light dark;--ink:#182835;--sub:#546577;--accent:#066458;--line:#d9e1e7;--wash:#e8f6f2}
@media(prefers-color-scheme:dark){
 :root{--ink:#eef4fb;--sub:#b4bed0;--accent:#89ead5;--line:#404e5f;--wash:#193e39}
}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);font:14px/1.6 system-ui,sans-serif;overflow-wrap:anywhere}
main{padding:16px;max-width:960px;margin:auto}
header,section{display:grid;gap:8px}
header{padding-block:0 16px}
.row{display:flex;gap:6px 10px;align-items:baseline;flex-wrap:wrap}
.tag{color:var(--accent);background:var(--wash);border-radius:6px;padding:2px 8px;font-size:12px}
h1,h2,h3,p,ol{margin:0}
h1{font-size:22px;letter-spacing:-.015em}
h2{font-size:16px;margin-top:10px}
h3{font-size:15px}
small,summary,.meta{font-size:13px;color:var(--sub)}
article{border:1px solid var(--line);border-radius:10px;padding:12px;display:grid;gap:6px;min-width:0}
summary{cursor:pointer;color:var(--accent)}
ol{padding-left:1.5em}
details[open] summary{margin-bottom:6px}
nav{display:flex;flex-wrap:wrap;gap:6px;padding:0 0 18px;border-bottom:1px solid var(--line);margin-bottom:16px}
button{cursor:pointer;font:inherit;color:var(--ink);background:transparent;border:1px solid var(--line);border-radius:8px;padding:6px 12px}
button[aria-pressed=true],button:hover{background:var(--wash);color:var(--accent);border-color:var(--accent)}
button:focus-visible,summary:focus-visible{outline:2px solid var(--accent)}
h1{margin-bottom:6px}h2{margin-bottom:4px}
article article{margin-top:6px;border-inline-start:3px solid var(--accent)}
a{color:var(--accent);text-underline-offset:3px} article:target{outline:2px solid var(--accent)}
section+section{margin-top:20px}
@media(max-width:520px){main{padding:10px}article{padding:10px}button{font-size:13px;padding:5px 8px}}
</style></head><body><main aria-live="polite">正在读取项目…</main>
<script>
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
</script></body></html>"""


_LANDING_CSS = """
:root{--ink:#101918;--sub:#526361;--accent:#066458;--line:#d9e4e1;--wash:#e8f6f2}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);font:15px/1.6 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
header,.features,footer{width:min(1200px,90%);margin:auto}
header,footer,.brand,a,figcaption,.row,.step,.status{display:flex;align-items:center}
header,footer,figcaption{justify-content:space-between}
header{height:72px}
.brand{gap:9px;font-size:19px;font-weight:700;letter-spacing:-.04em}
a{gap:9px;min-height:44px;color:inherit;text-decoration:none;font-size:14px;font-weight:600}
a:hover{color:var(--accent)}
a:focus-visible{outline:3px solid #138572;outline-offset:5px}
svg{flex:none}
.hero{text-align:center;position:relative;isolation:isolate;padding:48px 0 64px}
.wave{position:absolute;z-index:-1;width:100%;height:100%;inset:0;color:#32b59d}
h1,h2,p,figure,ol{margin:0}
h1{font-size:clamp(32px,10.4vw,76px);line-height:1.25;padding-left:.75em}
h1 span{color:#10a388}
.hero p{font-size:clamp(15px,2vw,19px);max-width:80%;margin:18px auto 26px;color:var(--sub);text-wrap:balance}
.primary{display:inline-flex;background:var(--ink);color:white;border-radius:10px;padding:0 25px;
 height:52px;font-size:16px;gap:18px;box-shadow:0 4px 8px #143c3414}
.primary:hover{background:var(--accent);color:white}
.features{display:grid;gap:44px;justify-content:center;grid-template-columns:minmax(0,480px)}
h2{font-size:23px}
section>p{color:var(--sub);margin:8px 0 20px;font-size:16px}
.frame{padding:clamp(12px,4vw,24px);border-radius:18px;background:
 radial-gradient(#a7c9c369 .8px,transparent 1px) 0 0 / 12px 12px,linear-gradient(125deg,#f3f8f7,#e1f3ee)}
.panel{background:white;border:1px solid var(--line);border-radius:12px;box-shadow:0 6px 16px #09352d0c;
 padding:16px;font-size:14px}
figcaption{gap:6px;font-weight:650;padding-bottom:12px;border-bottom:1px solid var(--line)}
figcaption svg{color:var(--accent)}
.tag{margin-left:auto;font-size:12px;white-space:nowrap;border-radius:6px;padding:2px 8px;
 font-weight:500;color:var(--accent);background:var(--wash)}
.sample,.waiting{color:var(--sub);background:#f2f5f5}
.content{min-height:228px;display:flex;flex-direction:column;justify-content:space-evenly}
.row,.step{gap:9px}
.progress{display:flex;gap:4px}
.progress i{height:6px;background:#e7eeec;flex:1;border-radius:3px}
.progress i:nth-child(-n+2){background:#12a48b}
.status{color:var(--sub);font-size:13px;justify-content:space-between}
.done,.current,.pending{display:grid;place-items:center;width:17px;height:17px;border-radius:50%}
.done{background:#098671;color:white;font:bold 12px/1 "Segoe UI Symbol",sans-serif}
.current{border:2px solid #107d73;background:linear-gradient(90deg,#107d73 50%,transparent 50%)}
.pending{border:2px dashed #aabbb7}
.active{background:#edf4ff;color:#335d92}
ol{padding:0;list-style:none}
.step{position:relative}
.step svg{width:32px;height:32px;padding:6px;color:var(--accent);background:var(--wash);border-radius:9px}
.step:not(:last-child)::after{content:"↓";position:absolute;top:100%;left:9px;color:#61837c;line-height:1.3}
.step small{margin-left:auto;color:var(--sub);font-size:13px}
.retry{background:#fff2df;color:#8a500b}
.step:last-child svg{color:white;background:#098671}
.parallel{display:grid;grid-template-columns:1fr auto 1fr;align-content:space-evenly;text-align:center;align-items:center}
.parallel strong{line-height:1.3;font-size:13px;font-weight:600}
.parallel strong+strong{grid-column:3}
.parallel span{padding:7px 0;border:1px solid var(--line);border-radius:7px;font-size:13px}
.parallel b{font-weight:400;min-width:18px;color:#647d79}
.parallel b+span{background:var(--wash);border-color:#c4e7de;color:var(--accent)}
footer{border-top:1px solid var(--line);margin-top:56px;padding:18px 0 28px;font-size:13px;color:var(--sub)}
@media(max-width:369px){
 .panel{padding:12px;font-size:13px}
 .brand{font-size:17px;gap:6px}
 .step small{font-size:12px}
}
@media(max-width:699px){
 .wave{height:58%;top:40%}
}
@media(min-width:700px){
 .hero{padding:52px 0 60px}
 .hero p{margin:22px auto 32px}
}
@media(min-width:960px){
 header{height:84px}
 .brand{font-size:22px}
 .features{grid-template-columns:repeat(3,minmax(0,1fr));gap:clamp(16px,2vw,28px)}
 section{display:grid;grid-template-rows:auto 1fr auto}
 .frame{padding:clamp(12px,1.6vw,24px)}
 h2{font-size:clamp(21px,1.9vw,26px)}
 .parallel b{min-width:24px}
}
@media(min-width:960px) and (max-width:1040px){
 .panel{padding:12px}
 .step{gap:6px}
}
"""

_LANDING_HTML = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nano Studio · 让 AI 持续交付。</title>
<meta name="description" content="在 Nano Studio 跟踪 AI 的工作进度，逐项验收成果，让多个团队并行交付。">
<style>""" + _LANDING_CSS + """</style></head>
<body>
<header>
  <div class="brand">
    <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
      <path fill="#0da88b" d="M2 8 10 3v21l-8 5zM22 8l8-5v21l-8 5z"/>
      <path fill="currentColor" d="M2 8 10 3l20 21-8 5z"/>
    </svg>Nano Studio
  </div>
  <a href="/workbench">进入工作台
    <svg width="16" height="16" aria-hidden="true"><path d="M3 13 13 3M3 3h10v10" stroke="currentColor" stroke-width="1.7" fill="none"/></svg>
  </a>
</header>
<main>
  <div class="hero">
    <svg class="wave" viewBox="0 0 1440 400" preserveAspectRatio="none" aria-hidden="true" fill="none">
      <defs>
        <linearGradient id="fade">
          <stop stop-color="currentColor" stop-opacity=".45"/>
          <stop offset=".39" stop-color="currentColor" stop-opacity="0"/>
          <stop offset=".61" stop-color="currentColor" stop-opacity="0"/>
          <stop offset="1" stop-color="currentColor" stop-opacity=".45"/>
        </linearGradient>
      </defs>
      <g stroke="url(#fade)" stroke-width="1.3">
        <path d="M0 118C226 118 218 370 625 290H815C1154 340 1164 70 1440 70"/>
        <path d="M0 134C226 134 218 354 625 290H815C1154 340 1164 90 1440 90"/>
        <path d="M0 150C226 150 218 338 625 290H815C1154 340 1164 110 1440 110"/>
        <path d="M0 166C226 166 218 322 625 290H815C1154 340 1164 130 1440 130"/>
        <path d="M0 182C226 182 218 306 625 290H815C1154 340 1164 150 1440 150"/>
        <path d="M0 198C226 198 218 290 625 290H815C1154 340 1164 170 1440 170"/>
        <path d="M0 214C226 214 218 274 625 290H815C1154 340 1164 190 1440 190"/>
        <path d="M0 230C226 230 218 258 625 290H815C1154 340 1164 210 1440 210"/>
        <path d="M0 246C226 246 218 242 625 290H815C1154 340 1164 230 1440 230"/>
        <path d="M0 262C226 262 218 226 625 290H815C1154 340 1164 250 1440 250"/>
        <path d="M0 278C226 278 218 210 625 290H815C1154 340 1164 270 1440 270"/>
        <path d="M0 294C226 294 218 194 625 290H815C1154 340 1164 290 1440 290"/>
      </g>
    </svg>
    <h1>让 AI 持续交付<span>。</span></h1>
    <p>从计划到验收，跟踪 AI 的每一步。</p>
    <a class="primary" href="/workbench">进入工作台
      <svg width="20" height="20" aria-hidden="true"><path d="M2 10h16m-7-7 7 7-7 7" stroke="currentColor" stroke-width="1.8" fill="none"/></svg>
    </a>
  </div>
  <div class="features">
    <section>
      <h2>过程清晰，一目了然</h2>
      <p>把计划拆成一个个检查点，<br>随时查看哪些已通过，哪些还在进行。</p>
      <div class="frame">
        <figure class="panel">
          <figcaption>
            <svg width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
              <path d="m2 6 8-4 8 4-8 4zM2 10l8 4 8-4M2 14l8 4 8-4"/>
            </svg>Plan · 春日短片<span class="tag sample">示例</span>
          </figcaption>
          <div class="content">
            <div class="status">Checkpoint<span>已通过 2 / 4</span></div>
            <div class="progress" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
            <div class="row"><span class="done" aria-hidden="true">✓</span>旁白脚本<span class="tag">已通过</span></div>
            <div class="row"><span class="done" aria-hidden="true">✓</span>分镜设计<span class="tag">已通过</span></div>
            <div class="row"><span class="current" aria-hidden="true"></span>画面剪辑<span class="tag active">进行中</span></div>
            <div class="row"><span class="pending" aria-hidden="true"></span>成片输出<span class="tag waiting">未开始</span></div>
          </div>
        </figure>
      </div>
    </section>
    <section>
      <h2>质量可控</h2>
      <p>每次提交都按标准独立验收。<br>不通过就继续迭代，直到达标。</p>
      <div class="frame">
        <figure class="panel">
          <figcaption>
            <svg width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
              <path d="m10 2 7 3v5q0 5-7 8-7-3-7-8V5zM6.5 9.5l2.5 2.5 4.5-5"/>
            </svg>Checkpoint · 字幕<span class="tag sample">示例</span>
          </figcaption>
          <ol class="content">
            <li class="step"><svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
              <path d="m3 13 11-11 4 4L7 17l-5 1zM11 5l4 4"/></svg>工作<small>提交首版字幕</small></li>
            <li class="step"><svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
              <circle cx="8" cy="8" r="6"/><path d="m12 12 6 6"/></svg>独立验收<span class="tag retry">未通过 · 字幕滞后</span></li>
            <li class="step"><svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
              <path d="M17 8a7 7 0 0 0-13-2L2 9m0-6v6h6m-5 3a7 7 0 0 0 13 2l2-3m0 6v-6h-6"/></svg>改进<small>对齐旁白，重新提交</small></li>
            <li class="step"><svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">
              <path d="m3 10 5 5 9-10"/></svg>通过<span class="tag">复验 · 音画同步</span></li>
          </ol>
        </figure>
      </div>
    </section>
    <section>
      <h2>并行生产</h2>
      <p>剪辑、配音、调色同时推进。<br>每项工作都有独立的制作和验收空间。</p>
      <div class="frame">
        <figure class="panel">
          <figcaption>
            <svg width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
              <rect x="2" y="3" width="6" height="6" rx="1"/><rect x="12" y="3" width="6" height="6" rx="1"/>
              <path d="M5 9v4h10V9M10 13v5"/>
            </svg>并行工作区<span class="tag sample">示例</span>
          </figcaption>
          <div class="content parallel">
            <strong>Working<br>Workspace</strong><strong>Validation<br>Workspace</strong>
            <span>画面剪辑</span><b aria-hidden="true">→</b><span>检查转场</span>
            <span>旁白配音</span><b aria-hidden="true">→</b><span>核对读音</span>
            <span>镜头调色</span><b aria-hidden="true">→</b><span>比对色调</span>
          </div>
        </figure>
      </div>
    </section>
  </div>
</main>
<footer>Nano Studio<a href="/workbench">进入工作台 <span aria-hidden="true">↗</span></a></footer>
</body></html>"""

_STYLE_HASH = base64.b64encode(hashlib.sha256(_LANDING_CSS.encode()).digest()).decode("ascii")


def landing_page():
    """Public cloud introduction. No browser snapshot or project access."""
    return HTMLResponse(_LANDING_HTML, headers={
        "Content-Security-Policy": (f"default-src 'none'; style-src 'sha256-{_STYLE_HASH}'; "
                                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })
