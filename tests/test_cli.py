"""Smoke tests for tonal_harness CLI."""

from tonal_harness.cli import main

VALID_CONTRACT = """\
version: "1.0"
project: "demo"
stages:
  - name: test-unit
    commands:
      - pytest tests/unit
"""


def test_cli_no_args_prints_help(capsys) -> None:
    exit_code = main([])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "tonal" in captured.out


def test_cli_validate_accepts_valid_contract(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "harness.yaml").write_text(VALID_CONTRACT, encoding="utf-8")
    exit_code = main(["validate"])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "is valid" in captured.out


def test_cli_validate_reports_errors(tmp_path, capsys) -> None:
    contract = tmp_path / "broken.yaml"
    contract.write_text('version: "1.0"\nstages: []\n', encoding="utf-8")
    exit_code = main(["validate", "--file", str(contract)])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "project: is required" in captured.err
    assert "stages: is required" in captured.err


def test_cli_validate_missing_file(tmp_path, capsys) -> None:
    exit_code = main(["validate", "--file", str(tmp_path / "missing.yaml")])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "file not found" in captured.err


def test_cli_run_missing_contract(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    exit_code = main(["run"])
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "file not found" in captured.err
