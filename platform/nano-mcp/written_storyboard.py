from runtime_config import binding, relative, slug
from runtime_config import pin, executable, RUNTIME
"""Read-only prepared lens on one verified local Markdown source. Never edits the manuscript."""
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re

SOURCE=relative('formal_storyboard_document','local/unconfigured/storyboard.md')
SOURCE_SHA=pin('cockpit_profile.formal_sha')
SOURCE_COMMIT="0a454d094b8aa1d9a172bd64eac5e9a303f61791"
DOC_ID=slug('formal_storyboard_id','project-scene01-text-board-v001')
IDS=("S01-010","S01-020","S01-030","S01-040")
VERSION="v001"
FPS=24

def mark(frame):
    secs,ff=divmod(frame,FPS)
    mins,ss=divmod(secs,60)
    return f"{mins:02d}:{ss:02d}:{ff:02d}"

def parse(raw:bytes):
    sha=sha256(raw).hexdigest()
    if sha!=SOURCE_SHA:raise ValueError("原稿 SHA-256 已变化，必须重新核对并锁定，不能把它当 v001。")
    lines=raw.decode("utf-8-sig").splitlines()
    ids="|".join(IDS)
    row_pat=re.compile(r"^\|\s*\*\*("+ids+r")\*\*\s*\|")
    title_pat=re.compile(r"^#### ("+ids+r") · (.+)$")
    rows={}
    for i,line in enumerate(lines):
        m=row_pat.match(line)
        if m:
            parts=[x.strip() for x in line.strip("|").split("|")]
            if len(parts)!=6 or m.group(1) in rows:raise ValueError("文字分镜镜号表不是已审核格式。")
            rows[m.group(1)]=(i,parts)
    scene_start=next(i for i,t in enumerate(lines) if t.startswith("### 场次 1 ·"))
    scene_end=next(i for i,t in enumerate(lines[scene_start+1:],scene_start+1) if t=="---")
    seq=[(i,m) for i,line in enumerate(lines[scene_start:scene_end],scene_start) if (m:=title_pat.match(line))]
    if tuple(m.group(1) for _,m in seq)!=IDS or set(rows)!=set(IDS):raise ValueError("正式场次不是预期的四镜。")
    p=0;shots=[]
    for n,(i,m) in enumerate(seq):
        name=m.group(1);line_no,row=rows[name];end=seq[n+1][0] if n<len(seq)-1 else scene_end
        total=Decimal(row[4].removesuffix("s"))*FPS
        if total!=int(total):raise ValueError("源镜长不能对齐 24 fps 的整数帧。")
        paragraphs=[t.strip() for t in lines[i+1:end] if t.strip()]
        def sentences(text):return [x.strip() for x in re.split("(?<=[。！？])",text) if x.strip()]
        # Exact extracts from the two original paragraph roles for each shot.
        if n==0:
            beats=paragraphs[:-1];sound=paragraphs[-1];cut=sentences(beats[-1])[-1]
        elif n==1:
            beats=paragraphs[:-1];sound=paragraphs[-1];cut=sentences(sound)[0]
        elif n==2:
            beats=paragraphs[:-1];sound,cut=sentences(paragraphs[-1])
        else:
            beats=paragraphs[:-1];sound=paragraphs[-1];cut=sentences(beats[-1])[-1]
        size=int(total)
        shots.append({"id":name,"title":m.group(2),"shot_table":"act01-scene01-official","shot_table_version":VERSION,
            "project_id":slug('logical_project_id','sample-project'),"act_id":"act01","scene_id":"scene01",
            "in_frame":p,"out_frame_exclusive":p+size,"frames":size,
            "in_timecode":mark(p),"out_timecode_exclusive":mark(p+size),"seconds":format(total/FPS,"f"),
            "framing":row[1],"camera":row[2],"action_summary":row[3],"reference":row[5],
            "beats_original":beats,"sound_original":sound,"cut_original":cut,"table_line":line_no+1,
            "section_lines":[i+1,end],"raw_markdown":"\n".join(lines[i:end]).rstrip()})
        p+=size
    if p!=432 or "24 fps" not in lines[scene_start+2]:raise ValueError("场次规格不符合已锁定的 18 秒 / 24 fps。")
    earlier=[t for t in lines[:scene_start] if "场次 1 正式版本" in t]
    return {"id":DOC_ID,"kind":"text_board","title":"第一场 · 正式文字分镜","status":"项目正式源（本应用只读）",
            "version":VERSION,"source":SOURCE.as_posix(),"source_commit":SOURCE_COMMIT,"sha256":sha,
            "scene_title":lines[scene_start].removeprefix("### "),"scene_spec_original":lines[scene_start+2],
            "scene_description_original":lines[scene_start+4],"scope_lines":[scene_start+1,scene_end],"fps":{"numerator":FPS,"denominator":1},
            "frames":p,"shots":shots,"comparison":None,
            "comparison_note":"紧邻上游版本 5090d17 与当前 0a454d0 仅移动路径（R100）；再旧版本是原 01/02 两镜，不能当作同四镜号的逐镜对照。本轮无同镜可比稿。",
            "version_note_original":earlier[0] if earlier else "",
            "raw_markdown":"\n".join(lines[scene_start:scene_end]).rstrip()}
