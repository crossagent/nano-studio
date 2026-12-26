"""Use the same project schema on reads and writes and compile only the embedded pipeline."""

import json

from Schema.project import Plan
from application.pipelines import compile_definition
from domain.pipelines.definition import graph
from domain.projects.manifest import validate_manifest
from infrastructure.storage.files import jread, jwrite
from infrastructure.storage import versions


def manifest(p):
    """Validate without serializing defaults into historical project records."""
    try:
        data = jread(p / "project.json")
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"协议不符 · {p.name}/project.json 第 {exc.lineno} 行第 {exc.colno} 列 JSON 语法错误，"
            "请由 Agent 修正后重试。"
        ) from None
    validate_manifest(p.name, data)
    return data


def save_manifest(p, data):
    """Use the same schema on writes as on reads, preserving project metadata."""
    validate_manifest(p.name, data)
    jwrite(p / "project.json", data)


def definition(p, data=None):
    data = manifest(p) if data is None else data
    instance = data["pipeline"]
    spec = compile_definition(instance["pipelineId"], instance)
    return spec, graph(spec, data.get("enabled", []))

# Plan.json exists only in the existing private Studio version ref, not as a
# duplicate mutable file in the user's checkout or index.
PLAN_PATH = "Plan.json"


def plan_payload(data):
    return Plan.model_validate(dict(revision=data.get("planRevision", 1),
                                    definition=data["pipeline"], enabled=data.get("enabled", []))
                               ).model_dump(mode="json", exclude_none=True)


def read_plan(p, commit):
    """Read exact stored Plan bytes; never compile an old plan against today's catalog."""
    if not isinstance(commit, str) or not versions.OID.fullmatch(commit):
        raise ValueError("无效的 Plan Git commit")
    try:
        versions.git(p, "merge-base", "--is-ancestor", commit, versions.REF)
        raw = json.loads(versions.git(p, "cat-file", "blob", commit + ":" + PLAN_PATH))
    except (ValueError, OSError) as exc:
        raise ValueError("历史 Plan Git 版本不可用；任务和交付记录仍可独立查询") from exc
    if (not isinstance(raw, dict) or set(raw) != {"revision", "definition", "enabled"}
            or not isinstance(raw["definition"], dict) or not isinstance(raw["enabled"], list)
            or type(raw["revision"]) is not int):
        raise ValueError("历史 Plan Git 文件格式无效")
    return raw


def matching_plan_commit(p, data):
    """Do not claim a legacy/manually changed definition matches an older ref."""
    commit = data.get("planCommit")
    if commit:
        try:
            if read_plan(p, commit) == plan_payload(data):
                return commit
        except ValueError:
            pass
    return None


def pin_plan(p, data):
    """Commit only the current Plan payload, preserving user's branch/index.
    Caller holds project mutation lock or owns the unpublished project folder.
    """
    validate_manifest(p.name, data)
    commit = matching_plan_commit(p, data)
    if not commit:
        payload = json.dumps(plan_payload(data), ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf8")
        oid = versions.git(p, "hash-object", "-w", "--no-filters", "--stdin",
                           data=payload).decode().strip()
        commit = versions.store(p, {PLAN_PATH: versions.Blob(oid)},
                                "Studio Plan revision " + str(data.get("planRevision", 1)))
    data["planCommit"] = commit
    return commit
