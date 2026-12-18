from __future__ import annotations
from runtime_config import binding, relative, slug
import hashlib, inspect, json, math, os, re, site, sqlite3, subprocess, sys, threading, uuid
from pathlib import Path
from datetime import datetime, timezone
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler
from typing import Any, Literal
from runtime_config import APP_DIR as HERE, PROJECT_ROOT as ROOT, RUNTIME, PORT, ORIGIN, PROFILE, executable, pin
import studio_config as scfg
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from catalog import CATEGORIES,GROUPS
from written_storyboard import parse as parse_written, SOURCE as TEXT_SOURCE, DOC_ID as TEXT_ID
REFS=["http://127.0.0.1:8080","http://localhost:8080"]
R6REL=relative('r6_media_root','local/unconfigured/clay')
R6=ROOT/R6REL
R3REL=R6REL.parent/"r3"
R3=ROOT/R3REL
OUTPUTS={"A":RUNTIME/"output-A","B":RUNTIME/"output-B"}
BLENDER=executable("blender_executable",RUNTIME/"not-configured-blender.exe")
COMFY=("http://127.0.0.1:8188","http://127.0.0.1:8189")
PROFILE_FILE=RUNTIME/"machine-profile.json"
def load_profile():
    allowed=dict(OUTPUTS)
    blender=BLENDER
    endpoints=list(COMFY)
    if not PROFILE_FILE.is_file():return allowed,blender,tuple(endpoints)
    q=json.loads(PROFILE_FILE.read_text(encoding="utf-8-sig"))
    if not isinstance(q,dict) or set(q)-{"schema","approved_output_roots","blender_executable","comfyui_loopback","active_profile","credential_reference","ffmpeg_executable","active_profile","legacy_read_roots"} or q.get("schema")!=1:raise ValueError("机器配置格式不合法。")
    if q.get("credential_reference") not in (None,"none"):raise ValueError("本地运行不读取凭据；请勿把密钥放进机器配置。")
    roots=q.get("approved_output_roots",[])
    if not isinstance(roots,list) or len(roots)>8:raise ValueError("最多允许 8 个明确批准的输出位置。")
    for n,v in enumerate(roots):
        if not isinstance(v,str) or not re.fullmatch(r"[A-Za-z]:[\\/][^:*?\"<>|]+",v):raise ValueError("只允许本机磁盘的绝对目录（不允许 UNC）。")
        out=Path(v).resolve()
        if len(out.parts)<3 or not out.is_dir() or out==ROOT or (out.is_relative_to(ROOT) and not out.is_relative_to(ROOT/"local")):raise ValueError("项目源/上级和系统级目录不可作为输出。先创建一个专用现有输出夹。")
        if out.is_relative_to(Path(os.environ.get("SystemRoot",r"C:\Windows"))) or str(out).casefold().startswith("c:\\program files\\"):raise ValueError("系统目录不可用。")
        if any(getattr(z.lstat(),"st_file_attributes",0)&1024 for z in (Path(v),*Path(v).parents)):raise ValueError("批准目录不能是重解析点。")
        allowed[f"user-{n+1}"]=out
    v=q.get("blender_executable")
    if v is not None:
        if not isinstance(v,str) or not re.fullmatch(r"[A-Za-z]:[\\/][^:*?\"<>|]+",v):raise ValueError("Blender 需要本机绝对安装路径。")
        chosen=Path(v).resolve(strict=True)
        if chosen.name.casefold()!="blender.exe" or not chosen.is_file() or str(chosen).casefold()!=str(BLENDER).casefold():raise ValueError("本轮只批准 Blender Foundation 已安装的软件目录。")
        blender=chosen
    v=q.get("comfyui_loopback")
    if v is not None:
        if not isinstance(v,list) or not v or len(v)>5 or any(not isinstance(x,str) or not re.fullmatch(r"http://127\.0\.0\.1:8\d{3}",x) for x in v):raise ValueError("ComfyUI 只允许显式批准的本地 8xxx 端口。")
        endpoints=v
    return allowed,blender,tuple(endpoints)
APPROVED_OUTPUTS,APPROVED_BLENDER,APPROVED_COMFY=load_profile()
URI="ui://nano-windows-v2/studio.html"
V2DB=RUNTIME/"studio-v2.sqlite3"
CTX={"resourceUri":URI}
APP={"ui":{"visibility":["app"]}}
RW=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False,idempotentHint=False)
RO=ToolAnnotations(readOnlyHint=True,openWorldHint=False)
RUN_LOCK=threading.Lock()
_mcp_kw=dict(host="127.0.0.1",port=PORT,json_response=True,stateless_http=True,
 transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,allowed_hosts=[f"127.0.0.1:{PORT}",f"localhost:{PORT}"],allowed_origins=REFS))
if "max_request_body_size" in inspect.signature(FastMCP.__init__).parameters:_mcp_kw["max_request_body_size"]=6*1024*1024
mcp=FastMCP("Nano Studio Windows v2",**_mcp_kw)
def eq(p,q):return str(p).casefold()==str(q).casefold()
def ensure_safe(path,root,require_file=False):
    path=Path(path); root=Path(root)
    resolved=path.resolve(strict=require_file)
    if not resolved.is_relative_to(root.resolve(strict=True)):raise ValueError("路径未获准，或已被重定向。")
    for p in [path,*path.parents]:
        try:
            st=p.lstat()
            if getattr(st,"st_file_attributes",0)&1024:raise ValueError("拒绝符号链接或重解析路径。")
        except FileNotFoundError:
            if require_file:raise
    if require_file and not resolved.is_file():raise ValueError("文件不可用。")
    return resolved
def digest(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def now():return datetime.now(timezone.utc).isoformat(timespec="seconds")
def connect():
    db=sqlite3.connect(V2DB,timeout=5)
    db.row_factory=sqlite3.Row
    return db
import story_candidates as story
import motion_candidates as motion
import h3_candidates as h3
import h3_preparation as h3prep
import revised_h3 as revised
import reel_candidates as reel
import reel_audition as audition
import film_review as film
import three_picture_h3 as three
import exterior_h3 as exterior
import clip_handoff as handoff
import cockpit_profile as cockpit
import cockpit_h3 as cabin
import h3_derivative as derivative

def initialize():
    RUNTIME.mkdir(parents=True,exist_ok=True)
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, project TEXT NOT NULL, output TEXT NOT NULL, blender TEXT NOT NULL, comfy TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS media (id TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL, rel TEXT NOT NULL, scope TEXT NOT NULL, sha TEXT NOT NULL, size INTEGER NOT NULL, mime TEXT NOT NULL, origin TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS draft (category TEXT NOT NULL, flow INTEGER NOT NULL, values_json TEXT NOT NULL, PRIMARY KEY (category,flow));
        CREATE TABLE IF NOT EXISTS version (id TEXT PRIMARY KEY, category TEXT NOT NULL, flow INTEGER NOT NULL, values_json TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS adopted (category TEXT PRIMARY KEY, version_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS media_review (id TEXT PRIMARY KEY, media_id TEXT NOT NULL, sha TEXT NOT NULL, shot TEXT NOT NULL, seconds REAL NOT NULL, action TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS render (id TEXT PRIMARY KEY, output TEXT NOT NULL, project TEXT NOT NULL, artifact TEXT NOT NULL, status TEXT NOT NULL, config_rev INTEGER NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
        """)
        story.init(db)
        handoff.init(db)
        db.execute("INSERT OR IGNORE INTO settings VALUES (1,0,?,?,?,?)",(str(ROOT),str(OUTPUTS["A"]),str(APPROVED_BLENDER),APPROVED_COMFY[0]))
        files=[("预演合片 · 18 秒","previs","scene-01-formal-clay-review.mp4","video/mp4")]
        for shot in ("010","020","030","040"):
            files += [(f"S01-{shot} · 白模镜头","previs",f"s01-{shot}-clay.mp4","video/mp4"),
                      (f"S01-{shot} · 同机位白模首帧","key",f"s01-{shot}-clay-f0.png","image/png")]
        for title,cat,n,mime in files:
            rel=R6REL/n
            key=uuid.uuid5(uuid.NAMESPACE_URL,"nano-r6:"+rel.as_posix()).hex
            if db.execute("SELECT id FROM media WHERE id=?",(key,)).fetchone():continue
            if not (ROOT/rel).is_file():continue
            file=ensure_safe(ROOT/rel,R6,True)
            db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(key,title,cat,rel.as_posix(),"R6",digest(file),file.stat().st_size,mime,"真实 Windows Blender R6；静音导演预演，不是电影成片"))
        if R3.is_dir():
            for title,cat,n,mime in files:
                if cat!="previs" or mime!="video/mp4":continue
                rel=R3REL/n
                if not (ROOT/rel).is_file():continue
                key=uuid.uuid5(uuid.NAMESPACE_URL,"nano-r3:"+rel.as_posix()).hex
                if db.execute("SELECT id FROM media WHERE id=?",(key,)).fetchone():continue
                file=ensure_safe(ROOT/rel,R3,True)
                sha=digest(file)
                if db.execute("SELECT id FROM media WHERE sha=? AND scope='R6'",(sha,)).fetchone():continue
                db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(key,title+" · 历史 R3",cat,rel.as_posix(),"R3",sha,file.stat().st_size,mime,"原 Windows R3 历史预演；仅作同镜比较，不是当前交付"))
def get_settings(db):return dict(db.execute("SELECT revision,project,output,blender,comfy FROM settings WHERE id=1").fetchone())
def allowed_blenders(cfg=None):
    items=[BLENDER,APPROVED_BLENDER]
    cfg=cfg or scfg.load_config()
    for tool in cfg.get("tools",{}).values():
        if tool.get("kind")=="blender" and tool.get("transport")=="local_cli" and tool.get("executable"):
            p=Path(tool["executable"])
            if not any(eq(p,x) for x in items):items.append(p)
    return items
def allowed_comfy_endpoints(cfg=None):
    items=list(APPROVED_COMFY)
    for ep in scfg.approved_comfy_endpoints(cfg):
        if ep not in items:items.append(ep)
    return tuple(items)
def sync_legacy_settings_from_studio(db,cfg):
    sync=scfg.active_local_sync_values(cfg)
    cur=get_settings(db)
    allowed_comfy=allowed_comfy_endpoints(cfg)
    new_blender=sync["blender"] or cur["blender"]
    if sync["comfy"]:
        new_comfy=sync["comfy"]
    elif cur["comfy"] in allowed_comfy:
        new_comfy=cur["comfy"]
    else:
        new_comfy=allowed_comfy[0]
    if new_blender!=cur["blender"] or new_comfy!=cur["comfy"]:
        db.execute("UPDATE settings SET blender=?,comfy=?,revision=revision+1 WHERE id=1",(new_blender,new_comfy))
def historical_roots():
    raw=PROFILE.get("legacy_read_roots",[])
    if not isinstance(raw,list) or len(raw)>20:raise ValueError("Invalid history roots")
    result=[]
    for value in raw:
        p=Path(value)
        if not p.is_absolute() or len(p.parts)<3 or not p.is_dir() or str(p).startswith(("\\\\","//")):
            raise ValueError("Historical root must be an exact local existing directory")
        p=ensure_safe(p,p,require_file=False)
        if p==ROOT or p==HERE or p.is_relative_to(HERE) or str(p).casefold().startswith(("c:\\windows","c:\\program files")):
            raise ValueError("Refuse system/application directory as history")
        result.append(p)
    return result
def approved_output(path, *, write=False):
    p=Path(path)
    if not p.is_absolute() or not any(eq(p,o) for o in list(APPROVED_OUTPUTS.values())+([] if write else historical_roots())):raise ValueError("输出位置必须选择已批准的 A 或 B，拒绝其它目录。")
    if not p.exists() and any(eq(p,o) for o in OUTPUTS.values()):return ensure_safe(p,RUNTIME)
    return ensure_safe(p,p)
def pinned_path(row):
    if row["scope"] in {"R6","R3"}:return ensure_safe(ROOT/row["rel"],R6 if row["scope"]=="R6" else R3,True)
    return ensure_safe(approved_output(row["scope"])/row["rel"],approved_output(row["scope"]),True)
def media_position(row):
    match=re.search(r"s01-(010|020|030|040)",row["rel"],flags=re.I)
    if match:
        shot=match.group(0).upper()
        return shot,{"S01-010":6,"S01-020":3.5,"S01-030":3,"S01-040":5.5}[shot] if row["mime"]=="video/mp4" else 0
    if row["scope"] in {"R6","R3"} and row["mime"]=="video/mp4":return "第一场合片",18
    return "Blender 写入验证",0
def media_obj(row):
    known={k:row[k] for k in ("id","title","category","rel","scope","sha","mime","origin")}
    shot,duration=media_position(row)
    known.update(shot=shot,duration=duration)
    try:
        p=pinned_path(row)
        if p.stat().st_size!=row["size"] or digest(p)!=row["sha"]:raise ValueError("媒体 SHA 已改变")
        known["url"]=ORIGIN+"/media/"+row["id"]
        if Path(row["rel"]).name in {"s01-030-compose.png","s01-030-baseline.png"}:
            info=p.with_name("candidate-receipt.json")
            if info.is_file() and info.stat().st_size<16384:
                r=json.loads(info.read_text(encoding="utf8"))
                matching=(row["id"]==r.get("id") and row["sha"]==r.get("sha256")) or (row["id"]==r.get("baseline_id") and row["sha"]==r.get("baseline_sha256"))
                if matching:
                    known.update(source_frame=r.get("frame"),source_seconds=r.get("source_seconds"),pair_id=r.get("baseline_id") if row["id"]==r.get("id") else r.get("id"),effective_camera=r.get("effective_camera"))
    except (OSError,ValueError):
        known["error"]="文件缺失或变动，保留原 SHA，不显示替代文件。"
    return known
def formal_written():
    try:
        p=ensure_safe(ROOT/TEXT_SOURCE,(ROOT/TEXT_SOURCE).parent,True)
        if p.stat().st_size>1024*1024:raise ValueError("文字分镜源过大。")
        raw=p.read_bytes()
        doc=parse_written(raw)
        rows=raw.decode('utf-8-sig').splitlines()
        if doc['sha256']==reel.FORMAL_SHA and len(rows)>=88 and rows[79].startswith("### 镜头 03") and "4 秒" in rows[87]:
            line=re.search(r'“([^”]+)”',rows[85])
            if line:doc["cockpit_dialogue"]=line.group(1)
        return doc
    except (ValueError,OSError,UnicodeError,StopIteration) as exc:
        return {"id":TEXT_ID,"kind":"text_board","title":"正式文字分镜","error":"原稿缺失、内容变化或不再匹配已审核结构；不会以占位稿替代。"}
@mcp.resource(URI,mime_type="text/html;profile=mcp-app",meta={"ui":{"prefersBorder":True,"csp":{"connectDomains":[],"resourceDomains":[ORIGIN]}}})
def nano_v2_resource():return (HERE/"widget.html").read_text(encoding="utf8").replace("__NANO_ORIGIN__",ORIGIN)

@mcp.tool(annotations=RO,meta={"ui":CTX,"openai/outputTemplate":URI})
def nano_open() -> dict:
    """Open Nano Studio Windows v2, an MCP App for production and review."""
    return {"version":"nano-windows-v2","embedded":True}

def nano_state(include_test_only=False) -> dict:
    """Read the project workbench, the pinned R6 media catalogue and the saved settings."""
    with connect() as db:
        cur_settings=get_settings(db)
        studio=scfg.public_state(legacy_settings=cur_settings)
        cfg=studio["config"]
        blenders=[str(p) for p in allowed_blenders(cfg)]
        comfys=list(allowed_comfy_endpoints(cfg))
        return {"file_management":{**handoff.listing(db),"queue":handoff.queue(db,ROOT,ensure_safe,digest,ORIGIN)},"settings":cur_settings,"studio_config":studio,"written_storyboard":formal_written(),"story_candidates":[json.loads(r["info"]) for r in db.execute("SELECT info FROM story_candidate WHERE (? OR json_extract(info, '$.purpose') != 'test-only') ORDER BY rowid DESC LIMIT 200",(include_test_only,))],"machine_profile":{"name":"Nano local","file":"machine-profile.json","credentials":"none"},"groups":GROUPS,"categories":CATEGORIES,
                "choices":{"projects":[str(ROOT)],"outputs":list(map(str,APPROVED_OUTPUTS.values())),
                    "blenders":blenders,"comfy":comfys},
                "media":[media_obj(x) for x in db.execute("SELECT * FROM media WHERE id NOT IN (SELECT id FROM story_candidate) AND mime<>'application/x-subrip' ORDER BY rowid")],
                "drafts":[{"category":x["category"],"flow":x["flow"],"values":json.loads(x["values_json"])}
                          for x in db.execute("SELECT * FROM draft")],
                "versions":[{**dict(x),"values":json.loads(x["values_json"])} for x in db.execute("SELECT * FROM version ORDER BY rowid DESC LIMIT 400")],
                "adopted":dict(db.execute("SELECT category,version_id FROM adopted").fetchall()),
                "media_reviews":[dict(x) for x in db.execute("SELECT * FROM media_review ORDER BY rowid DESC LIMIT 100")],
                "renders":[dict(x) for x in db.execute("SELECT * FROM render ORDER BY rowid DESC LIMIT 30")]}

@mcp.tool(annotations=RW,meta=APP)
def nano_save_settings(revision:int|None=None,project:str="",output:str="",blender:str="",comfy:str="",action:str="legacy_settings",payload:dict[str,Any]|None=None) -> dict:
    """Manage storage settings, multi-node/API/local resources, workflow templates, profiles, and isolated secrets."""
    p=payload or {}
    act=action or "legacy_settings"
    if act=="legacy_settings":
        out=approved_output(output,write=True)
        if not eq(Path(project),ROOT) or not any(eq(Path(blender),x) for x in allowed_blenders()):raise ValueError("项目源和 Blender 必须选择已批准的本机值。")
        if comfy not in allowed_comfy_endpoints():raise ValueError("仅可选择配置范围内的 ComfyUI 地址。")
        rev_val=0 if revision is None else revision
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current=get_settings(db)
            if current["revision"]!=rev_val:raise ValueError("另一窗口修改了设置，重新读取后再保存。")
            db.execute("UPDATE settings SET project=?,output=?,blender=?,comfy=?,revision=revision+1 WHERE id=1",(str(ROOT),str(out),str(Path(blender)),comfy))
            return {"saved":True,"settings":get_settings(db),"moved_files":0}
    if act=="save_storage":
        out=approved_output(str(p.get("output") or output),write=True)
        proj=str(p.get("project") or project)
        if not eq(Path(proj),ROOT):raise ValueError("项目源必须选择已批准的本机值。")
        rev=p["revision"] if "revision" in p else (0 if revision is None else revision)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current=get_settings(db)
            if current["revision"]!=rev:raise ValueError("另一窗口修改了设置，重新读取后再保存。")
            db.execute("UPDATE settings SET project=?,output=?,revision=revision+1 WHERE id=1",(str(ROOT),str(out)))
            return {"saved":True,"settings":get_settings(db),"moved_files":0}
    if act=="save_secret":
        meta=scfg.set_secret(str(p.get("ref","")),str(p.get("value","")))
        return {"saved":True,"secrets_meta":meta}
    if act=="clear_secret":
        meta=scfg.clear_secret(str(p.get("ref","")))
        return {"saved":True,"secrets_meta":meta}
    if act=="export_config":
        return {"config":scfg.export_sanitized_config()}
    if act=="export_template":
        return {"template_bundle":scfg.export_template(str(p.get("template_id","")))}
    rev=p["revision"] if "revision" in p else revision
    if act=="switch_profile":
        cfg=scfg.switch_profile(str(p.get("profile_id","")),rev)
    elif act=="save_profile":
        cfg=scfg.upsert_profile(str(p.get("profile_id","")),p.get("profile") or {},rev,activate=bool(p.get("activate",False)))
    elif act=="duplicate_profile":
        cfg=scfg.duplicate_profile(str(p.get("source_id","")),str(p.get("new_id","")),str(p.get("label","")),rev,activate=bool(p.get("activate",True)))
    elif act=="delete_profile":
        cfg=scfg.delete_profile(str(p.get("profile_id","")),rev)
    elif act=="save_node":
        cfg=scfg.upsert_node(str(p.get("node_id","")),p.get("node") or {},rev)
    elif act=="delete_node":
        cfg=scfg.delete_node(str(p.get("node_id","")),rev)
    elif act=="save_tool":
        cfg=scfg.upsert_tool(str(p.get("tool_id","")),p.get("tool") or {},rev)
    elif act=="delete_tool":
        cfg=scfg.delete_tool(str(p.get("tool_id","")),rev)
    elif act=="save_template":
        cfg=scfg.upsert_template(str(p.get("template_id","")),p.get("template") or {},rev)
    elif act=="delete_template":
        cfg=scfg.delete_template(str(p.get("template_id","")),rev)
    elif act=="import_template":
        cfg=scfg.import_template(p.get("template_bundle") or p.get("template") or {},p.get("rebind_tool_id"),rev)
    elif act=="import_config":
        cfg=scfg.import_sanitized_config(p.get("config") or {},rev)
    else:
        raise ValueError(f"不支持的设置操作: {act}")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        sync_legacy_settings_from_studio(db,cfg)
        return {"saved":True,"settings":get_settings(db),"studio_config":scfg.public_state()}

def classify(category,flow):
    cat=CATEGORIES.get(category)
    if not cat or type(flow) is not int or not 0<=flow<len(cat[2]):raise ValueError("不支持的类别或工作流。")
    return cat

def nano_save_draft(category:str,flow:int,values:list[str],snapshot:bool=False) -> dict:
    """Persist a typed workflow draft. Snapshot copies that exact record into the independent review queue; nothing is generated."""
    cat=classify(category,flow)
    if len(values)!=len(cat[3]) or any(len(v)>700 for v in values):raise ValueError("字段与工作流不符或太长。")
    if snapshot and not all(v.strip() for v in values):raise ValueError("创建候选须填齐字段。")
    text=json.dumps(values,ensure_ascii=False)
    with connect() as db:
        db.execute("INSERT INTO draft VALUES (?,?,?) ON CONFLICT(category,flow) DO UPDATE SET values_json=excluded.values_json",(category,flow,text))
        key=None
        if snapshot:
            key=uuid.uuid4().hex
            db.execute("INSERT INTO version VALUES (?,?,?,?,?,?,?)",(key,category,flow,text,"待审","",now()))
        return {"saved":True,"candidate_id":key,"generated":False}

def nano_review_sheet(candidate_id:str,operation:Literal["approve","return","adopt"],note:str="") -> dict:
    """Review or separately adopt a local work sheet, not a source asset or GitHub delivery."""
    if operation=="adopt":raise ValueError("Legacy selection is historical; export and publish explicitly.")
    if len(note)>500 or (operation=="return" and not note.strip()):raise ValueError("退回需要理由，意见不超过 500 字。")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        q=db.execute("SELECT * FROM version WHERE id=?",(candidate_id,)).fetchone()
        if not q:raise ValueError("候选不存在。")
        current=db.execute("SELECT version_id FROM adopted WHERE category=?",(q["category"],)).fetchone()
        if current and current[0]==candidate_id:raise ValueError("当前采用版锁定；旧版历史不改。")
        if operation=="adopt":
            if q["status"]!="通过":raise ValueError("先通过，再单独采用。")
            db.execute("INSERT INTO adopted VALUES (?,?) ON CONFLICT(category) DO UPDATE SET version_id=excluded.version_id",(q["category"],candidate_id))
            return {"state":"已采用","official_asset_written":False}
        status="通过" if operation=="approve" else "退回"
        db.execute("UPDATE version SET status=?,note=? WHERE id=?",(status,note.strip(),candidate_id))
        return {"state":status,"official_asset_written":False}

def nano_visual_review(media_id:str,sha256:str,seconds:float,action:Literal["approve","return","adopt"],note:str="") -> dict:
    """Review the selected immutable preview at a known time; adoption is a separate local action, never publishes."""
    if action=="adopt":raise ValueError("Legacy selection is historical; export and publish explicitly.")
    if not math.isfinite(seconds) or seconds<0 or len(note)>500 or (action=="return" and not note.strip()):
        raise ValueError("审核时间和意见无效；退回要填理由。")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM media WHERE id=?",(media_id,)).fetchone()
        if not row or row["sha"]!=sha256:raise ValueError("媒体锁定版本不一致，请重开当前预览。")
        shot,duration=media_position(row)
        if seconds>duration+.035:raise ValueError("时间超出当前候选。")
        if digest(pinned_path(row))!=sha256:raise ValueError("文件已改动，不能记录审核。")
        old=db.execute("SELECT action FROM media_review WHERE media_id=? AND sha=? ORDER BY rowid DESC LIMIT 1",(media_id,sha256)).fetchone()
        if action=="adopt" and (row["scope"]!="R6" and not row["origin"].startswith("正式镜号制作候选") or not old or old[0]!="approve"):
            raise ValueError("只能单独采用已通过的当前预演或本轮构图候选；旧版和验证图不可采用。")
        if old and old[0]=="adopt":raise ValueError("该预演已在本机采用，不覆盖既有历史。")
        db.execute("INSERT INTO media_review VALUES (?,?,?,?,?,?,?,?)",(uuid.uuid4().hex,media_id,sha256,shot,round(seconds,3),action,note.strip(),now()))
    return {"state":{"approve":"审核通过","return":"退回","adopt":"本地采用"}[action],"previous_entries_kept":True,"official_asset_written":False}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):return None
opener=build_opener(ProxyHandler({}),NoRedirect())
def comfy_json(origin,path,limit=2*1024**2):
    with opener.open(origin+path,timeout=3) as r:
        data=r.read(limit+1)
        if len(data)>limit:raise ValueError("本机状态响应超限")
        return json.loads(data)
@mcp.tool(annotations=RO,meta=APP)
def nano_integrations(tool_id:str="",detect:bool=False) -> dict:
    """Check configured local tools, remote nodes, and API providers without triggering billed inference."""
    if detect:
        return {"detected":scfg.detect_local_tools(),"generated":False}
    if tool_id:
        return {"probe":scfg.probe_tool(tool_id),"generated":False}
    with connect() as db:s=get_settings(db)
    cfg=scfg.load_config(legacy_settings=s)
    exe=Path(s["blender"]); allowed=any(eq(exe,x) for x in allowed_blenders(cfg))
    result={"blender_exists":allowed and exe.is_file(),"blender_version":None,"comfy_online":False,"comfy_version":None,"h3_nodes":False,"generated":False}
    if result["blender_exists"]:
        try:
            r=subprocess.run([str(exe),"--version"],capture_output=True,text=True,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW)
            result["blender_version"]=r.stdout.splitlines()[0] if r.stdout else None
        except (OSError,subprocess.SubprocessError):pass
    try:
        if s["comfy"] not in allowed_comfy_endpoints(cfg):raise ValueError()
        stats=comfy_json(s["comfy"],"/system_stats")
        result.update(comfy_online=True,comfy_version=stats.get("system",{}).get("comfyui_version"))
        names=("MiniMaxH3ReferenceToVideo","MiniMaxH3AddGuide")
        result["h3_nodes"]=all(x in comfy_json(s["comfy"],"/object_info/"+x) for x in names)
    except (OSError,ValueError):pass
    result["studio_probes"]=scfg.probe_active_tools(cfg)
    result["note"]="仅检查节点连通性、鉴权状态与本地工具版本，不提交生成或计费任务。"
    return result

def nano_blender_smoke() -> dict:
    """Render one isolated 96x64 QA PNG using actual configured local Blender into the selected approved output directory."""
    if not RUN_LOCK.acquire(blocking=False):raise ValueError("已有验证任务，请勿同时启动。")
    try:
        with connect() as db:s=get_settings(db)
        out=approved_output(s["output"],write=True)
        key=uuid.uuid4().hex
        jobdir=ensure_safe(out/("nano-qa-"+key),out if out.is_dir() else RUNTIME)
        out.mkdir(exist_ok=True)
        jobdir.mkdir(exist_ok=False)
        target=jobdir/"checker.png"
        receipt={"id":key,"output":str(out),"artifact":str(target),"config_rev":s["revision"],"created_at":now()}
        with connect() as db:
            db.execute("INSERT INTO render VALUES (?,?,?,?,?,?,?,?)",(key,str(out),s["project"],str(target),"running",s["revision"],"",receipt["created_at"]))
        exe=ensure_safe(Path(s["blender"]),Path(s["blender"]).parent,True)
        if not any(eq(exe,x.resolve()) for x in allowed_blenders() if x.exists()):raise ValueError("Blender 可执行位置未获准。")
        args=[str(exe),"--disable-autoexec","--factory-startup","-b","--python-exit-code","1","--python",str(HERE/"smoke_scene.py"),"--",str(target)]
        ok=False
        try:
            rr=subprocess.run(args,cwd=jobdir,capture_output=True,timeout=70,creationflags=subprocess.CREATE_NO_WINDOW)
            (jobdir/"blender.log").write_bytes((rr.stdout+rr.stderr)[-131072:])
            ok=rr.returncode==0 and target.is_file() and target.stat().st_size>90 and target.read_bytes()[:8]==b"\x89PNG\r\n\x1a\n"
        except (OSError,subprocess.SubprocessError) as e:
            (jobdir/"blender.log").write_text(type(e).__name__,encoding="utf8")
        with connect() as db:
            sha=digest(target) if ok else ""
            status="succeeded" if ok else "failed"
            db.execute("UPDATE render SET status=?,detail=? WHERE id=?",(status,sha or "See blender.log in the job directory.",key))
            if ok:
                db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(key,"Blender · 本地写入验收","previs",target.relative_to(out).as_posix(),str(out),sha,target.stat().st_size,"image/png","真实本机 Blender 验证图；非项目镜头"))
        return {**receipt,"status":status,"sha256":sha,"project_written":False}
    finally:RUN_LOCK.release()

@mcp.tool(annotations=RW,meta={"ui":{"visibility":["model","app"]}})
def nano_artifact_manage(operation:Literal["browse","detail","review","use","register_receipt","handoff_queue","workpiece_detail","handoff_detail","review_handoff","publish_handoff","withdraw_handoff"],artifact_id:str="",sha256:str="",time_seconds:float=0,
                         review:Literal["approve","return"]="approve",note:str="",shot_id:str="",include_test_only:bool=False,dialogue_review:Literal["","approved-original-dialogue","absent","unverified","audition-heard-temp-dub"]="",review_dimension:Literal["","motion-continuity","film-art"]="",look_reference_sha256:str="",reviewed_full_clip:bool=False,white_model_sha256:str="",rendered_f0_sha256:str="",review_frame:int=0,handoff_checks:dict|None=None,handoff_review_id:str="",confirmed:bool=False,handoff_token:str="",expected_source_id:str="",expected_source_sha256:str="",expected_handoff_sha256:str="") -> dict:
    """产物管理：真实素材浏览、详情、审核或明确采用本地预演；不自动发布。register_receipt 仅查验本机诊断工单的既有自动登记。"""
    if operation in ("handoff_queue","workpiece_detail","handoff_detail","review_handoff","publish_handoff","withdraw_handoff"):
        with connect() as db:
            if operation=="handoff_queue":return {"shots":handoff.queue(db,ROOT,ensure_safe,digest,ORIGIN)}
            if operation=="workpiece_detail":return handoff.native_info(db,artifact_id,ROOT,approved_output,ensure_safe,digest)[0]
            def current_for(art):
                draft,_,_=handoff.challenge(ROOT,ensure_safe,digest,art["shot_id"],ORIGIN,get_settings(db))
                return draft
            def full_detail():
                art=handoff.detail(db,artifact_id,approved_output,ensure_safe,digest,ORIGIN)
                try:
                    draft=current_for(art)
                    art["current_matches"]=draft["expected_handoff_id"]==artifact_id
                    art["confirmation_token"]=draft["confirmation_token"] if art["current_matches"] else None
                except (OSError,ValueError):
                    art["current_matches"]=False
                    art["confirmation_token"]=None
                art["can_publish"]=art["can_publish"] and art["current_matches"]
                return art
            if operation=="handoff_detail":return full_detail()
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job or publication is active")
            try:
                if operation=="withdraw_handoff":
                    if not confirmed:raise ValueError("Confirm project library withdrawal")
                    return handoff.withdraw(db,artifact_id,note,now)
                art=handoff.detail(db,artifact_id,approved_output,ensure_safe,digest,ORIGIN)
                def guard():
                    draft=current_for(art)
                    handoff.assert_current(draft,handoff_token,expected_source_id,expected_source_sha256,expected_handoff_sha256)
                    if draft["expected_handoff_id"]!=artifact_id or (sha256,white_model_sha256,rendered_f0_sha256)!=(
                         draft["expected_handoff_sha256"],draft["files"]["white_model_video"]["sha256"],draft["files"]["rendered_first_frame"]["sha256"]):
                        raise ValueError("Current same-shot manifest or files changed; inspect again")
                guard()
                if operation=="review_handoff":
                    handoff.review(db,artifact_id,sha256,white_model_sha256,rendered_f0_sha256,review,note,
                        review_frame,handoff_checks,reviewed_full_clip,approved_output,ensure_safe,digest,ORIGIN,now)
                    guard()
                    return full_detail()
                if not confirmed:raise ValueError("Confirm explicit project library publication")
                cfg=get_settings(db)
                approved_output(cfg["output"],write=True)
                return handoff.publish(db,artifact_id,sha256,handoff_review_id,approved_output,ensure_safe,digest,ORIGIN,now,cfg,guard)
            finally:RUN_LOCK.release()
    if operation=="use":
        raise ValueError("Legacy selected versions are history, not a publish action. Use explicit export and project-library publication.")
    if operation=="browse":return nano_state(include_test_only)
    if artifact_id:
        with connect() as sdb:
            row=story.lookup(sdb,artifact_id)
            if row:
                a=story.get(sdb,row,approved_output,ensure_safe,ORIGIN)
                def cockpit_lock():
                    if a.get('h3_provenance',{}).get('source_profile')!=three.CAB4:return None
                    return film.registered_cockpit_lock(ROOT,ensure_safe,digest,a,approved_output(row["output"]))
                if operation=="detail":
                    if a['category']=='shot' and len(a.get('shots',[]))==1:
                        shot=a['shots'][0]
                        ref=film.metadata(ROOT,ensure_safe,shot['id'],ORIGIN)
                        a['film_review_reference']=ref
                        a['may_review_four_second_picture']=bool(
                           a.get('h3_provenance',{}).get('source_profile')==three.CAB4 and
                           film.exact_cockpit_four_second(a,cockpit_lock()))
                        a['film_motion_review']=film.current(a['history'],'motion-continuity',shot['id'],a['sha256'],shot['frames'])
                        a['film_art_review']=film.current(a['history'],'film-art',shot['id'],a['sha256'],shot['frames'],ref['sha256'] if ref else None)
                    return {"artifact":a,"history":a["history"]}
                if operation=="review":
                    pos=None
                    if a["mime"]=="video/mp4":pos=motion.position(a,shot_id,time_seconds)
                    elif time_seconds!=0:raise ValueError("Story reviews are scoped to the whole artifact or shot; time_seconds must be 0")
                    if review_dimension:
                        if dialogue_review:raise ValueError("Dialogue and picture review must be two separate judgements")
                        film.stamp(ROOT,ensure_safe,a,review,shot_id,pos,review_dimension,look_reference_sha256,reviewed_full_clip,cockpit_lock())
                    elif look_reference_sha256 or reviewed_full_clip:
                        raise ValueError("Structured review scope is required")
                    if a.get("audition"):
                        if (dialogue_review not in ("","audition-heard-temp-dub") or not note.strip() or
                            (review=="approve" and (dialogue_review!="audition-heard-temp-dub" or shot_id)) or
                            (review=="return" and dialogue_review)):
                            raise ValueError("Audition only: add a time-pinned note, or explicitly record a whole-clip human listening review; never adopts")
                        if dialogue_review:pos["dialogue_status"]=dialogue_review
                    elif dialogue_review:
                        if a["category"]!="shot" or a["scene"]!="act01/scene02" or (a.get("h3_provenance",{}).get("source_profile")!="cockpit-sync-r03" and not film.exact_cockpit_four_second(a,cockpit_lock())) or shot_id!="S02-03" or pos is None:
                            raise ValueError("Dialogue review is only for the exact generated S02-03 cockpit shot")
                        if dialogue_review=="approved-original-dialogue" and (review!="approve" or not a.get("h3_provenance",{}).get("raw_decoded",{}).get("audio")):
                            raise ValueError("Do not approve dialogue if audio stream or content approval is missing")
                        pos["dialogue_status"]=dialogue_review
                    story.review(sdb,a,sha256,shot_id,review,note,now,pos)
                    return {"artifact":story.get(sdb,row,approved_output,ensure_safe,ORIGIN),"formal_asset_written":False}
                raise ValueError("Scene candidate supports detail/review; approval does not adopt or replace formal assets")
    if review_dimension or look_reference_sha256 or reviewed_full_clip:
        raise ValueError("Scoped picture review requires a production shot candidate")
    if artifact_id==TEXT_ID:
        if operation!="detail":raise ValueError("正式文字分镜源是只读的；未初始化审改或重发布流程。")
        return {"artifact":formal_written(),"kind":"text_board","official_asset_written":False}
    with connect() as db:
        media=db.execute("SELECT * FROM media WHERE id=?",(artifact_id,)).fetchone()
        sheet=db.execute("SELECT * FROM version WHERE id=?",(artifact_id,)).fetchone()
    if not media and not sheet:raise ValueError("未知产物 ID。")
    if operation=="detail":
        if media:
            with connect() as db:
                history=[dict(r) for r in db.execute("SELECT * FROM media_review WHERE media_id=? ORDER BY rowid DESC",(artifact_id,))]
            return {"artifact":media_obj(media),"history":history}
        return {"artifact":{**dict(sheet),"values":json.loads(sheet["values_json"])},"kind":"本地要求清单，不是生成文件"}
    if operation=="register_receipt":
        if not media or media["scope"] in ("R6","R3"):raise ValueError("只有本机验证工单可查验自动登记，不支持任意文件导入。")
        return {"already_registered":True,"artifact":media_obj(media)}
    act="adopt" if operation=="use" else review
    return nano_visual_review(artifact_id,sha256,time_seconds,act,note) if media else nano_review_sheet(artifact_id,act,note)

LOOK=ROOT/relative('preview_source_blend','local/unconfigured/preview.blend')
LOOK_SHA=pin('nano_v2.look_sha')
def preview_plan(key,frame,zoom,shift_x):
    if type(frame) is not int or not 270<=frame<=285 or not math.isfinite(zoom) or not 1<=zoom<=1.2 or not math.isfinite(shift_x) or not -.04<=shift_x<=.04:
        raise ValueError("正式 S01-030 只允许帧 270–285、倍率 1–1.2、横向微移 ±0.04。")
    with connect() as db:
        row=db.execute("SELECT * FROM media WHERE id=?",(key,)).fetchone()
    if not row or row["scope"]!="R6" or row["rel"]!=(R6REL/"s01-030-clay.mp4").as_posix():
        raise ValueError("配方须基于已固定的 R6 S01-030 白模 MP4。")
    if digest(pinned_path(row))!=row["sha"]:raise ValueError("R6 基线媒体不再匹配。")
    source=ensure_safe(LOOK,LOOK.parent,True)
    if digest(source)!=LOOK_SHA:raise ValueError("批准的 Look BLEND SHA 已改变。")
    return {"workflow":"Blender · S01-030 构图候选单帧","based_on":key,"base_media_sha":row["sha"],"blend_sha":LOOK_SHA,
            "shot":"S01-030","frame":frame,"source_seconds":round((frame-229)/24,3),"zoom":zoom,"shift_x":shift_x,"resolution":[320,134],
            "engine":"local Blender CPU / no H3","output":"new PNG candidate + paired same-frame baseline + measured effective camera; never saves BLEND or overwrites source"}

def create_preview(key,frame,zoom,shift_x):
    if not RUN_LOCK.acquire(blocking=False):raise ValueError("当前有另一个本地渲染。")
    try:
        plan=preview_plan(key,frame,zoom,shift_x)
        with connect() as db:s=get_settings(db)
        exe=ensure_safe(Path(s["blender"]),Path(s["blender"]).parent,True)
        if not any(eq(exe,x.resolve()) for x in allowed_blenders() if x.exists()):raise ValueError("未获准的 Blender。")
        out=approved_output(s["output"],write=True)
        job=uuid.uuid4().hex
        jobdir=ensure_safe(out/("nano-compose-"+job),out if out.is_dir() else RUNTIME)
        out.mkdir(exist_ok=True);jobdir.mkdir(exist_ok=False)
        target=jobdir/"s01-030-compose.png"
        stamp=now()
        receipt={**plan,"id":job,"output_path":str(target),"output_config_revision":s["revision"],"created_at":stamp}
        with connect() as db:
            db.execute("INSERT INTO render VALUES (?,?,?,?,?,?,?,?)",(job,str(out),s["project"],str(target),"running",s["revision"],"production-preview",stamp))
        args=[str(exe),"--disable-autoexec","--factory-startup","-b",str(LOOK),"--python-exit-code","1","--python",str(HERE/"compose_s030.py"),"--",
              json.dumps({"path":str(target),"frame":frame,"zoom":zoom,"shift_x":shift_x})]
        baseline=jobdir/"s01-030-baseline.png"
        effective=None
        ok=False
        try:
            r=subprocess.run(args,cwd=jobdir,capture_output=True,timeout=140,creationflags=subprocess.CREATE_NO_WINDOW)
            (jobdir/"blender.log").write_bytes((r.stdout+r.stderr)[-200000:])
            ok=r.returncode==0 and target.is_file() and target.read_bytes()[:8]==b"\x89PNG\r\n\x1a\n"
            mfile=jobdir/"effective-camera.json"
            if ok and mfile.is_file() and mfile.stat().st_size<8192 and baseline.is_file() and baseline.read_bytes()[:8]==b"\x89PNG\r\n\x1a\n":
                effective=json.loads(mfile.read_text(encoding="utf8"))
                b=effective.get("baseline",{});v=effective.get("effective",{})
                ok=(effective.get("requested")=={"frame":frame,"zoom":zoom,"shift_x":shift_x} and
                    b.get("frame")==v.get("frame")==frame and
                    math.isclose(v.get("lens_mm",-1),b.get("lens_mm",0)*zoom,abs_tol=.0002) and
                    math.isclose(v.get("shift_x",-1),b.get("shift_x",0)+shift_x,abs_tol=.00002) and
                    ((zoom==1 and shift_x==0) or digest(baseline)!=digest(target)))
            else:
                ok=False
        except (OSError,ValueError,TypeError,subprocess.SubprocessError) as error:
            (jobdir/"blender.log").write_text(type(error).__name__,encoding="utf8")
        sha=digest(target) if ok else ""
        status="succeeded" if ok else "failed"
        base_id=uuid.uuid5(uuid.NAMESPACE_URL,"nano-compose-reference:"+job).hex if ok else None
        base_sha=digest(baseline) if ok else None
        with connect() as db:
            db.execute("UPDATE render SET status=?,detail=? WHERE id=?",(status,sha or "See blender.log",job))
            if ok:
                db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(job,"S01-030 · 新构图候选 "+job[:8],"key",target.relative_to(out).as_posix(),
                           str(out),sha,target.stat().st_size,"image/png",f"正式镜号制作候选 · 基于 R6 已锁定，Blender CPU，源帧 {frame} / {plan['source_seconds']} 秒。非成片；不覆盖 R6。"))
                db.execute("INSERT INTO media VALUES (?,?,?,?,?,?,?,?,?)",(base_id,"S01-030 · 同帧原始基线 "+job[:8],"key",baseline.relative_to(out).as_posix(),
                           str(out),base_sha,baseline.stat().st_size,"image/png",f"同一 Blender 工程同帧基线 · 没有镜头修正 · 原片源帧 {frame} / {plan['source_seconds']} 秒，仅供比对。"))
        receipt.update(status=status,sha256=sha,project_written=False,inference=False,baseline_id=base_id,baseline_sha256=base_sha,baseline_path=str(baseline) if ok else None,effective_camera=effective if ok else None)
        (jobdir/"candidate-receipt.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf8")
        return receipt
    finally:RUN_LOCK.release()
@mcp.tool(annotations=RW,meta={"ui":{"visibility":["model","app"]}})
def nano_artifact_edit(operation:Literal["plan","save_requirement","snapshot_requirement","verify_output","status","plan_preview","execute_preview","create_candidate","register_scene_video","h3_status","h3_prepare","h3_submit","h3_collect","register_h3","plan_reel","execute_reel","plan_reel_audition","register_reel_audition","inspect_clip_handoff","register_production_workpiece","export_clip_handoff","plan_h3_derivative","register_h3_derivative"],
                       category:str="previs",workflow:int=0,values:list[str]|None=None,artifact_id:str="",
                       confirmed:bool=False, job_id:str="",frame:int=276,zoom:float=1.12,shift_x:float=0,
                       title:str="",source_sha256:str="",shot_ids:list[str]|None=None,markdown:str="",
                       shot_text:dict[str,dict[str,str]]|None=None,png_base64:str="",predecessor_id:str="",
                       predecessor_sha256:str="",upstream_id:str="",upstream_sha256:str="",prompt:str="",purpose:Literal["production","test-only"]="production",source_key:str="",media_sha256:str="",shot_id:str="S01-030",reel_shots:list[dict[str,str]]|None=None,dialogue_status:Literal["approved-original-dialogue","approved-temp-dub","dialogue-unverified-cut"]="dialogue-unverified-cut",caption_cue:dict|None=None,delivery_intent:Literal["review-draft","film-picture-review"]="review-draft",handoff_token:str="",expected_source_id:str="",expected_source_sha256:str="",expected_handoff_sha256:str="") -> dict:
    """Create immutable outline, text storyboard, or PNG board candidates with create_candidate. 产物编辑：工作流计划、要求记录、隔离真实写入诊断与回执。正式 H3 与剪辑仅支持已配置、受保护的流程，且不产生假媒体。"""
    if operation in {"plan_h3_derivative","register_h3_derivative"}:
        if (category!="shot" or source_key not in derivative.EDITORIAL_PROFILES or
            shot_id!=derivative.edit_scope(source_key)[0] or purpose!="production"):
            raise ValueError("Use the exact machine-bound editorial profile and shot")
        with connect() as db:
            g=h3.adapter(ensure_safe,digest)
            if operation=="plan_h3_derivative":
                return derivative.design(db,story,g,artifact_id,media_sha256,approved_output,ensure_safe,digest,ORIGIN,formal_written(),source_key)[0]
            if not confirmed:raise ValueError("Explicit confirmation is required to register this existing verified local edit")
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
            try:
                settings=get_settings(db);approved_output(settings["output"],write=True)
                return derivative.register(g,db,story,settings,artifact_id,media_sha256,approved_output,ensure_safe,digest,ORIGIN,formal_written(),now,h3.decoded,source_key)
            finally:RUN_LOCK.release()
    if operation in {"inspect_clip_handoff","register_production_workpiece","export_clip_handoff"}:
        if category!="shot" or purpose!="production":
            raise ValueError("Clip handoff belongs to the production shot workbench")
        with connect() as db:
            def state():
                return handoff.challenge(ROOT,ensure_safe,digest,shot_id,ORIGIN,get_settings(db))
            if operation=="inspect_clip_handoff":return state()[0]
            if not confirmed:raise ValueError("Confirm creating the exact independent work or delivery file")
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job or publication is active")
            try:
                def guard():
                    result=state()
                    handoff.assert_current(result[0],handoff_token,expected_source_id,expected_source_sha256,expected_handoff_sha256)
                    return result
                snapshot=guard(); art,raw,_=snapshot
                cfg=get_settings(db);approved_output(cfg["output"],write=True)
                if operation=="register_production_workpiece":
                    return handoff.snapshot_work(db,art,raw,approved_output,ensure_safe,digest,shot_id,cfg,now,guard)
                recipe=handoff.export_plan(ROOT,ensure_safe,digest,shot_id,ORIGIN,snapshot)
                result=handoff.export(db,ROOT,approved_output,ensure_safe,digest,shot_id,ORIGIN,cfg,now,handoff.decode_video,recipe,guard)
                result["confirmation_token"]=handoff_token
                result["current_matches"]=True
                return result
            finally:RUN_LOCK.release()
    if operation in {"plan_reel_audition","register_reel_audition"}:
        if delivery_intent!="review-draft" or source_key!=audition.PROFILE or category!="edit" or purpose!="production" or dialogue_status!="dialogue-unverified-cut":
            raise ValueError("No other source, scope, or dialogue approval is allowed for this audition")
        with connect() as db:
            args=(db,story,reel_shots or [],formal_written(),approved_output,ensure_safe,digest,ORIGIN,ROOT,artifact_id,media_sha256,caption_cue)
            if operation=="plan_reel_audition":return audition.details(*args)[0]
            if not confirmed:raise ValueError("Confirm the preview-only registration")
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
            try:
                st=get_settings(db);approved_output(st["output"],write=True)
                return audition.register(*args,st,now)
            finally:RUN_LOCK.release()
    if operation in {"plan_reel","execute_reel"}:
        with connect() as db:
            if operation=="plan_reel":return reel.plan(db,story,reel_shots or [],formal_written(),approved_output,ensure_safe,ORIGIN,dialogue_status,caption_cue,source_key,ROOT,delivery_intent)[0]
            if not confirmed:raise ValueError("Explicit confirmation required to encode an approved-shot edit")
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
            try:
                approved_output(get_settings(db)["output"],write=True)
                return reel.execute(db,story,reel_shots or [],formal_written(),approved_output,ensure_safe,digest,now,ORIGIN,get_settings(db),dialogue_status,caption_cue,source_key,ROOT,delivery_intent)
            finally:RUN_LOCK.release()
    if source_key==exterior.PROFILE and operation in {"h3_status","h3_prepare","h3_submit","h3_collect"}:
        if category!="shot" or purpose!="production":raise ValueError("Exterior production shot scope required")
        with connect() as db:
            g=h3.adapter(ensure_safe,digest);cfg=get_settings(db)
            if operation=="h3_status":
                return exterior.operate(g,cfg,formal_written(),shot_id,ensure_safe,digest,h3.read_doc,h3.decoded,operation,False)
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
            try:return exterior.operate(g,cfg,formal_written(),shot_id,ensure_safe,digest,h3.read_doc,h3.decoded,operation,confirmed)
            finally:RUN_LOCK.release()
    if source_key in three.PROFILES and operation in {"h3_status","h3_prepare","h3_submit","h3_collect"}:
        with connect() as db:
            g=h3.adapter(ensure_safe,digest);cfg=get_settings(db)
            if operation=="h3_status":
                return three.state(g,cfg,formal_written(),shot_id,ensure_safe,digest,h3.read_doc,h3.decoded,operation,False,source_key)
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
            try:return three.state(g,cfg,formal_written(),shot_id,ensure_safe,digest,h3.read_doc,h3.decoded,operation,confirmed,source_key)
            finally:RUN_LOCK.release()
    if source_key==cabin.PROFILE and operation in {"h3_status","h3_prepare","h3_submit","h3_collect"}:
        if shot_id!=cabin.SHOT:raise ValueError("Choose the precise Scene 02 Shot 03")
        with connect() as db:
            g=h3.adapter(ensure_safe,digest);cfg=get_settings(db);doc=formal_written()
            if operation=="h3_status":
                return cabin.status(g,cfg,doc,shot_id,h3.read_doc,ensure_safe,digest,h3.decoded)
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
            try:
                cooked=lambda verify:cabin.cooked(g,cfg,doc,shot_id,h3.read_doc,ensure_safe,digest,h3.decoded,upload=verify)
                if operation=="h3_prepare":
                    info,bundle=cabin.inspect(g,cfg,doc,shot_id,h3.read_doc,ensure_safe,digest)
                    return h3prep.prepare_verified_bundle(g,shot_id,confirmed,info,bundle,cooked)
                if not confirmed:raise ValueError("Explicit confirmation is required for cabin submission or collection")
                base,plan,_=cooked(operation=="h3_submit")
                if operation=="h3_submit":
                    if any((base/name).exists() for name in ("submission.json","execution.json")):
                        raise ValueError("Existing or uncertain prior cockpit submission; no duplicate")
                    live=g.nano_h3_status()
                    if not live.get("h3_execute_ready"):return {"status":"blocked","submitted":False,"live":live}
                    return g.run("clip",plan["task"],"comfyui",["submit",(base/"work/batch.json").relative_to(ROOT).as_posix()],False,["work/batch.json"])
                collected=base/"outputs.json"
                if collected.is_file():
                    rows=h3.read_doc(collected,ensure_safe,base)
                    if not isinstance(rows,list) or not rows:raise ValueError("Existing cockpit receipt incomplete; no overwrite")
                    for row in rows:
                        if not re.fullmatch(r"output/[0-9]+-[A-Za-z0-9_.-]+",row.get("local","")):raise ValueError("Invalid cockpit output receipt")
                        ensure_safe(base/row["local"],base/"output",True)
                    return {"status":"already-collected","collected":True}
                if not (base/"submission.json").is_file():return {"status":"not-submitted","collected":False}
                return g.run("clip",plan["task"],"comfyui",["collect",plan["task"]],False)
            finally:RUN_LOCK.release()
    if operation=="h3_prepare":
        if source_key!="r6-original":raise ValueError("Choose explicit r6-original; this preparation is only for 010/020")
        if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active")
        try:
            with connect() as db:
                return h3prep.prepare(h3.adapter(ensure_safe,digest),get_settings(db),formal_written(),shot_id,confirmed,h3.read_doc,ensure_safe,digest)
        finally:RUN_LOCK.release()
    if operation=="h3_status" and source_key==cockpit.PROFILE:
        if shot_id!="S02-03":raise ValueError("Cockpit profile is only for the legacy Scene 02 Shot 03")
        return cockpit.readiness(ROOT)
    if operation in {"h3_status","h3_submit","h3_collect","register_h3"}:
        with connect() as db:
            cfg=get_settings(db)
            if source_key not in ("","r6-original",revised.KEY,cabin.PROFILE,*three.PROFILES,exterior.PROFILE):raise ValueError("Unknown H3 source profile")
            destination=h3.adapter(ensure_safe,digest) if source_key==revised.KEY else None
            def revised_call():
                return revised.operate(operation,db,story,destination,cfg,ROOT,approved_output,ensure_safe,digest,formal_written(),now,ORIGIN,shot_id,confirmed,h3.read_doc,h3.decoded)
            if operation=="h3_status":
                return revised_call() if destination else h3.run(operation,shot_id,False,cfg,ensure_safe,digest)
            if not RUN_LOCK.acquire(blocking=False):raise ValueError("A local Nano job is already active.")
            try:
                if operation=="register_h3":
                    if source_key in (*three.PROFILES,exterior.PROFILE) and (category!="shot" or purpose!="production" or delivery_intent!="review-draft"):
                        raise ValueError("H3 registration is a shot-category candidate, not a release")
                    if not confirmed:raise ValueError("Explicit candidate registration confirmation is required")
                    approved_output(get_settings(db)["output"],write=True)
                    return h3.register(db,story,cfg,ROOT,approved_output,ensure_safe,digest,formal_written(),now,ORIGIN,shot_id,source_sha256,media_sha256,purpose,job_id,source_key)
                if destination:return revised_call()
                return h3.run(operation,shot_id,confirmed,cfg,ensure_safe,digest)
            finally:RUN_LOCK.release()
    if operation=="register_scene_video":
        if category!="previs":raise ValueError("This scoped video registers as previs")
        if source_key==cockpit.PROFILE:
            with connect() as db:
                approved_output(get_settings(db)["output"],write=True)
                return cockpit.motion_import(db,story,get_settings(db),ROOT,approved_output,ensure_safe,digest,formal_written(),now,ORIGIN,purpose,media_sha256,source_sha256,shot_ids or [])

        with connect() as db:
            approved_output(get_settings(db)["output"],write=True)
            return motion.pin_video(db,story,get_settings(db),ROOT,approved_output,ensure_safe,digest,formal_written(),now,ORIGIN,source_key,media_sha256,source_sha256,shot_ids or [],artifact_id,upstream_sha256,purpose)
    if operation=="create_candidate":
        classify(category,workflow)
        with connect() as db:
            approved_output(get_settings(db)["output"],write=True)
            return story.candidate(db,get_settings(db),approved_output,ensure_safe,formal_written(),now,category,workflow,title,source_sha256,shot_ids or [],markdown,shot_text or {},png_base64,predecessor_id,predecessor_sha256,upstream_id,upstream_sha256,prompt,ORIGIN,purpose)
    if operation=="status":
        with connect() as db:r=db.execute("SELECT * FROM render WHERE id=?",(job_id,)).fetchone()
        return dict(r) if r else {"status":"unknown-or-production-edit-not-connected"}
    if operation=="plan_preview":return preview_plan(artifact_id,frame,zoom,shift_x)
    if operation=="execute_preview":
        if not confirmed:raise ValueError("请明确确认生成一张新的候选 PNG；不会覆盖源。")
        return create_preview(artifact_id,frame,zoom,shift_x)
    if operation=="verify_output":
        if not confirmed:raise ValueError("需要明确确认只执行隔离的 Blender 验证图。")
        return nano_blender_smoke()
    cat=classify(category,workflow)
    if category=="text_board":
        if operation!="plan":raise ValueError("文字分镜只接入只读核对和流程规划，不能直接改稿或发布。")
        doc=formal_written()
        if doc.get("error"):return {"available":False,"source_status":doc["error"]}
        if artifact_id and artifact_id!=TEXT_ID:raise ValueError("不可混用其它文字作为 v001 的源。")
        return {"category":"text_board","workflow":cat[2][workflow],"source":doc["source"],"artifact_id":TEXT_ID,
                "version":doc["version"],"sha256":doc["sha256"],"fps":doc["fps"],"scope_lines":doc["scope_lines"],
                "shots":[{k:s[k] for k in ("id","in_frame","out_frame_exclusive","frames")} for s in doc["shots"]],
                "comparison_note":doc["comparison_note"],"formal_submit_available":False,"create_candidate_available":True,"note":"只读，不生成、不发布。"}
    if operation=="plan":
        return {"category":category,"target":cat[1],"workflow":cat[2][workflow],"based_on":artifact_id or None,
                "fields":cat[3],"formal_submit_available":False,"regenerate_available":False,
                "note":"这是工作流与输入要求，不是生成；本版只提供已批准位置的 Blender 写入验证。"}
    return nano_save_draft(category,workflow,values or [],operation=="snapshot_requirement")

@mcp.custom_route("/health",methods=["GET"])
async def health(request):return JSONResponse({"status":"ok","surface":"MCP resource only","version":"v2"})

@mcp.custom_route("/handoff-source/{shot}/{role}/{sha}",methods=["GET","HEAD"])
async def handoff_source_preview(request):
    shot,role,sha=(request.path_params[x] for x in ("shot","role","sha"))
    if role not in (*handoff.ROLE,"gray_first_frame"):return PlainTextResponse("Not found",status_code=404)
    try:
        p,paths,_=handoff.inspection(ROOT,ensure_safe,digest,shot,ORIGIN)
        found=p.get("gray_reference",{}) if role=="gray_first_frame" else p["files"].get(role,{})
        if found.get("sha256")!=sha:raise ValueError()
        return FileResponse(paths[role],media_type=found["mime"],
                            headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Cross-Origin-Resource-Policy":"cross-origin"})
    except (ValueError,OSError):return PlainTextResponse("Not found",status_code=404)

@mcp.custom_route("/handoff-export/{key}/{role}/{sha}",methods=["GET","HEAD"])
async def handoff_export_preview(request):
    key,role,sha=(request.path_params[x] for x in ("key","role","sha"))
    if role not in (*handoff.ROLE,"gray_first_frame"):return PlainTextResponse("Not found",status_code=404)
    try:
        with connect() as db:
            item,out=handoff.load(db,"clip_handoff_export",key); f=item["gray_reference"] if role=="gray_first_frame" else item["files"][role]
            path=ensure_safe(approved_output(out)/f["relative_path"],approved_output(out),True)
            if f["sha256"]!=sha or digest(path)!=sha:raise ValueError()
        return FileResponse(path,media_type=f["mime"],
                            headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Cross-Origin-Resource-Policy":"cross-origin"})
    except (ValueError,OSError,KeyError):return PlainTextResponse("Not found",status_code=404)

@mcp.custom_route("/film-reference/{shot}/{sha}",methods=["GET"])
async def film_reference(request):
    from starlette.responses import Response
    try:
        r=film.reference(ROOT,ensure_safe,request.path_params["shot"])
        if r and r[0]==request.path_params["sha"]:
            return Response(r[1],media_type="image/png",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Cross-Origin-Resource-Policy":"cross-origin"})
    except (ValueError,OSError):pass
    return PlainTextResponse("Not found",status_code=404)

@mcp.custom_route("/media/{key}",methods=["GET","HEAD"])
async def media_file(request):
    key=request.path_params["key"]
    if not re.fullmatch(r"[0-9a-f]{32}",key):return PlainTextResponse("Not found",status_code=404)
    with connect() as db:r=db.execute("SELECT * FROM media WHERE id=?",(key,)).fetchone()
    if not r:return PlainTextResponse("Not found",status_code=404)
    try:
        path=pinned_path(r)
        if path.stat().st_size!=r["size"] or digest(path)!=r["sha"]:raise ValueError()
        return FileResponse(path,media_type=r["mime"],headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Cross-Origin-Resource-Policy":"cross-origin"})
    except (OSError,ValueError):return PlainTextResponse("Not found",status_code=404)

if __name__=="__main__":
    initialize()
    if "--stdio" in sys.argv:mcp.run(transport="stdio")
    else:
        import uvicorn
        app=CORSMiddleware(mcp.streamable_http_app(),allow_origins=REFS,allow_methods=["GET","HEAD","POST"],allow_headers=["Accept","Content-Type","Mcp-Session-Id","Mcp-Protocol-Version"],expose_headers=["Mcp-Session-Id"])
        uvicorn.run(TrustedHostMiddleware(app,allowed_hosts=["127.0.0.1","localhost"]),host="127.0.0.1",port=PORT,access_log=False)
