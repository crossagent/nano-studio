"""Select enabled delivery targets from a compiled pipeline."""


def options(spec):
    return {
        n["optional"]: n.get("optionLabel", n["title"])
        for n in spec["targets"]
        if "optional" in n
    }


def graph(spec, enabled):
    if not set(enabled) <= options(spec).keys():
        raise ValueError("未知可选节点")
    nodes = [
        n for n in spec["targets"] if "optional" not in n or n["optional"] in enabled
    ]
    if not nodes:
        raise ValueError("当前配置未启用任何交付项")
    return nodes
