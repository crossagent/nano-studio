"""MetaHuman V7 view constraints. Only loaded for the registered UE capability."""

from typing import Literal

from pydantic import Field

from .common import Contract
from .preview import validate_params


class BodyReview(Contract):
    frames: list[Literal["body", "neck", "hands", "feet"]] = Field(min_length=1)
    skins: list[Literal["clay", "topology", "editable"]] = Field(min_length=1)


FIT_KEYS = {"fitStyle", "fitLayer", "poseView", "fitPoint"}


def validate(binding, protocol, *, layout=None):
    params = binding["params"]
    reference = binding.get("referenceFileId")
    body = binding.get("bodyReview")
    if "fitTarget" in params or "fitTarget" in (binding.get("options") or {}):
        raise ValueError("使用 referenceFileId 指定参考")
    if layout or body is not None or reference:
        if params.get("mode", "still") != "still" or binding.get("options"):
            raise ValueError("拟合和身体检查仅支持声明的静帧参数")
    if layout == "body_compare" and params.get("cameraFrame") != "body":
        raise ValueError("身体对照需要 Creator Body")
    if body is not None:
        config = BodyReview.model_validate(body)
        if (
            reference
            or params.get("cameraFrame") != "body"
            or "body" not in config.frames
            or params.get("skinMode") not in config.skins
        ):
            raise ValueError("身体检查需要 UE Creator Body 与有效的默认显示模式")
        for frame in config.frames:
            validate_params("bodyReview", protocol, dict(params, cameraFrame=frame))
        for skin in config.skins:
            validate_params("bodyReview", protocol, dict(params, skinMode=skin))
    if frames := binding.get("sessionFrames"):
        default = "body" if body else "face"
        supported = {"body", "neck"}.intersection(body["frames"]) if body else {"face"}
        if (layout or reference or binding.get("source") or binding.get("reviewFile")
                or params.get("mode") != "still" or not params.get("requireCreator")
                or params.get("cameraFrame") != default or default not in frames
                or len(set(frames)) != len(frames) or not set(frames) <= supported
                or set(binding.get("options") or {}) - {"skinMode"}):
            raise ValueError("常驻视口需要 Creator 角色工作视图，支持面部或全身与肩颈")
    if (
        not reference
        and layout != "fit_pair"
        and FIT_KEYS.intersection(params.keys() | (binding.get("options") or {}).keys())
    ):
        raise ValueError("拟合 View 缺少 referenceFileId")
    if reference and binding.get("source"):
        raise ValueError("拟合 View 需要已登记的主资产")


def check_fit(telemetry, params, *, historical=False):
    # Frozen initial comparisons from before poseView was added are still readable.
    pose = telemetry.get("poseView", "initial" if historical else None)
    comparison = params.get("fitStyle", "comparison") == "comparison"
    layer = params.get("fitLayer", "both") if comparison else "fitted"
    if (
        pose != params.get("poseView", "initial")
        or telemetry.get("fit", {}).get("layer") != layer
        or comparison
        and (telemetry.get("projection") != "orthographic" or telemetry.get("orthoWidthCm") != 28)
    ):
        raise ValueError("UE 返回的模型姿态、图层或投影不符合 View")
