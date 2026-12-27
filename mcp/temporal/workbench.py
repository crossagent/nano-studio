"""A read-only MCP App and the same view for an explicitly authorized single-project browser."""
import json
import secrets
from typing import Any

from mcp.types import ToolAnnotations
from starlette.responses import HTMLResponse

from exchange import Id

_URI = "ui://studio/workbench.html"


def register(mcp, project_get, projects, registry):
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
        return dict(projection(project), projects=listing, settings=registry())

    def projection(project):
        info = project_get(project)
        tasks = []
        for task in info["tasks"]:
            summary = {k: task[k] for k in ("id", "goal", "state", "checkpoint", "activity", "planId",
                                               "workVersion", "aligned", "files", "prerequisites")}
            summary["responses"] = [{k: response.get(k) for k in
                                     ("mode", "outcome", "provider", "environment", "reason")}
                                    for response in task["responses"].values()]
            if task["state"] == "pending":
                attempt = task["history"][-1]["id"]
                summary["accepted"] = task["responses"].get(attempt, {}).get("outcome") == "accepted"
            summary["history"] = [
                dict(planVersion=attempt.get("planVersion"), outcome=attempt.get("outcome"), source=attempt.get("source"),
                     workers=list(dict.fromkeys(e["provider"] for e in attempt.get("exports", []) if "provider" in e)),
                     reviewer=attempt.get("evidenceProvider"), results=attempt.get("results", []),
                     independent=bool(attempt.get("validationAttestation")),
                     observations=[dict(ref=o["ref"], sha256=o["sha256"], bytes=o["bytes"])
                                   for o in attempt.get("observed", [])],
                     reviews=[r["action"] for r in attempt.get("reviews", []) if "action" in r],
                     outputs=[{k: f[k] for k in ("repository", "file", "version")}
                              for f in attempt.get("outputs", [])
                              if {"repository", "file", "version"} <= f.keys()])
                for attempt in task["history"]
            ]
            tasks.append(summary)
        return {**{k: info[k] for k in ("project", "goal", "repositories", "status", "plans")},
                "activities": info["activities"], "tasks": tasks}

    def browser_view(project):
        """One explicitly enabled project. Reuse the App projection; exclude native identity and settings."""
        snapshot = projection(project)
        snapshot["projects"] = [{k: snapshot[k] for k in ("project", "goal", "status")}]
        for activity in snapshot["activities"]:
            activity.pop("threads")
        payload = json.dumps(snapshot, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
        nonce = secrets.token_urlsafe(24)
        page = _HTML.replace("<style>", f'<style nonce="{nonce}">').replace(
            "<script>", f'<script type="application/json" id="snapshot" nonce="{nonce}">{payload}</script>'
                        f'<script nonce="{nonce}">')
        policy = (f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        return HTMLResponse(page, headers={"Content-Security-Policy":policy, "Cache-Control":"private, no-store",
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
let nextId=10, pending=null;
function openProject(project){
  if(embedded){location.reload();return;}
  pending=++nextId;
  send({id:pending,method:"tools/call",params:{name:"studio_workbench_open",arguments:project?{project}:{}}});
}
function settings(info,role){
  const cards=add(root,"section");
  const profiles=info.settings.profiles.filter(p=>p.capabilities[role]);
  add(cards,"h1",role==="work"?"Working Agent":"Validation Agent");
  add(cards,"p","共用规划端 profiles 手工配置。这里只展示具备交付工具的能力范围。实际承接结果见任务。","meta");
  if(!profiles.length)add(cards,"p","尚未配置此角色。");
  for(const p of profiles){
    const box=add(cards,"article");
    row(box,p.label,p.id);
    add(box,"p",levels(p.capabilities[role]));
    add(box,"small","可启动工作区 · "+p.workspaces.join(" / "));
    add(box,"small","原生入口 · "+p.harness+" / "+p.scope+" · "+p.entry);
  }
}
function phase(task){
  if(task.state==="pending")return task.accepted
    ?"pending · 已承接验收":"pending · 待验收";
  return task.state;
}
function render(info,tab=info.project?"overview":"home"){
  root.replaceChildren();
  const nav=add(root,"nav");
  const tabs=[["home","Projects"]];
  if(info.settings)tabs.push(["work","Working Agent"],["validation","Validation Agent"]);
  if(info.project)tabs.splice(1,0,["overview","项目进度"],["repositories","Project Settings"]);
  for(const [key,label] of tabs)button(nav,label,()=>render(info,key),tab===key);
  button(nav,"刷新",()=>openProject(info.project));
  if(tab==="home"){
    add(root,"h1","Nano Studio");
    const list=add(root,"section");
    if(!info.projects.length)add(list,"p","尚无可查看的项目");
    for(const p of info.projects){
      const box=add(list,"article");
      const line=add(box,"div",undefined,"row");
      button(line,p.project,()=>openProject(p.project));
      add(line,"span",p.status,"tag");
      add(box,"p",p.goal);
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
        const passed=tasks.some(t=>t.state==="approved");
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
    if(!task.aligned)add(box,"small",["active","returned"].includes(task.state)?"标准已变，需重新对齐":"历史标准");
    for(const r of task.responses)add(box,"small",[labels[r.mode],r.outcome,r.environment,r.provider,r.reason].filter(Boolean).join(" · "));
    const bindings=add(box,"details");
    if(task.files.artifacts)bindings.open=true;
    add(bindings,"summary","实际文件与版本");
    if(task.files.source)add(bindings,"p","源文件 · "+formatFile(task.files.source));
    for(const [slot,f] of Object.entries(task.files.artifacts??{}))add(bindings,"p","Artifact · "+slot+" · "+formatFile(f));
    for(const [key,name] of [["inputs","输入"],["references","验收参考"],["outputs","交付目标"],["bases","基线"]])
      for(const [slot,f] of Object.entries(task.files[key]??{}))add(bindings,"p",name+" · "+slot+" · "+formatFile(f));
    if(!task.history.length)continue;
    const details=add(box,"details");
    if(task.files.artifacts)details.open=true;
    add(details,"summary","验收历史 · "+task.history.length);
    const list=add(details,"ol");
    for(const entry of task.history){
      const item=add(list,"li","Plan v"+entry.planVersion+" · "+entry.outcome);
      if(entry.source)add(item,"p","已保存 · "+formatFile(entry.source));
      for(const worker of entry.workers??[])add(item,"p","工作证据签名 · "+worker,"meta");
      if(entry.reviewer)add(item,"p",(entry.independent?"独立验收 · ":"Self 检查 · ")+entry.reviewer,"meta");
      for(const file of entry.observations)add(item,"small",formatFile(file.ref)+" · SHA-256 "+file.sha256+" · "+file.bytes+" bytes");
      for(const d of entry.results)add(item,"p",[d.passed?"通过":"未通过",d.criterion,d.reason].join(" · "));
      for(const action of entry.reviews)add(item,"p","人工复核 · "+action,"meta");
      for(const ref of entry.outputs)add(item,"p",ref.repository+" / "+ref.file+" @ "+ref.version,"meta");
    }
  }
}
function need(parent,label,f){
  add(parent,"p",[label,f.slot,f.purpose,f.formats.join(" / "),f.upstream&&f.upstream.checkpoint+" / "+f.upstream.slot].filter(Boolean).join(" · "));
}
function send(msg){parent.postMessage({jsonrpc:"2.0",...msg},"*");}
if(embedded){
  render(JSON.parse(embedded.textContent));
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
