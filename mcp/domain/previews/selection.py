"""Match declared checkpoint views and validate fit metadata without project I/O."""


def select_view(node, checkpoint_id, view_id, field):
    choices = [
        (cp["checkpointId"], view)
        for cp in node.get("checkpoints", [])
        if checkpoint_id is None or checkpoint_id == cp["checkpointId"]
        for view in cp["views"]
        if view.get(field) and (view_id is None or view["viewId"] == view_id)
    ]
    if not choices:
        for cp in node.get("checkpoints", []):
            if checkpoint_id in (None, cp["checkpointId"]):
                for v in cp["views"]:
                    if view_id in (None, v["viewId"]) and not v.get(field):
                        raise ValueError(
                            f"{v['viewId']} 预览能力未提供 · 工程 View 缺少 {field} 执行配置"
                        )
        raise ValueError(
            "当前任务的检查点没有匹配的可执行 View，请检查 checkpoint_id 和 view_id"
        )
    if len({cid for cid, _ in choices}) > 1:
        raise ValueError("当前任务有多个可预览检查点，请指定 checkpoint_id")
    return choices[0]


def check_fit(telemetry, params, *, historical=False):
    # Frozen initial comparisons from before poseView was added are still readable.
    pose = telemetry.get("poseView", "initial" if historical else None)
    comparison = params.get("fitStyle", "comparison") == "comparison"
    layer = params.get("fitLayer", "both") if comparison else "fitted"
    if (
        pose != params.get("poseView", "initial")
        or telemetry.get("fit", {}).get("layer") != layer
        or comparison
        and (
            telemetry.get("projection") != "orthographic"
            or telemetry.get("orthoWidthCm") != 28
        )
    ):
        raise ValueError("UE 返回的模型姿态、图层或投影不符合 View")
