"""Match declared checkpoint views without project I/O."""

from Schema.views import ViewSnapshot


def checkpoint_views(checkpoint, guidance=None, field=None):
    if "views" in checkpoint:
        return checkpoint["views"]  # Frozen V7 and V8 ViewSnapshot transport.
    guide = (guidance or {}).get(checkpoint["checkpointId"], {})
    if field == "editablePreview":
        return guide.get("workViews", [])
    if field == "artifactPreview":
        return guide.get("evidenceViews", [])
    # The evidence list has one entry per declared view, in checkpoint position
    # order (including views without an artifact binding). Join the separate
    # work bindings only for the live, combined projection.
    work = {v["viewId"]: v["editablePreview"] for v in guide.get("workViews", [])}
    return [
        {**view, "editablePreview": work[view["viewId"]]} if view["viewId"] in work else view
        for view in guide.get("evidenceViews", [])
    ]


def freeze(checkpoints, guidance=None):
    return ViewSnapshot(
        version=1,
        checkpoints=[dict(checkpointId=cp["checkpointId"], views=[
            {k:v for k,v in view.items() if k != "editablePreview"}
            for view in checkpoint_views(cp, guidance, "artifactPreview")
        ]) for cp in checkpoints],
    ).model_dump(exclude_none=True)


def frozen(validation):
    if "viewSnapshot" not in validation:
        raise ValueError("旧验收没有冻结 View，请使用 validation_id 与 path 读取已验收文件")
    return ViewSnapshot.model_validate(validation["viewSnapshot"]).model_dump(exclude_none=True)


def projected(node, validation):
    """Keep current check rules separate from the evidence bindings for this validation."""
    if not validation:
        return node["checkpoints"]
    checkpoints = frozen(validation)["checkpoints"] if "viewSnapshot" in validation else []
    by_id = {cp["checkpointId"]: checkpoint_views(cp) for cp in checkpoints}
    return [
        dict(checkpointId=cid, views=[
            {k: value for k, value in view.items() if k != "editablePreview"}
            for view in views if view.get("artifactPreview")
        ])
        for cid, views in by_id.items()
    ]


def select_angle(binding, options):
    angles = binding["angles"]
    angle = options.pop("angle", 0 if 0 in angles else angles[0])
    if type(angle) is not int or angle not in angles:
        raise ValueError(f"请使用 View 声明的机位 {angles}")
    return angle


def apply_options(binding, params, options):
    for key, value in options.items():
        choices = (binding.get("options") or {}).get(key, [])
        if not any(type(v) is type(value) and v == value for v in choices):
            raise ValueError(f"预览能力未提供 · 此 View 不允许 {key}={value!r}")
        params[key] = value


def select_view(node, checkpoint_id, view_id, field):
    choices = [
        (cp["checkpointId"], view)
        for cp in node.get("checkpoints", [])
        if checkpoint_id is None or checkpoint_id == cp["checkpointId"]
        for view in checkpoint_views(cp, node.get("checkpointGuidance"), field)
        if view.get(field) and (view_id is None or view["viewId"] == view_id)
    ]
    if not choices:
        for cp in node.get("checkpoints", []):
            if checkpoint_id in (None, cp["checkpointId"]):
                for v in checkpoint_views(cp, node.get("checkpointGuidance"), field):
                    if view_id in (None, v["viewId"]) and not v.get(field):
                        raise ValueError(
                            f"{v['viewId']} 预览能力未提供 · 工程 View 缺少 {field} 执行配置"
                        )
        raise ValueError("当前任务的检查点没有匹配的可执行 View，请检查 checkpoint_id 和 view_id")
    if len({cid for cid, _ in choices}) > 1:
        raise ValueError("当前任务有多个可预览检查点，请指定 checkpoint_id")
    if len(choices) > 1:
        raise ValueError("当前检查点有多个可预览 View，请指定 view_id")
    return choices[0]
