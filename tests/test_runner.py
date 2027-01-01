"""Tests for the local stage runner and `tonal run` (TH-FEAT-1.3)."""

from __future__ import annotations

import json
import sys

import pytest

from tonal_harness.cli import main
from tonal_harness.runner import RunError, format_report, run_stages

PY = f'"{sys.executable.replace(chr(92), "/")}"'


def _contract(stages: list[dict], **extra) -> dict:
    data = {"version": "1.0", "project": "p", "stages": stages}
    data.update(extra)
    return data


def _cmd(code: str) -> str:
    return f'{PY} -c "{code}"'


PASS = _cmd("import sys; sys.exit(0)")
FAIL = _cmd("import sys; sys.exit(3)")


def test_runs_all_stages_and_reports_passed(tmp_path) -> None:
    contract = _contract([{"name": "a", "commands": [PASS]}, {"name": "b", "commands": [PASS]}])
    report = run_stages(contract, tmp_path, base_env={})
    assert report.exit_code == 0
    assert [stage.status for stage in report.stages] == ["passed", "passed"]
    assert len(report.run_hash) == 64
    assert report.deterministic is False
    assert report.environment == {}


def test_failed_command_stops_the_run(tmp_path) -> None:
    contract = _contract(
        [{"name": "bad", "commands": [FAIL, PASS]}, {"name": "later", "commands": [PASS]}]
    )
    report = run_stages(contract, tmp_path, base_env={})
    assert report.exit_code == 1
    assert [stage.name for stage in report.stages] == ["bad"]
    assert report.stages[0].commands[0].returncode == 3
    assert len(report.stages[0].commands) == 1


def test_plugin_only_stage_runs_the_plugin(tmp_path) -> None:
    contract = _contract([{"name": "plug", "plugin": "envcheck", "config": {"required": []}}])
    report = run_stages(contract, tmp_path, base_env={})
    assert report.exit_code == 0
    assert report.stages[0].status == "passed"
    assert report.stages[0].detail.startswith("envcheck:")


def test_failing_plugin_fails_the_run(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TH_TEST_MISSING_VAR", raising=False)
    contract = _contract(
        [
            {"name": "plug", "plugin": "envcheck", "config": {"required": ["TH_TEST_MISSING_VAR"]}},
            {"name": "after", "commands": [PASS]},
        ]
    )
    report = run_stages(contract, tmp_path, base_env={})
    assert report.exit_code == 1
    assert [stage.name for stage in report.stages] == ["plug"]
    assert "TH_TEST_MISSING_VAR" in report.stages[0].detail


def test_unknown_plugin_is_a_run_error(tmp_path) -> None:
    with pytest.raises(RunError, match="unknown plugin 'nope'"):
        run_stages(_contract([{"name": "x", "plugin": "nope"}]), tmp_path, base_env={})


def test_single_stage_selection_and_unknown_stage(tmp_path) -> None:
    contract = _contract([{"name": "a", "commands": [PASS]}, {"name": "b", "commands": [FAIL]}])
    report = run_stages(contract, tmp_path, stage_name="a", base_env={})
    assert [stage.name for stage in report.stages] == ["a"]
    assert report.exit_code == 0
    with pytest.raises(RunError, match="unknown stage 'zzz'"):
        run_stages(contract, tmp_path, stage_name="zzz", base_env={})


def test_deterministic_mode_injects_environment(tmp_path) -> None:
    check = _cmd(
        "import os,sys; sys.exit(0 if os.environ['TZ']=='UTC' and os.environ['HARNESS_SEED']=='42' "
        "and os.environ['HARNESS_AS_OF']=='2026-12-27T00:00:00Z' else 9)"
    )
    contract = _contract(
        [{"name": "d", "commands": [check]}],
        determinism={"enabled": True, "seed": 42, "as_of": "2026-12-27T00:00:00Z"},
    )
    report = run_stages(contract, tmp_path, base_env={})
    assert report.exit_code == 0
    assert report.deterministic is True
    assert report.environment == {
        "TZ": "UTC",
        "HARNESS_SEED": "42",
        "HARNESS_AS_OF": "2026-12-27T00:00:00Z",
    }


def test_as_of_override_wins_over_contract(tmp_path) -> None:
    contract = _contract([{"name": "a", "commands": [PASS]}], determinism={"as_of": "2026-01-01T00:00:00Z"})
    report = run_stages(contract, tmp_path, deterministic=True, as_of="2026-06-01T12:00:00+02:00", base_env={})
    assert report.environment["HARNESS_AS_OF"] == "2026-06-01T10:00:00Z"


def test_invalid_determinism_settings_are_run_errors(tmp_path) -> None:
    contract = _contract([{"name": "a", "commands": [PASS]}], determinism={"timezone": "Europe/Madrid"})
    with pytest.raises(RunError, match="timezone must be 'UTC'"):
        run_stages(contract, tmp_path, deterministic=True, base_env={})
    with pytest.raises(RunError, match="invalid as_of"):
        run_stages(_contract([{"name": "a", "commands": [PASS]}]), tmp_path, as_of="not-a-date")


def test_run_hash_is_stable_and_tracks_code_changes(tmp_path) -> None:
    contract = _contract([{"name": "a", "commands": [PASS]}])
    (tmp_path / "module.py").write_text("x = 1\n", encoding="utf-8")
    first = run_stages(contract, tmp_path, base_env={}).run_hash
    assert run_stages(contract, tmp_path, base_env={}).run_hash == first
    (tmp_path / "module.py").write_text("x = 2\n", encoding="utf-8")
    assert run_stages(contract, tmp_path, base_env={}).run_hash != first


def test_run_hash_includes_lockfile(tmp_path) -> None:
    contract = _contract([{"name": "a", "commands": [PASS]}])
    without_lock = run_stages(contract, tmp_path, base_env={}).run_hash
    (tmp_path / "uv.lock").write_text("locked", encoding="utf-8")
    assert run_stages(contract, tmp_path, base_env={}).run_hash != without_lock


def test_format_report_lists_stages(tmp_path) -> None:
    report = run_stages(_contract([{"name": "a", "commands": [FAIL]}]), tmp_path, base_env={})
    text = format_report(report)
    assert "RunHash:" in text
    assert "[failed] a" in text
    assert text.endswith("Result: failed")


# --- CLI --------------------------------------------------------------------

CLI_CONTRACT = """\
version: "1.0"
project: "demo"
stages:
  - name: ok
    commands:
      - '{py} -c "import sys; sys.exit(0)"'
  - name: broken
    commands:
      - '{py} -c "import sys; sys.exit(5)"'
"""


def _write_cli_contract(tmp_path) -> str:
    path = tmp_path / "harness.yaml"
    path.write_text(CLI_CONTRACT.format(py=PY), encoding="utf-8")
    return str(path)


def test_cli_run_defaults_to_container_and_needs_digest(tmp_path, capsys) -> None:
    # Without --local the contract's environment.runner (default: container) applies,
    # and the stages here name no digest-pinned image.
    assert main(["run", "--file", _write_cli_contract(tmp_path)]) == 2
    assert "pinned by digest" in capsys.readouterr().err


def test_cli_run_local_flag_overrides_container_default(tmp_path, capsys) -> None:
    assert main(["run", "--local", "--stage", "ok", "--file", _write_cli_contract(tmp_path)]) == 0
    assert "Runner: local" in capsys.readouterr().out


def test_cli_run_stage_passes(tmp_path, capsys) -> None:
    exit_code = main(["run", "--local", "--file", _write_cli_contract(tmp_path), "--stage", "ok"])
    assert exit_code == 0
    assert "[passed] ok" in capsys.readouterr().out


def test_cli_run_failure_exit_code_and_json(tmp_path, capsys) -> None:
    exit_code = main(["run", "--local", "--deterministic", "--json", "--file", _write_cli_contract(tmp_path)])
    assert exit_code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["deterministic"] is True
    assert [stage["status"] for stage in report["stages"]] == ["passed", "failed"]


def test_cli_run_invalid_contract_and_unknown_stage(tmp_path, capsys) -> None:
    assert main(["run", "--local", "--file", str(tmp_path / "missing.yaml")]) == 2
    assert "file not found" in capsys.readouterr().err
    assert main(["run", "--local", "--file", _write_cli_contract(tmp_path), "--stage", "nope"]) == 2
    assert "unknown stage" in capsys.readouterr().err


def test_hermetic_contract_rejects_local_runner(tmp_path) -> None:
    contract = _contract([{"name": "ok", "commands": [PASS]}], environment={"hermetic": True})
    with pytest.raises(RunError, match="container runner"):
        run_stages(contract, tmp_path, runner="local")


def test_cli_run_local_is_refused_for_hermetic_contract(tmp_path, capsys) -> None:
    path = _write_cli_contract(tmp_path)
    text = (tmp_path / "harness.yaml").read_text(encoding="utf-8")
    (tmp_path / "harness.yaml").write_text(text + "\nenvironment:\n  hermetic: true\n", encoding="utf-8")
    assert main(["run", "--local", "--file", path]) == 2
    assert "container runner" in capsys.readouterr().err
