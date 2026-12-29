"""Tests for quality gates (TH-TASK-2.3.1, rule-engine-mini)."""

from __future__ import annotations

import json
import sys

import pytest

from tonal_harness.plugins import PluginError, run_plugin
from tonal_harness.quality import QualityError, evaluate_rules, parse_rule, rule_engine_mini
from tonal_harness.runner import run_stages

METRICS = {
    "metrics": {"test_coverage": 85, "rag": {"faithfulness": 0.9}},
    "contracts": {"breaking_changes": 0},
    "security": {"critical_vulns": 2},
}


def test_parse_rule_accepts_all_operators() -> None:
    assert parse_rule("metrics.test_coverage >= 80") == ("metrics.test_coverage", ">=", 80.0)
    assert parse_rule("a.b <= -1.5") == ("a.b", "<=", -1.5)
    assert parse_rule("x == 0")[1] == "=="
    assert parse_rule("x != 0")[1] == "!="
    assert parse_rule("x > 1")[1] == ">"
    assert parse_rule("x < 1")[1] == "<"


@pytest.mark.parametrize("text", ["metrics.x", "x ~ 1", "1x >= 2", "x >= abc", ""])
def test_parse_rule_rejects_malformed(text: str) -> None:
    with pytest.raises(QualityError, match="invalid rule"):
        parse_rule(text)


def test_evaluate_rules_reports_only_failures() -> None:
    failures = evaluate_rules(
        [
            "metrics.test_coverage >= 80",
            "metrics.rag.faithfulness >= 0.95",
            "contracts.breaking_changes == 0",
            "security.critical_vulns == 0",
        ],
        METRICS,
    )
    assert len(failures) == 2
    assert "metrics.rag.faithfulness >= 0.95: actual 0.9" in failures[0]
    assert "security.critical_vulns == 0: actual 2" in failures[1]


def test_missing_metric_fails_the_gate() -> None:
    failures = evaluate_rules(["metrics.nope >= 1"], METRICS)
    assert failures == ["metrics.nope >= 1: metric 'metrics.nope' is missing"]


def test_non_numeric_metric_is_an_error() -> None:
    with pytest.raises(QualityError, match="not a number"):
        evaluate_rules(["flag >= 1"], {"flag": True})
    with pytest.raises(QualityError, match="not a number"):
        evaluate_rules(["name >= 1"], {"name": "x"})


def _metrics_file(tmp_path, data=METRICS, name="metrics.json") -> None:
    (tmp_path / name).write_text(json.dumps(data), encoding="utf-8")


def test_plugin_passes_when_all_rules_hold(tmp_path) -> None:
    _metrics_file(tmp_path)
    result = rule_engine_mini({"rules": ["metrics.test_coverage >= 80"]}, tmp_path)
    assert result.passed and result.detail == "1 rule(s) passed"


def test_plugin_fails_and_counts_failures(tmp_path) -> None:
    _metrics_file(tmp_path)
    result = rule_engine_mini({"rules": ["metrics.test_coverage >= 90", "security.critical_vulns == 0"]}, tmp_path)
    assert not result.passed
    assert result.detail.startswith("2 of 2 rule(s) failed")


def test_plugin_uses_configured_metrics_file(tmp_path) -> None:
    (tmp_path / "reports").mkdir()
    _metrics_file(tmp_path, name="reports/out.json")
    result = rule_engine_mini({"rules": ["metrics.test_coverage >= 80"], "metrics": "reports/out.json"}, tmp_path)
    assert result.passed


def test_plugin_config_errors(tmp_path) -> None:
    _metrics_file(tmp_path)
    with pytest.raises(QualityError, match="needs 'rules'"):
        rule_engine_mini({"rules": "metrics.x >= 1"}, tmp_path)
    with pytest.raises(QualityError, match="at least one rule"):
        rule_engine_mini({"rules": []}, tmp_path)
    with pytest.raises(QualityError, match="must be a path string"):
        rule_engine_mini({"rules": ["metrics.x >= 1"], "metrics": 3}, tmp_path)


def test_plugin_metrics_file_errors(tmp_path) -> None:
    with pytest.raises(QualityError, match="cannot read metrics file"):
        rule_engine_mini({"rules": ["x >= 1"]}, tmp_path)
    (tmp_path / "metrics.json").write_text("{", encoding="utf-8")
    with pytest.raises(QualityError, match="not valid JSON"):
        rule_engine_mini({"rules": ["x >= 1"]}, tmp_path)
    (tmp_path / "metrics.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(QualityError, match="must contain a JSON object"):
        rule_engine_mini({"rules": ["x >= 1"]}, tmp_path)


def test_registry_wraps_quality_errors_as_plugin_errors(tmp_path) -> None:
    with pytest.raises(PluginError, match="cannot read metrics file"):
        run_plugin("rule-engine-mini", {"rules": ["x >= 1"]}, tmp_path)


def test_quality_gate_stops_a_pipeline(tmp_path) -> None:
    _metrics_file(tmp_path)
    contract = {
        "version": "1.0",
        "project": "p",
        "stages": [
            {
                "name": "quality-gate",
                "plugin": "rule-engine-mini",
                "rules": ["metrics.test_coverage >= 90"],
            },
        ],
    }
    report = run_stages(contract, tmp_path, base_env={})
    assert report.exit_code == 1
    assert report.stages[0].status == "failed"
    assert "metrics.test_coverage >= 90" in report.stages[0].detail


# --- optional rule-engine-mini engine ----------------------------------------


def test_package_engine_agrees_with_builtin_engine() -> None:
    pytest.importorskip("rule_engine_mini")
    rules = [
        "metrics.test_coverage >= 80",
        "metrics.test_coverage >= 90",
        "metrics.rag.faithfulness >= 0.95",
        "contracts.breaking_changes == 0",
        "security.critical_vulns == 0",
        "security.critical_vulns != 2",
        "security.critical_vulns > 1",
        "security.critical_vulns < 1",
    ]
    assert evaluate_rules(rules, METRICS, "package") == evaluate_rules(rules, METRICS, "builtin")


def test_package_engine_still_fails_missing_metrics() -> None:
    pytest.importorskip("rule_engine_mini")
    assert evaluate_rules(["metrics.nope >= 1"], METRICS, "package") == [
        "metrics.nope >= 1: metric 'metrics.nope' is missing"
    ]


def test_unknown_engine_is_rejected(tmp_path) -> None:
    with pytest.raises(QualityError, match="engine must be one of"):
        evaluate_rules(["x >= 1"], {"x": 1}, "magic")
    _metrics_file(tmp_path)
    with pytest.raises(QualityError, match="'engine' must be a string"):
        rule_engine_mini({"rules": ["metrics.test_coverage >= 1"], "engine": 1}, tmp_path)


def test_package_engine_reports_missing_package(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "rule_engine_mini", None)
    with pytest.raises(QualityError, match="needs rule-engine-mini"):
        evaluate_rules(["metrics.test_coverage >= 1"], METRICS, "package")
