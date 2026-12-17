"""Copy a consistent local SQLite history without moving or deleting old files."""
import argparse,json,sqlite3,tempfile
from pathlib import Path

def migrate(src,dest,apply):
    src=src.resolve(strict=True);dest=dest.resolve()
    if src==dest:raise ValueError('Migration source and destination must differ')
    old=src/'studio-v2.sqlite3';new=dest/old.name
    if any(x.exists() for x in (new,dest/'machine-profile.json',dest/'production-pins.json',dest/'production-bindings.json')):raise ValueError('Destination already populated; no overwrite')
    def clean(p):
        if p.is_symlink() or (p.exists() and getattr(p.lstat(),'st_file_attributes',0)&1024):raise ValueError('No links in migration root')
    for q in [old,*old.parents,dest,*dest.parents]:
        clean(q)
    with sqlite3.connect(old.as_uri()+'?mode=ro',uri=True) as s:
        s.row_factory=sqlite3.Row
        setting=dict(s.execute('select * from settings where id=1').fetchone())
        identity=[{k:r[k] for k in ('id','sha')} for r in s.execute("select id,sha from media order by id")]
        categories=s.execute("select count(*) from story_candidate").fetchone()[0]
        reviews=s.execute("select count(*) from story_review").fetchone()[0]
        profile={'schema':1,'blender_executable':setting['blender'],'comfyui_loopback':[setting['comfy']],
                 'approved_output_roots':[],'legacy_read_roots':[str(p) for p in (src/'output-A',src/'output-B') if p.is_dir()]}
        old_profile=src/'machine-profile.json'
        if old_profile.is_file():
            clean(old_profile)
            raw=json.loads(old_profile.read_text(encoding='utf-8-sig'))
            profile['legacy_read_roots'].extend(str(Path(x).resolve()) for x in raw.get('approved_output_roots',[])+raw.get('legacy_read_roots',[]) if Path(x).is_dir())
            for key in ('blender_executable','comfyui_loopback','ffmpeg_executable'):
                if raw.get(key):profile[key]=raw[key]
        output=Path(setting['output'])
        if output.is_dir() and str(output) not in profile['legacy_read_roots']:
            profile['legacy_read_roots'].append(str(output))
        profile['legacy_read_roots']=list(dict.fromkeys(profile['legacy_read_roots']))
        if apply:
            dest.mkdir(parents=True,exist_ok=True)
            # Reserve the final path; sqlite backup writes into a new empty file only.
            with new.open('xb'):pass
            with sqlite3.connect(new) as d:
                s.backup(d)
                if d.execute('pragma integrity_check').fetchone()[0]!='ok':raise ValueError('Migration target corrupt')
                clone=[dict(zip(('id','sha'),r)) for r in d.execute('select id,sha from media order by id')]
                if identity!=clone or d.execute('select count(*) from story_review').fetchone()[0]!=reviews:raise ValueError('Review/media snapshot changed; do not use this copy')
                d.execute("update settings set output=?,revision=revision+1 where id=1",(str(dest/'output-A'),))
            with (dest/'machine-profile.json').open('x',encoding='utf8') as f:json.dump(profile,f,ensure_ascii=False,indent=2)
    return {'applied':apply,'candidates':categories,'story_reviews':reviews,'media_rows':len(identity),'production_assets_changed':False,'old_runtime_retained':True}

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('old_runtime',type=Path);p.add_argument('new_runtime',type=Path);p.add_argument('--apply',action='store_true')
    a=p.parse_args()
    print(json.dumps(migrate(a.old_runtime,a.new_runtime,a.apply)))
