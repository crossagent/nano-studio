"""Runtime extensions. Only these trusted factories may load implementation modules."""

from Schema.views import EVIDENCE_PROTOCOLS, UE


def _ue():
    from application.previews import ue

    return ue


def _video():
    from application.previews import video

    return video


PROTOCOLS = {UE: _ue}
WORK_SOURCES = {"video/timeline_edit": _video}


def _load(registry, key):
    if key not in registry:
        return None
    try:
        return registry[key]()
    except Exception as exc:
        raise ValueError(f"预览能力 {key} 加载失败 · {exc}") from exc


def adapter(protocol):
    return _load(PROTOCOLS, protocol["qualifiedId"])


def work_source(contract, source):
    handler = _load(WORK_SOURCES, contract["qualifiedId"])
    if not handler or not handler.accepts(source):
        raise ValueError("无效的候选路径")


def evidence_reader(layout):
    handler = _load(PROTOCOLS, EVIDENCE_PROTOCOLS.get(layout))
    if not handler:
        raise ValueError(f"留证布局未注册 · {layout}")
    return handler.evidence_frame
