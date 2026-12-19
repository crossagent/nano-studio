import re
import threading
import uuid
import shutil
import hashlib
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from core.project import TOOL_DIR_NAMES, BASE, ROOTS, create_folder, jread, jwrite, projects, root, safe, review_policy
from core.resources import copy_atomic, stage_file, freeze, verify, image
from legacy_assets import adopted, preview_adopted, adopted_bytes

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


SCOPE_FIELDS = ('act', 'scene', 'shot_table', 'shot_table_version', 'shot')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')


def scope_for(node, scope):
    mode = node.get('scope')
    if mode not in ('table', 'shot'):
        if scope is not None:
            raise ValueError('此节点不使用镜头范围')
        return None
    keys = SCOPE_FIELDS if mode == 'shot' else SCOPE_FIELDS[:-1]
    if (not isinstance(scope, dict) or scope.keys() != set(keys)
            or any(not isinstance(v, str) or not ID.fullmatch(v) for v in scope.values())):
        raise ValueError('请明确提供范围：' + '、'.join(keys))
    return scope


def dep_scope(node, target):
    if node.get('scope') == 'table':
        return {k: target[k] for k in SCOPE_FIELDS[:-1]}
    return target if node.get('scope') == 'shot' else None


def latest(rows, number, scope):
    return max((t for t in rows if t['step'] == number
                and t['state'] == '已发布' and t.get('scope') == scope),
               key=lambda t: t['version'], default={'id': None})['id']


def scoped_inputs(rows, step, deps, nodes, task, adopted_sources=()):
    mode = nodes[step-1].get('scope')
    target = scope_for(nodes[step-1], task.get('scope'))
    selection = task.get('shot_inputs')
    result = {}
    used_selection = False
    for n in deps[step-1]:
        node = nodes[n-1]
        if mode == 'assembly' and node.get('scope') == 'shot':
            if (not isinstance(selection, list) or not 1 <= len(selection) <= 200
                    or any(not isinstance(i, str) for i in selection)
                    or len(set(selection)) != len(selection)):
                raise ValueError('请按剪辑顺序显式选择 1–200 个不同的镜头发布任务')
            by_id={t['id']:t for t in rows if t['step']==n and t['state']=='已发布'}
            selected_scopes=set()
            for ix, tid in enumerate(selection, 1):
                row = by_id.get(tid)
                if not row or not row.get('scope'):
                    raise ValueError('剪辑输入不是本项目的已发布镜头')
                selected=scope_for(node, row['scope'])
                key=tuple(selected[k] for k in SCOPE_FIELDS)
                if key in selected_scopes or latest(rows,n,selected)!=tid:
                    raise ValueError('剪辑包含重复镜头或已过期的镜头版本；请重新选择')
                selected_scopes.add(key)
                result[f'{n}:{ix}']=tid
            used_selection = True
        elif node.get('scope') in ('table', 'shot') and target is None:
            raise ValueError('上游是带范围的产物，不能自动选取跨镜头版本')
        else:
            result[str(n)]=latest(rows,n,dep_scope(node,target))
    if selection is not None and not used_selection:
        raise ValueError('此节点不接收镜头发布任务列表')
    # The optional historical bridge is already validated as a reciprocal,
    # operator-pinned complete pair. Never merge half a pair with a new task.
    if nodes[step-1]['id']=='shot' and not any(result.values()):
        by_kind={a['kind']:a for a in adopted_sources if a.get('scope')==target and a.get('paired_id')}
        video,photo=by_kind.get('video'),by_kind.get('image')
        if video and photo and (video['paired_id'],photo['paired_id'])==(photo['id'],video['id']):
            for n in deps[step-1]:
                dep=nodes[n-1]['id']
                if dep in ('previs','key'):
                    a=video if dep=='previs' else photo
                    result[str(n)]=adopted_ref(a)
    return result

def adopted_ref(row):
    return row['id']+'@'+row['sha256']


def require_fresh_history(rows, refs, deps, nodes, adopted_sources, visited=None):
    visited=set() if visited is None else visited
    by_id={t['id']:t for t in rows if t['state']=='已发布'}
    for ref in refs.values():
        if not ref or ref in visited or ref not in by_id:
            continue
        visited.add(ref)
        task=by_id[ref]
        expected=scoped_inputs(rows,task['step'],deps,nodes,task,adopted_sources)
        if not all(expected.values()) or expected!=task['inputs']:
            raise ValueError('上游发布的输入版本已过期；请从相同镜号重新出候选')
        require_fresh_history(rows,expected,deps,nodes,adopted_sources,visited)



def input_files(p, taskdir, rows, refs, adopted_sources, *, copy=False):
    by_id = {t['id']:t for t in rows if t['state']=='已发布'}
    mounted={adopted_ref(a):a for a in adopted_sources}
    for tid in dict.fromkeys(refs.values()):
        if tid in mounted:
            asset=mounted[tid]
            dest=safe(taskdir/'Inputs'/asset['id']/Path(asset['path']).name)
            data=adopted_bytes(p,asset)
            if not dest.is_file() and copy:
                dest.parent.mkdir(parents=True,exist_ok=True)
                with dest.open('xb') as out:
                    out.write(data)
            verify_extracted(dest,asset['sha256'])
            continue
        upstream=by_id.get(tid)
        if not upstream:
            raise ValueError('请先发布对应范围的上游产物')
        included=False
        for item in upstream['files']:
            path=Path(item['path'])
            if path.parts[:1] != ('Output',):
                continue
            if path.is_absolute() or '..' in path.parts or len(path.parts)<3:
                raise ValueError('上游包含无效的产物路径')
            included=True
            dest=safe(taskdir/'Inputs'/tid/path.relative_to('Output'))
            src=verify(p,item['key'])
            if not dest.is_file() and copy:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with src.open('rb') as source, dest.open('xb') as target:
                    shutil.copyfileobj(source,target)
            verify_extracted(dest,item['key'])
        if not included:
            raise ValueError('上游没有可提取的输出文件')


def verify_extracted(dest,digest):
    if not dest.is_file():
        raise ValueError('缺少已提取的输入文件，请先提取上游')
    with dest.open('rb') as existing:
        if hashlib.file_digest(existing,'sha256').hexdigest()!=digest:
            raise ValueError('输入副本已修改，请恢复或将改动移到 Source')


def checked_inputs(p, taskdir, rows, refs, task, adopted_sources):
    if not all(refs.values()) or task['inputs'] != refs:
        raise ValueError('上游未发布或版本已更新，请核对并提取对应范围的最新输入')
    if refs:
        if refs != task.get('prepared_inputs'):
            raise ValueError('请先实际提取输入，再提交验收')
        input_files(p,taskdir,rows,refs,adopted_sources)


def view(project):
    p = root(project)
    with LOCK:
        spec, nodes, deps = definition(p)
        name = spec['id']
        rows = tasks(p,spec,nodes)
        info = manifest(p)
        sources=adopted(p,info)
        result = {'project': project, 'name': info['name'], 'description': info.get('description',''),
                  'pipeline': name, 'checkpoints': nodes,
                  'directory': p.as_posix(), 'tasks': rows,
                  'reviewPolicy': review_policy(project),
                  'inputs': [
                      inputs(rows, i+1, deps) if not node.get('scope') else
                      {str(n):None for n in deps[i]} for i,node in enumerate(nodes)
                  ],
                  'adoptedSources': sources,
                  'shotChoices': [
                      {'id':t['id'],'scope':t['scope'],'version':t['version']} for t in rows
                      if t.get('checkpoint')=='shot' and t.get('scope') and
                      t['state']=='已发布' and latest(rows,t['step'],t['scope'])==t['id']
                  ]}
        for t in rows:
            d = p / 'Pipeline' / t['id']
            t['source'] = [str(safe(f).relative_to(d)) for f in safe(d/'Source').rglob('*') if f.is_file()]
            try:
                t['current_inputs'] = scoped_inputs(rows,t['step'],deps,nodes,t,sources)
                require_fresh_history(rows,t['current_inputs'],deps,nodes,sources)
            except ValueError as e:
                t['input_blocker'] = str(e)
                t['current_inputs'] = {}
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


@contextmanager
def mutation_lock(p):
    """Exclude a second local process, e.g. operator console vs MCP."""
    path=safe(p/'.studio-task-write.lock')
    try:
        handle=path.open('x',encoding='utf-8')
    except FileExistsError as e:
        raise ValueError('该项目正在修改；稍后刷新再试。若上次进程崩溃，请联系本机维护者核实锁。') from e
    try:
        with handle:
            handle.write('Studio task mutation\n')
        yield
    finally:
        path.unlink()


REVIEW_ACTIONS = {'approve','publish','reject'}


def change(project, step, action, issue='', task_id='', scope=None, shot_inputs=None, *, note='', local_review_note=None):
    p = root(project)
    spec, nodes, deps = definition(p)
    name = spec['id']
    if not 1 <= step <= len(nodes):
        raise ValueError('节点不可用')
    is_local=local_review_note is not None
    if is_local and (action not in REVIEW_ACTIONS or not 1<=len(local_review_note.strip())<=1000):
        raise ValueError('本机审核须填写 1–1000 字说明')
    if action in REVIEW_ACTIONS and not is_local and review_policy(project)!='auto':
        raise ValueError('本项目只允许本机人工审核。请由操作员在终端确认；MCP/API 不可通过、退回或发布。')
    with LOCK, mutation_lock(p):
        rows = tasks(p,spec,nodes)
        sources=adopted(p,manifest(p)) if spec['id']=='nano' else ()
        if action == 'create':
            if not 1 <= len(issue.strip()) <= 2000:
                raise ValueError('请填写 1–2000 字任务说明')
            task_id = 'T-' + uuid.uuid4().hex[:16]
            t = dict(id=task_id, checkpoint=nodes[step-1]['id'], pipeline=name, step=step, issue=issue.strip(), state='制作中', files=[])
            if scope is not None:
                t['scope']=scope
            if shot_inputs is not None:
                t['shot_inputs']=shot_inputs
            t['inputs']=scoped_inputs(rows,step,deps,nodes,t,sources)
            d = safe(p / 'Pipeline' / task_id)
            for folder in ('Source', 'Output', 'Evidence'):
                (d / folder).mkdir(parents=True)
        else:
            t = next((r for r in rows if r['id'] == task_id and r['step'] == step), None)
            if not t:
                raise ValueError('未找到本节点任务')
            d = safe(p / 'Pipeline' / task_id)
            state = t['state']
            if scope is not None:
                raise ValueError('已有任务范围不可修改；请另建任务')
            if shot_inputs is not None:
                if action!='prepare' or nodes[step-1].get('scope')!='assembly':
                    raise ValueError('镜头输入列表只能在创建或提取剪辑输入时修改')
                t['shot_inputs']=shot_inputs
            if action in ('prepare','submit','approve','publish'):
                refs=scoped_inputs(rows,step,deps,nodes,t,sources)
                require_fresh_history(rows,refs,deps,nodes,sources)
            if action in ('approve','publish'):
                checked_inputs(p,d,rows,refs,t,sources)
                for item in t['files']:
                    verify(p,item['key'])
            if action == 'prepare' and state in ('制作中', '已退回'):
                if not refs or not all(refs.values()):
                    raise ValueError('请先发布对应范围的上游产物')
                input_files(p,d,rows,refs,sources,copy=True)
                t.update(inputs=refs,prepared_inputs=refs,files=[],state='制作中')
            elif action == 'submit' and state in ('制作中', '已退回'):
                checked_inputs(p,d,rows,refs,t,sources)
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
                t['version'] = 1 + sum(r['step']==step and r['state']=='已发布' for r in rows)
                t['state'] = '已发布'
            else:
                raise ValueError('任务状态已变化，请刷新')
        if action in REVIEW_ACTIONS:
            if action != 'publish':
                t['review_note'] = (local_review_note if is_local else note).strip()
            t.setdefault('reviews',[]).append(dict(action=action,
                mode='local_operator' if is_local else 'automation',
                note=local_review_note.strip() if is_local else note.strip(),
                utc=datetime.now(timezone.utc).isoformat(timespec='seconds')))
        jwrite(d / 'task.json', t)
        return t


def preview(project, task_id, key):
    p = root(project)
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('无效文件')
    if task_id.startswith('adopted-'):
        return preview_adopted(p,manifest(p),task_id,key)
    if not any(t['id']==task_id and any(a['key']==key for a in t['files']) for t in tasks(p,*definition(p)[:2])):
        raise ValueError('文件不属于此任务')
    return image(p,key)


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _locate_task(p, spec, nodes, task_id, step=None):
    rows = tasks(p, spec, nodes)
    t = next(
        (r for r in rows if r['id'] == task_id and (step is None or r['step'] == step)),
        None,
    )
    if not t:
        raise ValueError('未找到本节点任务')
    return rows, t, safe(p / 'Pipeline' / task_id)


def _stage_into_task(project, task_id, subdir, source_path, target_name=''):
    p = root(project)
    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        _, t, d = _locate_task(p, spec, nodes, task_id)
        if t['state'] not in ('制作中', '已退回'):
            raise ValueError('仅「制作中」或「已退回」状态的任务允许登记文件')
        dest, sha256, size = stage_file(source_path, d / subdir, target_name=target_name)
        t['updated_at'] = _utc_now()
        jwrite(d / 'task.json', t)
        return dict(
            project=project,
            task_id=task_id,
            path=dest.relative_to(d).as_posix(),
            absolute_path=dest.as_posix(),
            sha256=sha256,
            size=size,
        )


def register_source(project, task_id, source_path, target_name=''):
    return _stage_into_task(project, task_id, 'Source', source_path, target_name)


def stage_output(project, task_id, asset_kind, source_path, target_name=''):
    if not isinstance(asset_kind, str) or not re.fullmatch(r'[\w-]{1,48}', asset_kind):
        raise ValueError('asset_kind 限 1–48 个文字、数字、下划线或短横线')
    return _stage_into_task(project, task_id, Path('Output') / asset_kind, source_path, target_name)


def attach_evidence(project, task_id, source_path, target_name=''):
    return _stage_into_task(project, task_id, 'Evidence', source_path, target_name)


def export_artifact(project, target_dir, step=0, task_id='', asset_kind=''):
    p = root(project)
    target = Path(target_dir)
    if not target.is_absolute():
        raise ValueError('target_dir 必须是本机绝对路径')
    target = safe(target)
    tool_dirs = tuple(BASE / name for name in TOOL_DIR_NAMES)
    if (
        target == BASE
        or BASE.is_relative_to(target)
        or any(target.is_relative_to(d) or d.is_relative_to(target) for d in tool_dirs)
        or target.is_relative_to(p / 'Objects')
        or target.is_relative_to(p / 'Pipeline')
    ):
        raise ValueError('导出目录不得与工具目录或项目内部 Objects/Pipeline 重叠')

    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        rows = [t for t in tasks(p, spec, nodes) if t['state'] == '已发布']
        if task_id:
            selected = [t for t in rows if t['id'] == task_id]
            if not selected:
                raise ValueError('未找到该已发布任务')
        elif step > 0:
            if not 1 <= step <= len(nodes):
                raise ValueError('节点不可用')
            step_rows = [t for t in rows if t['step'] == step]
            selected = [max(step_rows, key=lambda t: t['version'])] if step_rows else []
        else:
            latest = {}
            for t in rows:
                s = t['step']
                if s not in latest or t['version'] > latest[s]['version']:
                    latest[s] = t
            selected = [latest[s] for s in sorted(latest)]

        if not selected:
            raise ValueError('当前没有可导出的已发布资产')

        exported = []
        for t in selected:
            for item in t['files']:
                rel = Path(item['path'])
                if rel.parts[0] != 'Output' or '..' in rel.parts:
                    continue
                if asset_kind and item['kind'] != asset_kind:
                    continue
                src = verify(p, item['key'])
                dest = safe(target / f"{t['checkpoint']}-v{t['version']}" / rel.relative_to('Output'))
                sha256, size = copy_atomic(src, dest)
                exported.append(
                    dict(
                        task_id=t['id'],
                        step=t['step'],
                        checkpoint=t['checkpoint'],
                        version=t['version'],
                        kind=item['kind'],
                        source_path=item['path'],
                        exported_path=dest.as_posix(),
                        sha256=sha256,
                        size=size,
                    )
                )

        if not exported:
            raise ValueError('没有匹配条件的已发布交付文件')

        manifest_out = dict(
            project=project,
            pipeline=spec['id'],
            exported_at=_utc_now(),
            target_dir=target.as_posix(),
            count=len(exported),
            files=exported,
        )
        jwrite(target / 'export-manifest.json', manifest_out)
        return manifest_out
