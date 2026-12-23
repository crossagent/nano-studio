"""Render declared Structurizr views and observed Mermaid graphs separately."""

from .checks import HERE, child, layer, package


def sections(rules):
    yield "layers", rules["layers"]
    yield from rules["siblings"].items()
    yield from rules["internal"].items()


def structurizr(rules):
    components, views = [], []
    for scope, table in sections(rules):
        view = scope.replace(".", "_")
        tag = f"scope_{view}"
        prefix = "" if scope == "layers" else scope + "."
        for name in sorted(table):
            components.append(f'{tag}_{name} = component "{prefix}{name}" "" "Python" "{tag}"')
        for name, targets in sorted(table.items()):
            for dep in sorted(targets):
                if dep in table:  # External libraries are not components of Studio.
                    components.append(f'{tag}_{name} -> {tag}_{dep} "允许直接导入"')
        views.extend([f'component api "{view}" {{', f'    include "element.tag=={tag}"',
                      '    autoLayout tb', '}'])
    return {"components.dsl": components, "views.dsl": views}


def mermaid(nodes, links):
    ids = {name: f"n{i}" for i, name in enumerate(sorted(nodes))}
    yield "```mermaid"
    yield "flowchart TD"
    for name, key in ids.items():
        yield f'  {key}["{name}"]'
    for source, target in sorted(links):
        yield f"  {ids[source]} --> {ids[target]}"
    yield "```"
    yield ""


def render(modules, edges, rules):
    internal = {(a, b) for a, b, _ in edges if b in modules}
    layers = {(layer(a), layer(b)) for a, b in internal if layer(a) != layer(b)}
    links = {(package(a, rules), package(b, rules)) for a, b in internal}
    outputs = structurizr(rules)
    header = ["由 `python -m architecture --write` 生成。箭头从导入方指向被导入方。"
              "仅统计仓库内显式 Python 导入，含函数内导入。", ""]
    outputs["layers.md"] = ["# 顶层包与入口的实际依赖", "", *header,
                            *mermaid({layer(m) for m in modules}, layers)]
    lines = ["# 一级模块的实际依赖", "", *header]
    for group, table in rules["internal"].items():
        filename = group.split(".")[-1] + ".md"
        lines.extend([f"[{group} 二级模块图]({filename})", ""])
        local = {(a, b) for a, b in internal if child(a, group) and child(b, group)}
        pairs = {(child(a, group), child(b, group)) for a, b in local}
        entries = "、".join(f"`{name}`" for name in rules["public"][group])
        outputs[filename] = [
            f"# {group} 二级模块的实际依赖", "", *header,
            f"公开入口为 {entries}。动态加载的适配器不产生静态导入边。", "",
            *mermaid(table, {(a, b) for a, b in pairs if a != b}),
            "## 跨二级模块的文件依赖", "", "| 导入方 | 直接依赖 |", "| --- | --- |",
            *(f"| `{a[len(group)+1:]}` | `{b[len(group)+1:]}` |"
              for a, b in sorted(local) if child(a, group) != child(b, group)),
        ]
    for scope in rules["siblings"]:
        prefix = scope + "."
        nodes = {package(m, rules) for m in modules if m.startswith(prefix)}
        local = {(a, b) for a, b in links if a in nodes and b in nodes and a != b}
        lines.extend([f"## {scope} 层内依赖", "", *mermaid(nodes, local)])
    lines.extend(["## 跨包导入明细", "", "| 导入方 | 直接依赖 |", "| --- | --- |"])
    for source in sorted({a for a, b in links if layer(a) != layer(b)}):
        deps = sorted(b for a, b in links if a == source and layer(a) != layer(b))
        lines.append(f"| `{source}` | " + "、".join(f"`{d}`" for d in deps) + " |")
    outputs["modules.md"] = lines
    return {name: "\n".join(rows).rstrip() + "\n" for name, rows in outputs.items()}


def sync(outputs, *, write=False, folder=HERE / "generated"):
    if write:
        folder.mkdir(parents=True, exist_ok=True)
    for name, text in outputs.items():
        file = folder / name
        if write:
            file.write_text(text, encoding="utf8", newline="\n")
        elif not file.is_file() or file.read_text(encoding="utf8") != text:
            yield f"{file.name} 已过时，请运行 python -m architecture --write"
