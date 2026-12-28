"""Smoke tests for tonal_harness CLI."""

from tonal_harness.cli import main


def test_cli_no_args_prints_help(capsys) -> None:
    exit_code = main([])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "tonal" in captured.out


def test_cli_validate_stub(capsys) -> None:
    exit_code = main(["validate"])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "not implemented yet" in captured.err
