"""A read-only MCP App. Only the parent host can supply a project snapshot."""
from typing import Any

from mcp.types import ToolAnnotations

from exchange import Id

_URI = "ui://studio/workbench.html"


def register(mcp, project_get):
    @mcp.resource(_URI, name="Nano Studio · 规划与验收", mime_type="text/html;profile=mcp-app",
                  meta={"ui": {"prefersBorder": False}})
    def workbench() -> str:
        return _HTML

    @mcp.tool(meta={"ui": {"resourceUri": _URI, "visibility": ["model", "app"]},
                    "ui/resourceUri": _URI},
              annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False))
    def studio_workbench_open(project: Id) -> dict[str, Any]:
        """查看一个项目的当前计划、任务与历次验收所用的计划版本。"""
        info = project_get(project)
        tasks = []
        for task in info["tasks"]:
            summary = {k: task[k] for k in ("id", "goal", "state", "checkpoints")}
            summary["activity"] = task.get("activity")
            summary["historical"] = bool(task.get("imported"))
            summary["workVersion"] = task.get("workVersion")
            summary["history"] = [
                dict(planVersion=attempt.get("planVersion"), outcome=attempt.get("outcome"),
                     workers=list(dict.fromkeys(e["provider"] for e in attempt.get("exports", []) if "provider" in e)),
                     # The older "reviewer" column meant the inspection signer.
                     reviewer=attempt.get("evidenceProvider", attempt.get("reviewer")),
                     workingAgent=attempt.get("workingAgent"), validationAgent=attempt.get("validationAgent"),
                     reviews=[r["action"] for r in attempt.get("reviews", []) if "action" in r],
                     outputs=[{k: f[k] for k in ("repository", "file", "version")}
                              for f in attempt.get("outputs", [])
                              if {"repository", "file", "version"} <= f.keys()])
                for attempt in task["history"]
            ]
            tasks.append(summary)
        return {**{k: info[k] for k in ("project", "goal", "repositories", "status", "planVersion", "plan")},
                "activities": info["activities"], "tasks": tasks}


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
</style></head><body><main aria-live="polite">正在读取项目…</main>
<script>
"use strict";
const root=document.querySelector("main");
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
function render(info){
  root.replaceChildren();
  const header=add(root,"header");
  const line=add(header,"div",undefined,"row");
  add(line,"h1",info.project);
  add(line,"span","Plan v"+info.planVersion,"tag");
  add(line,"small",info.status);
  add(header,"p",info.goal);
  add(header,"small","仓库 · "+info.repositories.join(" / "));
  const activities=add(header,"section");
  add(activities,"h2","沟通活动 · "+info.activities.length);
  const labels={discussion:"需求讨论",scheduler:"调度",work:"工作",validation:"验收"};
  for(const activity of info.activities){
    const box=add(activities,"article");
    row(box,activity.id,"Activity");
    add(box,"p",activity.purpose);
    if(!activity.threads.length)add(box,"small","尚无已关联的 Thread");
    for(const t of activity.threads)
      add(box,"small",context(t.context)+" · "+t.roles.map(r=>labels[r]??r).join("、"));
  }
  add(header,"p","规划只提出需求与交付。讨论不会自动进入 Plan 或产生任务。调用方分别选择 Working Agent 和 Validation Agent；Self 是同一调度会话，不是独立验收。规划不指派、启动智能体，也不跟踪外部执行进度。","meta");
  const plan=add(root,"section");
  add(plan,"h2","检查点 · "+info.plan.checkpoints.length);
  for(const cp of info.plan.checkpoints){
    const box=add(plan,"article");
    row(box,cp.id,cp.human?"需人工确认":"无需人工确认");
    add(box,"p",cp.goal);
    if(cp.blockedReason)add(box,"p","受阻 · "+cp.blockedReason);
    const details=add(box,"details");
    add(details,"summary","验收标准与能力要求");
    const list=add(details,"ol");
    for(const text of cp.criteria)add(list,"li",text);
    for(const [name,req] of [["执行",cp.executionRequirement],["验收",cp.validationRequirement]]){
      add(details,"p",name+"能力 · "+req.ability+" · 等级 "+req.abilityLevel,"meta");
    }
    for(const item of cp.outputs)add(details,"p","交付 · "+item.repository+" / "+item.file,"meta");
  }
  const tasks=add(root,"section");
  add(tasks,"h2","任务 · "+info.tasks.length);
  if(!info.tasks.length)add(tasks,"small","尚无任务");
  for(const task of info.tasks){
    const box=add(tasks,"article");
    row(box,task.id,task.state);
    if(task.activity)add(box,"small","关联活动 · "+task.activity);
    if(task.historical)add(box,"p","Historical record (read-only)","meta");
    if(task.workVersion!=null)add(box,"small","Work Plan v"+task.workVersion);
    add(box,"p",task.goal);
    add(box,"small","检查点 · "+task.checkpoints.join(" / "));
    if(!task.history.length){add(box,"small","尚无验收记录");continue;}
    const details=add(box,"details");
    add(details,"summary","验收历史 · "+task.history.length);
    const list=add(details,"ol");
    for(const entry of task.history){
      const version=entry.planVersion==null?"计划版本未记录":"Plan v"+entry.planVersion;
      const item=add(list,"li",version+" · "+(entry.outcome??"等待结论"));
      for(const worker of entry.workers??[])add(item,"p","Work evidence signer: "+worker,"meta");
      for(const [name,actor] of [["工作",entry.workingAgent],["验收",entry.validationAgent]]){
        if(actor)add(item,"p",name+" · "+actor.selection+" · "+context(actor.context),"meta");
      }
      if(entry.reviewer)add(item,"p","Validation evidence signer: "+entry.reviewer,"meta");
      for(const action of entry.reviews)add(item,"p","人工复核 · "+action,"meta");
      for(const ref of entry.outputs)add(item,"p",ref.repository+" / "+ref.file+" @ "+ref.version,"meta");
    }
  }
}
function send(msg){parent.postMessage({jsonrpc:"2.0",...msg},"*");}
window.addEventListener("message",event=>{
  if(event.source!==parent||event.data?.jsonrpc!=="2.0")return;
  const {id,result,method,params}=event.data;
  if(id===1&&result){
    send({method:"ui/notifications/initialized",params:{}});
    new ResizeObserver(()=>send({method:"ui/notifications/size-changed",
      params:{height:Math.ceil(root.getBoundingClientRect().height)}})).observe(root);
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
</script></body></html>"""
