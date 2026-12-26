"""Check Python imports without executing application code (Python 3.11+)."""

import ast
import tomllib
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

HERE = Path(__file__).resolve().parent
MCP = HERE.parent / "mcp"


def read_rules():
    with (HERE / "dependencies.toml").open("rb") as stream:
        return tomllib.load(stream)


def module_name(path, root):
    parts = path.relative_to(root).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports(path, name, modules):
    """Resolve aliases, function-local imports, relative imports and package children."""
    package = name if path.name == "__init__.py" else name.rpartition(".")[0]
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            source = node.module or ""
            if node.level:
                source = resolve_name("." * node.level + source, package)
            for alias in node.names:
                child = f"{source}.{alias.name}"
                yield child if child in modules else source, node.lineno


def scan(root=MCP):
    modules = {module_name(p, root): p for p in sorted(root.rglob("*.py"))}
    edges = [(name, target, line) for name, path in modules.items()
             for target, line in imports(path, name, modules)]
    return modules, edges


def layer(name):
    return name.split(".")[0]


def package(name, rules):
    if layer(name) in rules["siblings"]:
        return ".".join(name.split(".")[:2])
    return layer(name)


def within(name, prefix):
    return name == prefix or name.startswith(prefix + ".")


def child(name, parent):
    if name.startswith(parent + "."):
        return name[len(parent) + 1:].split(".", 1)[0]


def declarations(rules, modules):
    """Adding a new package must not silently opt it out of checks."""
    layers = rules["layers"]
    if set(rules) != {"layers", "siblings", "internal", "public", "only", "forbidden", "grants"}:
        yield "dependencies.toml 需要 layers、siblings、internal、public、only、forbidden 和 grants 区段"
    if rules["internal"].keys() != rules["public"].keys() or "infrastructure.services" not in rules["internal"]:
        yield "需要声明 Service 等受限包的内部依赖和公开入口"
    for group, names in rules["public"].items():
        if not names or not set(names) <= rules["internal"].get(group, {}).keys():
            yield f"无效的公开入口：{group}"
    if set(rules["siblings"]) != {"application", "domain", "infrastructure", "temporal", "spatial"}:
        yield "必须声明应用层、生产领域层和基础设施层的一级模块"
    for name in sorted({layer(m) for m in modules} ^ layers.keys()):
        yield f"顶层模块声明与源码不一致：{name}"
    for group, table in [("layers", layers), *rules["siblings"].items(), *rules["internal"].items()]:
        if group != "layers":
            actual = {part for n in modules if (part := child(n, group))}
            for name in sorted(actual ^ table.keys()):
                yield f"模块声明与源码不一致：{group}.{name}"
        for name, targets in table.items():
            if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
                yield f"{group}.{name} 的依赖必须是字符串列表"
                continue
            for dep in targets:
                if dep == name or (dep not in table and not (group == "layers" and dep == "mcp")):
                    yield f"{group}.{name} 声明了无效依赖 {dep}"
    for source, grants in rules["grants"].items():
        for target in grants:
            if target not in modules and target not in {"mcp", "mcp.client.stdio"}:
                yield f"无效的授权目标：{source} -> {target}"
    for source in rules["only"].keys() | rules["forbidden"].keys() | rules["grants"].keys():
        if source not in modules:
            yield f"约束来源不存在：{source}"
    for source, limits in rules["only"].items():
        for prefix, targets in limits.items():
            if prefix not in modules or any(not within(t, prefix) for t in targets):
                yield f"无效的接口约束：{source} -> {prefix}"


def violation(source, target, rules):
    a, b = layer(source), layer(target)
    if b in {"core", "legacy_assets"} or (
        a == "core" and source != "core.pipeline" and b in rules["layers"]
    ):
        return "旧入口只允许外部脚本使用"
    for prefix, blocked in rules["forbidden"].items():
        if within(source, prefix) and any(within(target, p) for p in blocked):
            return f"{prefix} 禁止导入该依赖"
    granted = target in rules["grants"].get(source, [])
    if b == "mcp":
        if granted and target in {"mcp", "mcp.client.stdio"}:
            return None
        if target.split(".")[1:2] not in (["server"], ["types"]):
            return "禁止通过 mcp 前缀绕过包边界"
    if a != b and (b in rules["layers"] or b == "mcp"):
        if b not in rules["layers"].get(a, []):
            return f"禁止跨层依赖 {a} -> {b}"
    if a == b and a in rules["siblings"]:
        left, right = package(source, rules), package(target, rules)
        if left != right:
            allowed = rules["siblings"][a].get(left.partition(".")[2], [])
            if right.partition(".")[2] not in allowed:
                return f"禁止同层依赖 {left} -> {right}"
    for group, table in rules["internal"].items():
        right = child(target, group)
        if not right:
            continue
        if not granted and not within(source, group) and right not in rules["public"].get(group, []):
            return f"{group}.{right} 是内部模块"
        left = child(source, group)
        if left and left != right and right not in table.get(left, []):
            return f"禁止包内依赖 {group}.{left} -> {right}"
    for prefix, limits in rules["only"].items():
        if within(source, prefix):
            for group, allowed in limits.items():
                if within(target, group) and not any(within(target, t) for t in allowed):
                    return f"{prefix} 只允许通过 {', '.join(allowed)} 访问 {group}"


def cycles(edges, rules):
    scopes = [("文件", str), ("一级模块", lambda n: package(n, rules)), ("层", layer)]
    for group in rules["internal"]:
        scopes.append((f"{group} 二级模块", lambda n, group=group: child(n, group)))
    for level, key in scopes:
        graph = TopologicalSorter()
        for source, target, _ in edges:
            left, right = key(source), key(target)
            if left and right and left != right:
                graph.add(left, right)
        try:
            graph.prepare()
        except CycleError as exc:
            yield f"{level}循环依赖：" + " -> ".join(reversed(exc.args[1]))


def check(modules, edges, rules):
    yield from declarations(rules, modules)
    for source, target, line in edges:
        error = violation(source, target, rules)
        if error:
            path = modules[source]
            if path.is_relative_to(HERE.parent):
                path = path.relative_to(HERE.parent)
            yield f"{path}:{line} {source} -> {target} · {error}"
    yield from cycles([e for e in edges if e[1] in modules], rules)
