"""Checkpoint bindings and the trusted registry of preview capabilities."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from .common import Contract, FileId, Id, Ids, Text
from .preview import validate_params

# These keys are owned by the capability, never inferred from a short source ID.
UE = "metahuman/ue_character_preview"
EVIDENCE_PROTOCOLS = {"fit_pair": UE, "body_compare": UE}


def _ue_rules(binding, protocol, layout):
    try:
        from .ue_views import validate
    except Exception as exc:
        raise ValueError(f"UE 视图规则加载失败 · {exc}") from exc
    validate(binding, protocol, layout=layout)


PROTOCOL_RULES = {UE: _ue_rules}

Angle = Annotated[int, Field(ge=-180, le=180)]
Filename = Annotated[
    str, StringConstraints(pattern=r"^[a-zA-Z0-9_\-\p{L}][a-zA-Z0-9_.\-\p{L}]{0,120}\.[a-zA-Z0-9]+$")
]


class Binding(Contract):
    caption: Text | None = None
    params: dict = Field(default_factory=dict)
    angles: list[Angle] = Field(default_factory=lambda: [0], min_length=1, max_length=36)

    @model_validator(mode="after")
    def unique_angles(self):
        if len(self.angles) != len(set(self.angles)):
            raise ValueError("View 机位重复")
        return self


SourcePath = Annotated[str, StringConstraints(pattern=r"^Source/[\w-][\w.\-]*\.[a-zA-Z0-9]+$")]
OptionKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-zA-Z0-9_]*$")]


class ViewPreview(Binding):
    sourceType: Id
    reviewFile: Annotated[str, StringConstraints(pattern=r"^Work/Review/[\w-][\w.\-]*\.[a-zA-Z0-9]+$")] | None = None
    turnaround: Literal["sheet", "blender"] | None = None
    reviewOnlySheet: bool | None = None
    allowCandidates: bool | None = None
    source: SourcePath | None = None
    options: dict[OptionKey, list[str | int | float | bool]] | None = None
    # The selected professional capability validates these declarations.
    referenceFileId: FileId | None = None
    bodyReview: dict | None = None
    sessionFrames: list[Id] | None = Field(default=None, min_length=1)


class FileEvidence(Contract):
    filename: Filename
    compareFilename: Filename | None = None

    @model_validator(mode="after")
    def check_extensions(self):
        images = {"png", "jpg", "jpeg", "webp"}
        allowed = images if self.compareFilename else images | {"txt", "md", "wav", "mp3", "mp4"}
        for name in (self.filename, self.compareFilename):
            if name and name.rsplit(".", 1)[1].lower() not in allowed:
                raise ValueError("不支持的留证格式，双图对照须指定图像")
        return self


class ArtifactPreview(Binding):
    layout: Id
    requiredOnPass: bool | None = None
    evidenceFolder: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")] | None = None

    @model_validator(mode="after")
    def check_layout(self):
        if self.layout == "file":
            FileEvidence.model_validate(self.params)
            if self.angles != [0]:
                raise ValueError("文件留证不支持旋转机位")
        elif self.layout not in EVIDENCE_PROTOCOLS:
            raise ValueError(f"留证布局未注册 · {self.layout}")
        elif not self.evidenceFolder:
            raise ValueError("专业留证需要 evidenceFolder")
        return self


class ReviewView(Contract):
    viewId: Id
    title: Text
    instructions: Text
    rowLabels: list[Text] | None = Field(default=None, min_length=1)
    editablePreview: ViewPreview | None = None
    artifactPreview: ArtifactPreview | None = None


class FrozenView(ReviewView):
    checkIds: Ids


class FrozenCheckpoint(Contract):
    checkpointId: Id
    views: list[FrozenView]


class ViewSnapshot(Contract):
    version: Literal[1]
    checkpoints: list[FrozenCheckpoint]


def validate_binding(binding, protocol, layout=None):
    key = protocol["qualifiedId"]
    properties = protocol["paramsSchema"].get("properties", {})
    params = binding["params"]
    options = binding.get("options") or {}
    if "yaw" in params or {"yaw", "angle", "candidate"} & options.keys():
        raise ValueError("使用 angles 声明机位，候选由任务提供")
    if "yaw" not in properties and binding["angles"] != [0]:
        raise ValueError(f"{key} 不支持旋转机位")
    defaults = validate_params(key, protocol, params)
    if "yaw" in properties:
        for angle in binding["angles"]:
            validate_params(key, protocol, dict(params, yaw=angle))
    for name, values in options.items():
        if name not in properties or not values or defaults.get(name) not in values:
            raise ValueError(f"{key} 选项 {name} 必须包含协议提供的默认值")
        for value in values:
            validate_params(key, protocol, {**params, name: value})
    if key in PROTOCOL_RULES:
        PROTOCOL_RULES[key](binding, protocol, layout)
    elif binding.get("referenceFileId") or binding.get("bodyReview") is not None or binding.get("sessionFrames"):
        raise ValueError(f"{key} 未提供参考、身体检查或常驻视口能力")


def validate_view(view, node, registry):
    def protocol(source):
        slot = registry["editableTypes"][source]["previewSlot"]
        return registry["previewTypes"][slot["previewTypeId"]]

    if live := view.get("editablePreview"):
        source = live["sourceType"]
        if live.get("reviewFile"):
            if (live.get("source") or live.get("allowCandidates") or live.get("referenceFileId")
                    or live.get("bodyReview") or live.get("turnaround") == "sheet"):
                raise ValueError("任务独立视图只允许固定 Work/Review 文件")
            if source not in registry["editableTypes"]:
                raise ValueError(f"当前流程未声明源类型 {source}")
        elif source not in node["editable"]:
            raise ValueError(f"{view['viewId']} 未声明可编辑类型 {source}")
        if live.get("allowCandidates") and (
            "candidateIndex" not in registry["editableTypes"][source] or live.get("referenceFileId")
        ):
            raise ValueError(f"{source} 未提供独立候选能力")
        path = live.get("source") or live.get("reviewFile")
        if path and not path.lower().endswith(tuple(registry["editableTypes"][source]["extensions"])):
            raise ValueError(f"{source} 不支持源文件 {path}")
        if live.get("reviewOnlySheet") and live.get("turnaround") != "sheet":
            raise ValueError("审核附图必须为固定三视图")
        if mode := live.get("turnaround"):
            kind = {"sheet": "shared/image_preview", "blender": "shared/viewport_3d_preview"}[mode]
            if protocol(source)["qualifiedId"] != kind or not path or (mode == "sheet" and live.get("allowCandidates")):
                raise ValueError(f"三视图对照需要 {kind} 的固定任务源")
        validate_binding(live, protocol(source))
    saved = view.get("artifactPreview")
    if saved and saved["layout"] != "file":
        required = EVIDENCE_PROTOCOLS[saved["layout"]]
        supported = {protocol(s)["qualifiedId"]: protocol(s) for s in node["editable"]}
        if required not in supported:
            raise ValueError(f"{view['viewId']} 留证需要 {required}")
        validate_binding(saved, supported[required], saved["layout"])
