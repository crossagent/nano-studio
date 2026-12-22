"""Evaluate declared assertions against a complete set of measured facts."""

import math
import operator

from domain.acceptance.capabilities import METRICS

OPS = {"eq": operator.eq, "gte": operator.ge, "lte": operator.le}


def evaluate(rule, metrics):
    key = rule["validatorId"]
    if set(metrics) != METRICS[key] or not all(math.isfinite(v) for v in metrics.values()):
        raise ValueError("检查器没有返回完整有效的测量值")
    failures = []
    for assertion in rule["assertions"]:
        name, op, expected = (assertion[k] for k in ("metric", "operator", "expected"))
        if not OPS[op](metrics[name], expected):
            failures.append(f"{name} 实测 {metrics[name]}，要求 {op} {expected}")
    return failures
