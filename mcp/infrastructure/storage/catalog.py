"""Read domain-specific and shared type files from their declared locations."""

import logging

from Schema import preview
from Schema.asset_type import AssetType
from Schema.common import TYPE_ID_RE, TYPE_REF_RE
from Schema.file_types import validate_artifact, validate_editable
from infrastructure.storage.files import BASE, jread, safe

ROOT = BASE / "pipelines"
PREVIEW_SCHEMAS = BASE / "mcp" / "Schema" / "previews"


def preview_schemas():
    """Invalid optional capabilities must not prevent the other tools from registering."""
    for path in sorted(PREVIEW_SCHEMAS.glob("*/*.json")):
        try:
            spec = jread(path)
            preview.validate(path.stem, dict(spec, label=path.stem))
            yield spec["paramsSchema"]
        except (OSError, TypeError, ValueError) as exc:
            logging.warning("预览协议不可用 · %s · %s", path, exc)


def business(name):
    if not TYPE_ID_RE.fullmatch(name) or name == "shared":
        raise ValueError(f"未知流程 {name}")
    return ROOT / name


def config_path(name, folder, ref):
    if folder not in {"asset-types", "editable", "artifacts", "previews"}:
        raise ValueError("未知配置类别")
    if not TYPE_REF_RE.fullmatch(ref):
        raise ValueError(f"{folder} 类型引用无效 · {ref}")
    root = ROOT / "shared" if ref.startswith("shared/") else business(name)
    return root / folder / (local_id(ref) + ".json")


def local_id(ref):
    return ref.removeprefix("shared/")


def load(name, folder, ref):
    """No fallback between local, shared or sibling business definitions."""
    path = config_path(name, folder, ref)
    tid = local_id(ref)
    try:
        cfg = jread(path)
        if folder == "asset-types":
            contract = AssetType.model_validate(cfg)
            if contract.assetTypeId != tid:
                raise ValueError("assetTypeId 不匹配")
            return contract
        if folder == "editable":
            validate_editable(tid, cfg)
            if ref.startswith("shared/") and not cfg["previewSlot"][
                "previewTypeId"
            ].startswith("shared/"):
                raise ValueError("共享源只能显式引用 shared/ 下的预览")
        elif folder == "artifacts":
            validate_artifact(tid, cfg)
        elif folder == "previews":
            schema = PREVIEW_SCHEMAS / path.parent.parent.name / (tid + ".json")
            try:
                capability = jread(schema)
            except (OSError, ValueError) as exc:
                raise ValueError(
                    f"预览能力未提供或定义异常 · {schema} · {exc}"
                ) from exc
            cfg = preview.configure(tid, capability, cfg)
        return cfg
    except (ValueError, OSError) as exc:
        label = "assetTypeId" if folder == "asset-types" else folder
        raise ValueError(f"{path} · {label} · {exc}") from exc


def template_path(name):
    path = safe(business(name) / "pipeline.json")
    if not path.is_file():
        raise ValueError("未知流程")
    return path


def template_source(name):
    path = template_path(name)
    try:
        return jread(path)
    except (ValueError, OSError) as exc:
        raise ValueError(f"{path} · {exc}") from exc


def acceptance_policy(name):
    path = safe(business(name) / "acceptance.json")
    if not path.is_file():
        return {}
    data = jread(path)
    if (not isinstance(data, dict) or set(data) != {"distinctSubjectiveObservations"}
            or type(data["distinctSubjectiveObservations"]) is not bool):
        raise ValueError(f"{path}: 需要布尔值 distinctSubjectiveObservations")
    return data
