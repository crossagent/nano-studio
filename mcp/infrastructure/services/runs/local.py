"""File-backed jobs. The task work directory is the exclusive claim on a request ID."""
import re

from infrastructure.storage.files import jread, jwrite, safe


def run_directory(task, rid):
    if not isinstance(rid, str) or not re.fullmatch("[a-f0-9]{32}", rid):
        raise ValueError("运行 ID 格式无效")
    return safe(task / "Work" / rid)


def claim(work, args, media):
    try:
        work.mkdir(parents=True)
    except FileExistsError:
        return False
    jwrite(work / "inputs.json", args)
    jwrite(work / "media.json", media)
    return True


def resume(work, args, collect):
    if not safe(work / "inputs.json").is_file():
        return dict(status="initializing", run_id=work.name, files=[])
    if jread(work / "inputs.json") != args:
        raise ValueError("request_id 已用于不同参数，请用原 run_id 查询")
    return collect(work)


def list_runs(task, fields, progress, candidate):
    entries = []
    for work in safe(task / "Work").glob("*"):
        if not re.fullmatch("[a-f0-9]{32}", work.name) or not safe(work / "inputs.json").is_file():
            continue
        inputs = jread(work / "inputs.json")
        if not isinstance(inputs, dict) or not fields <= inputs.keys():
            continue
        entries.append(dict(run_id=work.name, created=work.joinpath("inputs.json").stat().st_mtime,
                            candidate=safe(work / candidate).is_file(), progress=progress(work)))
    return dict(runs=sorted(entries, key=lambda r: r["created"], reverse=True))
