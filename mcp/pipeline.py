import re
import threading
import uuid
import shutil
import hashlib
from pathlib import Path
from project import BASE, ROOTS, create_folder, jread, jwrite, projects, root, safe
from resources import freeze, verify, image

LOCK = threading.RLock()
DEFINITIONS = BASE / 'pipelines'


def options(spec):
    return {n['optional']: n.get('optionLabel', n['title'])
            for n in spec['checkpoints'] if 'optional' in n}


def specification(name):
    if not re.fullmatch('[a-z][a-z0-9_-]*', name):
        raise ValueError('未知流程')
    spec = jread(DEFINITIONS / (name+'.json'))
    if spec['id'] != name or spec['version'] != 1:
        raise ValueError('流程版本或标识不匹配')
    index = {}
    for n in spec['checkpoints']:
        if (not isinstance(n['requires'],list) or not set(n['requires']) <= index.keys()
                or n['id'] in index or not all(isinstance(n[k],str) and n[k].strip()
                for k in ('id','title','goal','inputs','editable'))):
            raise ValueError('节点重复、为空或依赖未在上游定义')
        for k in ('tools','checks','exports'):
            if not isinstance(n[k],list) or not n[k] or not all(isinstance(x,str) and x for x in n[k]):
                raise ValueError('工具、验收与交付须为非空文本列表')
        index[n['id']] = n
    return spec


def graph(spec, enabled):
    if not set(enabled) <= options(spec).keys():
        raise ValueError('未知可选节点')
    nodes = [n for n in spec['checkpoints'] if 'optional' not in n or n['optional'] in enabled]
    index = {n['id']: i for i,n in enumerate(nodes,1)}
    if not nodes or any(not set(n['requires']) <= index.keys() for n in nodes):
        raise ValueError('节点为空或缺少依赖')
    return nodes, [[index[k] for k in n['requires']] for n in nodes]


def manifest(p):
    data = jread(p/'project.json')
    if not isinstance(data,dict) or not all(isinstance(data.get(k),str) and data[k].strip()
                                            for k in ('name','pipeline')):
        raise ValueError('project.json 需要 name 和 pipeline')
    if not isinstance(data.get('description',''),str) or not isinstance(data.get('enabled',[]),list):
        raise ValueError('项目简介应为文本，可选节点应为数组')
    return data


def definition(p):
    data = manifest(p)
    spec = specification(data['pipeline'])
    nodes, deps = graph(spec, data.get('enabled',[]))
    return spec, nodes, deps


def catalog(project=''):
    if project:
        return view(project)
    templates, errors, entries = {}, {}, {}
    for f in sorted(DEFINITIONS.glob('*.json')):
        try:
            templates[f.stem] = options(specification(f.stem))
        except (ValueError,KeyError,TypeError,OSError):
            errors[f.name] = '流程定义无效'
    for key, p, _ in projects():
        try:
            data = manifest(p)
            definition(p)
            entries[key] = {k:data.get(k,'') for k in ('name','description','pipeline')}
        except (ValueError,KeyError,TypeError,OSError):
            errors[key] = '请检查 project.json 和对应的流程定义'
    return dict(projects=entries, errors=errors, pipelines=list(templates), options=templates,
                roots={prefix:dict(path=path.as_posix(),default=d) for prefix,(path,d) in ROOTS.items()})


def create(name, template, prefix='', enabled=(), description=''):
    with LOCK:
        graph(specification(template),enabled)
        return create_folder(name,prefix,dict(name=name,description=description,pipeline=template,enabled=list(enabled)))


def tasks(p, spec, nodes):
    rows = []
    for f in sorted(safe(p/'Pipeline').glob('T-*/task.json'),key=lambda f:f.stat().st_ctime_ns,reverse=True):
        t = jread(f)
        i = t['step'] - 1
        if (not re.fullmatch(r'T-[a-f0-9]{16}', t['id']) or t['id'] != f.parent.name
                or not 0 <= i < len(nodes) or t['pipeline'] != spec['id']
                or t['checkpoint'] != nodes[i]['id']):
            raise ValueError('流程与历史任务不匹配，请检查目录和节点')
        rows.append(t)
    return rows


def inputs(rows, step, deps):
    return {str(n): max((t for t in rows if t['step'] == n and t['state'] == '已发布'), key=lambda t: t['version'], default={'id': None})['id']
            for n in deps[step-1]}


def view(project):
    p = root(project)
    with LOCK:
        spec, nodes, deps = definition(p)
        name = spec['id']
        rows = tasks(p,spec,nodes)
        info = manifest(p)
        result = {'project': project, 'name': info['name'], 'description': info.get('description',''),
                  'pipeline': name, 'checkpoints': nodes,
                  'directory': p.as_posix(), 'tasks': rows,
                  'inputs': [inputs(rows, i+1, deps) for i in range(len(nodes))]}
        for t in rows:
            d = p / 'Pipeline' / t['id']
            t['source'] = [str(safe(f).relative_to(d)) for f in safe(d/'Source').rglob('*') if f.is_file()]
        if 'sources' in info:
            result['sources'] = {
                n: [f for f in files if (p/f).resolve().is_relative_to(p/'Source')
                    and safe(p/f).is_file()]
                for n, files in info['sources'].items() if n in {str(i+1) for i in range(len(nodes))}
            }
        if spec.get('library') or any(n.get('assets') for n in nodes):
            result['library'] = {}
            for directory in sorted({n['assets'] for n in nodes if n.get('assets')} | set(spec.get('library',[]))):
                folder = safe(p / directory)
                if not folder.is_relative_to(p) or '..' in folder.parts:
                    raise ValueError('资源目录越界')
                if folder.is_dir():
                    from itertools import islice
                    result['library'][directory] = list(islice(
                        (f.relative_to(p).as_posix() for f in folder.rglob('*')
                         if f.is_file() and f.resolve() == f.absolute()), 31))
        return result


def change(project, step, action, issue='', task_id=''):
    p = root(project)
    spec, nodes, deps = definition(p)
    name = spec['id']
    if not 1 <= step <= len(nodes):
        raise ValueError('节点不可用')
    with LOCK:
        rows = tasks(p,spec,nodes)
        refs = inputs(rows, step, deps)
        if action == 'create':
            if not 1 <= len(issue.strip()) <= 2000:
                raise ValueError('请填写 1–2000 字任务说明')
            task_id = 'T-' + uuid.uuid4().hex[:16]
            t = dict(id=task_id, checkpoint=nodes[step-1]['id'], pipeline=name, step=step, issue=issue.strip(), state='制作中', inputs=refs, files=[])
            d = safe(p / 'Pipeline' / task_id)
            for folder in ('Source', 'Output', 'Evidence'):
                (d / folder).mkdir(parents=True)
        else:
            t = next((r for r in rows if r['id'] == task_id and r['step'] == step), None)
            if not t:
                raise ValueError('未找到本节点任务')
            d = safe(p / 'Pipeline' / task_id)
            state = t['state']
            if action in ('approve','publish'):
                for item in t['files']:
                    verify(p,item['key'])
            if action == 'prepare' and state in ('制作中', '已退回'):
                if not refs or not all(refs.values()):
                    raise ValueError('请先发布上游产物')
                for upstream in rows:
                    if upstream['id'] not in refs.values():
                        continue
                    for item in upstream['files']:
                        path = Path(item['path'])
                        if path.parts[0] != 'Output' or '..' in path.parts:
                            continue
                        dest = safe(d / 'Inputs' / upstream['id'] / path.relative_to('Output'))
                        src = verify(p,item['key'])
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        if dest.exists():
                            with dest.open('rb') as existing:
                                if hashlib.file_digest(existing,'sha256').hexdigest() != item['key']:
                                    raise ValueError('输入副本已修改，请先将改动移至 Source')
                        else:
                            with src.open('rb') as source, dest.open('xb') as target:
                                shutil.copyfileobj(source, target)
                t.update(inputs=refs, files=[], state='制作中')
            elif action == 'submit' and state in ('制作中', '已退回'):
                if not all(refs.values()) or refs != t['inputs']:
                    raise ValueError('上游未发布或版本已更新，请核对并提取最新输入')
                files = []
                for folder in ('Source', 'Output', 'Evidence'):
                    for f in sorted(safe(d / folder).rglob('*')):
                        if not f.is_file():
                            continue
                        rel = f.relative_to(d)
                        if folder == 'Output' and len(rel.parts) < 3:
                            raise ValueError('请按 Output/资产类型/文件 放置交付物')
                        files.append(dict(path=rel.as_posix(), kind=rel.parts[1] if folder == 'Output' else folder,
                                          key=freeze(p, f)))
                if not all(any(a['path'].startswith(k+'/') for a in files) for k in ('Output','Evidence')):
                    raise ValueError('请放入交付文件和验收证据')
                t.update(state='待验收', files=files)
            elif action == 'approve' and state == '待验收':
                t['state'] = '已通过'
            elif action == 'reject' and state in ('待验收', '已通过'):
                t['state'] = '已退回'
            elif action == 'publish' and state == '已通过':
                if refs != t['inputs']:
                    raise ValueError('上游版本已变化，请重新制作和验收')
                t['version'] = 1 + sum(r['step']==step and r['state']=='已发布' for r in rows)
                t['state'] = '已发布'
            else:
                raise ValueError('任务状态已变化，请刷新')
        jwrite(d / 'task.json', t)
        return t


def preview(project, task_id, key):
    p = root(project)
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('无效文件')
    if not any(t['id']==task_id and any(a['key']==key for a in t['files']) for t in tasks(p,*definition(p)[:2])):
        raise ValueError('文件不属于此任务')
    return image(p,key)
