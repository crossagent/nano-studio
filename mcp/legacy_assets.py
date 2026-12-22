import os
from pathlib import Path
import base64
import hashlib
import json
import re
from core.storage.files import BASE, safe

MAX_TEXT = 256 * 1024
PHOTO_LIMIT = 5 * 1024 * 1024
VIDEO_LIMIT = 2 * 1024 * 1024
ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}')


def mounts_path():
    config=Path(os.getenv('STUDIO_CONFIG',BASE/'studio.local.json')).absolute()
    return config.with_name('studio.adopted.local.json')


def mounts(manifest):
    try:
        path=mounts_path()
        with safe(path).open('rb') as f:
            raw=f.read(64*1024+1)
        if len(raw)>64*1024:
            return {}
        cfg=json.loads(raw.decode('utf-8-sig'))
        row=cfg.get('projects',{}).get(manifest['name'],{})
        return row if isinstance(row,dict) else {}
    except (OSError,AttributeError,KeyError,TypeError,ValueError):
        return {}


def read_limited(project, path, limit):
    path=Path(path)
    if path.is_absolute() or '..' in path.parts or path.parts[:1]!=('assets',):
        raise ValueError('只接入项目 assets 中的正式文件')
    with safe(project/path).open('rb') as f:
        data=f.read(limit+1)
    if len(data)>limit:
        raise ValueError('预览文件大小超过当前限制')
    return data


def safe_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise ValueError('无效的版本标识')
    return value


def release(project, category, artifact, publication, pins):
    artifact,publication=map(safe_id,(artifact,publication))
    path=f'assets/{category}/{artifact}/release.json'
    data=read_limited(project,path,128*1024)
    if not isinstance(pins,dict) or pins.get(publication)!=hashlib.sha256(data).hexdigest():
        raise ValueError('发布清单与本机固定校验值不一致')
    row=json.loads(data.decode('utf-8-sig'))
    if not isinstance(row,dict) or any(row.get(k)!=v for k,v in
             dict(schema=1,kind='artifact',category=category,id=artifact,status='published',
                  publication_id=publication).items()):
        raise ValueError('原项目发布记录未匹配')
    return row


def media_bytes(project, path, kind):
    data=read_limited(project,path,{'text':MAX_TEXT,'image':PHOTO_LIMIT,'video':VIDEO_LIMIT}[kind])
    if kind=='image' and not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('发布预览不是 PNG')
    if kind=='video' and data[4:8]!=b'ftyp':
        raise ValueError('发布预览不是 MP4')
    if kind=='text':
        data.decode('utf-8-sig')
    return data


def asset(project,row,slot,filename,kind,title,scope):
    path=f"assets/{row['category']}/{row['id']}/{filename}"
    files=row.get('files',[])
    if not isinstance(files,list):
        raise ValueError('发布记录缺少文件')
    items=[f for f in files if isinstance(f,dict) and f.get('slot')==slot]
    if len(items)!=1 or items[0].get('path')!=path:
        raise ValueError('发布记录中的正式路径不匹配')
    digest=hashlib.sha256(media_bytes(project,path,kind)).hexdigest()
    if items[0].get('sha256')!=digest:
        raise ValueError('原项目正式文件已变化')
    return dict(id='adopted-'+row['publication_id'],publication_id=row['publication_id'],
                title=title,version=row['publication_id'],path=path,kind=kind,sha256=digest,scope=scope)


def chapter_pair(project, entry, shot, table, board):
    chapter,scope,board_rel,batch=(entry[k] for k in ('chapter_id','scope','board_release','batch'))
    base=f'{chapter}-{safe_id(shot)}'
    pre_id,key_id=base+'-PREVIS',base+'-KEY'
    a=release(project,'previs',pre_id,pre_id+'-R01',entry['pins'])
    b=release(project,'key',key_id,key_id+'-R01',entry['pins'])
    receipt=a.get('approved_shot_receipt_sha256')
    if (not isinstance(receipt,str) or not re.fullmatch('[0-9a-f]{64}',receipt)
            or base not in board.get('shot_ids',[])):
        raise ValueError('镜号不属于本视觉分镜或缺少审核收据')
    for row,pair in [(a,key_id),(b,pre_id)]:
        if any(row.get(k)!=v for k,v in dict(
                chapter_id=chapter,shot_id=base,source_task_id=row['id'],batch_id=batch,
                upstream_text_release_id=scope['shot_table_version'], upstream_board_release_ids=[board_rel],
                approved_shot_receipt_sha256=receipt, paired_artifact_id=pair).items()):
            raise ValueError('白模与首帧版本未按同一完整镜号互相发布')
    scope=dict(table,shot=base)
    return [
        dict(asset(project,a,'movie','white-model.mp4','video',base+' · 已发布白模',scope),
             paired_id='adopted-'+b['publication_id'],chapter_id=chapter,
             upstream_text_release_id=table['shot_table_version']),
        dict(asset(project,b,'photo','first-frame.png','image',base+' · 已发布首帧',scope),
             paired_id='adopted-'+a['publication_id'],chapter_id=chapter,
             upstream_text_release_id=table['shot_table_version'])
    ]


def marker_source(project,entry):
    path,mark=entry['path'],entry['marker']
    if not path.endswith('.md') or not isinstance(mark,str) or not mark.strip():
        raise ValueError('预接入文本需要明确的正式采用标记')
    data=media_bytes(project,path,'text')
    if mark not in data.decode('utf-8-sig'):
        raise ValueError('未找到明确的正式采用标记')
    sha=hashlib.sha256(data).hexdigest()
    if sha!=entry['sha256']:
        raise ValueError('预接入文本版本已变化，请由操作员更新绑定')
    return dict(id='adopted-'+safe_id(entry['id']), title=entry['title'],version=entry['version'],
                path=path,kind='text',sha256=sha,scope=entry['scope'])


def adopted(project,manifest):
    """Only operator-mapped published resources. Never manufacture new task state."""
    if manifest['pipeline']['pipelineId']!='video':
        return []
    cfg=mounts(manifest)
    results=[]
    markers=cfg.get('marker_sources',[])
    for entry in (markers[:20] if isinstance(markers,list) else []):
        try:
            results.append(marker_source(project,entry))
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            continue
    chapters=cfg.get('paired_chapters',[])
    for entry in (chapters[:10] if isinstance(chapters,list) else []):
        try:
            table=entry['scope']
            text_rel=table['shot_table_version']
            text_id=entry['text_artifact']
            text=release(project,'text_board',text_id,text_rel,entry['pins'])
            native=text.get('imported_native_release') or {}
            if not isinstance(native,dict) or native.get('artifact_id')!=text_id or native.get('release_id')!=text_rel:
                continue
            results.append(asset(project,text,'text','published.md','text',entry['chapter_id']+' · 已发布文字分镜',table))
            board=release(project,'board',entry['board_artifact'],entry['board_release'],entry['pins'])
            if board.get('chapter_id')!=entry['chapter_id'] or board.get('upstream_release_id')!=text_rel:
                continue
            results.append(asset(project,board,'board','contact-sheet.png','image',
                                 entry['board_artifact']+' · 已发布分镜图',table))
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            continue
        shots=entry.get('shots',[])
        for shot in (shots[:30] if isinstance(shots,list) else []):
            try:
                results.extend(chapter_pair(project,entry,shot,table,board))
            except (OSError,ValueError,KeyError,TypeError,AttributeError):
                # A mismatched half cannot silently fall back to another shot.
                continue
    # A chapter text can legitimately be shared by four groups; present it once.
    return list({a['id']:a for a in reversed(results)}.values())[::-1]


def adopted_bytes(project,entry):
    data=media_bytes(project,entry['path'],entry['kind'])
    if hashlib.sha256(data).hexdigest()!=entry['sha256']:
        raise ValueError('原项目定稿已变更，请刷新')
    return data


def preview_adopted(project,manifest,task_id,path):
    match=next((a for a in adopted(project,manifest)
                if a['id']==task_id and a['path']==path),None)
    if match is None:
        raise ValueError('原项目定稿未登记或已变更，请刷新')
    key=match["sha256"]
    data=adopted_bytes(project,match)
    if match['kind']=='text':
        return {'text':data.decode('utf-8-sig'),'sha256':key}
    mime='image/png' if match['kind']=='image' else 'video/mp4'
    return {match['kind']:'data:'+mime+';base64,'+base64.b64encode(data).decode('ascii'),
            'sha256':key}
