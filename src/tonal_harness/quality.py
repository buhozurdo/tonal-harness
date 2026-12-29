"""Quality gates (TH-TASK-2.3.1, rule-engine-mini).

A quality gate compares metrics from a JSON file with declarative rules such
as ``metrics.test_coverage >= 80`` or ``contracts.breaking_changes == 0``.
Rules are written as ``<dotted.path> <op> <number>`` where ``op`` is one of
``>=``, ``<=``, ``==``, ``!=``, ``>`` or ``<``. A rule whose metric is missing
fails: a gate must not pass on data it cannot see.

The ``rule-engine-mini`` plugin reads the metrics file named by its ``metrics``
config key (default ``metrics.json``, relative to the contract directory) and
evaluates the stage's ``rules``.

Engines: ``builtin`` (default, standard library) or ``package``, which evaluates
each rule with the optional ``rule-engine-mini`` package (``pip install
"tonal-harness[rules]"``). Both engines fail a rule whose metric is missing.
"""

from __future__ import annotations

import json
import operator
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tonal_harness.plugins import PluginResult

DEFAULT_METRICS_FILE = "metrics.json"

_RULE_RE = re.compile(r"^\s*([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*)\s*(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?)\s*$")
_OPS: dict[str, Callable[[float, float], bool]] = {
    ">=": operator.ge,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    "<": operator.lt,
}


class QualityError(ValueError):
    """Raised when a rule or metrics file is malformed."""


def parse_rule(text: str) -> tuple[str, str, float]:
    """Split a rule into ``(dotted_path, operator, threshold)``."""
    match = _RULE_RE.match(text)
    if match is None:
        raise QualityError(f"invalid rule {text!r}; expected '<metric.path> <op> <number>'")
    path, op, number = match.groups()
    return path, op, float(number)


def _lookup(metrics: Mapping[str, Any], path: str) -> float:
    node: Any = metrics
    for part in path.split("."):
        if not isinstance(node, Mapping) or part not in node:
            raise KeyError(path)
        node = node[part]
    if isinstance(node, bool) or not isinstance(node, (int, float)):
        raise QualityError(f"metric {path!r} is not a number")
    return float(node)


ENGINE_BUILTIN = "builtin"
ENGINE_PACKAGE = "package"
ENGINES = (ENGINE_BUILTIN, ENGINE_PACKAGE)


def _package_evaluator() -> Any:
    try:
        from rule_engine_mini import RuleEvaluator
    except ImportError as exc:
        raise QualityError(
            "engine 'package' needs rule-engine-mini; install it with pip install \"tonal-harness[rules]\""
        ) from exc
    return RuleEvaluator()


def evaluate_rules(
    rules: Sequence[str], metrics: Mapping[str, Any], engine: str = ENGINE_BUILTIN
) -> list[str]:
    """Return one failure message per rule that does not hold. Empty means the gate passes."""
    if engine not in ENGINES:
        raise QualityError(f"engine must be one of {list(ENGINES)}, got {engine!r}")
    evaluator = _package_evaluator() if engine == ENGINE_PACKAGE else None
    failures: list[str] = []
    for rule in rules:
        path, op, threshold = parse_rule(rule)
        try:
            actual = _lookup(metrics, path)
        except KeyError:
            failures.append(f"{rule}: metric {path!r} is missing")
            continue
        if evaluator is None:
            holds = _OPS[op](actual, threshold)
        else:
            # JSON-logic form understood by rule-engine-mini, e.g. {">=": [{"var": "a.b"}, 80]}.
            node = {op: [{"var": path}, threshold]}
            holds = bool(evaluator.evaluate(node, metrics))
        if not holds:
            failures.append(f"{rule}: actual {actual:g}")
    return failures


def load_metrics(path: Path) -> Mapping[str, Any]:
    """Read a metrics file, which must contain a JSON object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise QualityError(f"cannot read metrics file {path.name}: {exc.strerror}") from exc
    except ValueError as exc:
        raise QualityError(f"metrics file {path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise QualityError(f"metrics file {path.name} must contain a JSON object")
    return data


def rule_engine_mini(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    """Plugin entry point: evaluate the stage's ``rules`` against the metrics file."""
    rules = config.get("rules") or []
    if not isinstance(rules, list) or not all(isinstance(rule, str) for rule in rules):
        raise QualityError("rule-engine-mini needs 'rules' as a list of strings")
    if not rules:
        raise QualityError("rule-engine-mini needs at least one rule")
    metrics_name = config.get("metrics", DEFAULT_METRICS_FILE)
    if not isinstance(metrics_name, str):
        raise QualityError("rule-engine-mini 'metrics' must be a path string")
    metrics = load_metrics(contract_dir / metrics_name)
    engine = config.get("engine", ENGINE_BUILTIN)
    if not isinstance(engine, str):
        raise QualityError("rule-engine-mini 'engine' must be a string")
    failures = evaluate_rules(rules, metrics, engine)
    if failures:
        return PluginResult(False, f"{len(failures)} of {len(rules)} rule(s) failed: " + "; ".join(failures))
    return PluginResult(True, f"{len(rules)} rule(s) passed")
