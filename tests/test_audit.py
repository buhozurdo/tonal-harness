"""Tests for the audit trail (TH-TASK-2.2.3)."""

from __future__ import annotations

import datetime as dt
import json
import sys

import pytest

from tonal_harness.audit import AuditError, audit_sink_enabled, write_audit_record
from tonal_harness.runner import RunError, run_stages

PASS = f'"{sys.executable.replace(chr(92), "/")}" -c "import sys; sys.exit(0)"'


def test_sink_disabled_without_section() -> None:
    assert audit_sink_enabled(None) is False
    assert audit_sink_enabled({"sanitizer": "jsonmask"}) is False


def test_unknown_sink_is_rejected() -> None:
    with pytest.raises(AuditError, match="unknown audit sink 'splunk'"):
        audit_sink_enabled({"audit": "splunk"})


def test_write_record_timestamped_for_normal_runs(tmp_path) -> None:
    now = dt.datetime(2026, 12, 27, 10, 0, tzinfo=dt.timezone.utc)
    target = write_audit_record(tmp_path, {"run_hash": "x"}, deterministic=False, now=now)
    line = json.loads(target.read_text(encoding="utf-8").strip())
    assert line == {"run_hash": "x", "timestamp": "2026-12-27T10:00:00Z"}


def test_deterministic_records_have_no_timestamp_and_append(tmp_path) -> None:
    write_audit_record(tmp_path, {"n": 1}, deterministic=True)
    target = write_audit_record(tmp_path, {"n": 2}, deterministic=True)
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines == ['{"n":1}', '{"n":2}']


def test_run_writes_one_record_when_audit_enabled(tmp_path) -> None:
    contract = {
        "version": "1.0",
        "project": "p",
        "logging": {"audit": "audit-log"},
        "stages": [{"name": "a", "commands": [PASS]}],
    }
    report = run_stages(contract, tmp_path, deterministic=True, base_env={})
    record = json.loads((tmp_path / ".tonal" / "audit.jsonl").read_text(encoding="utf-8"))
    assert record["run_hash"] == report.run_hash
    assert record["exit_code"] == 0
    assert record["stages"] == [{"name": "a", "status": "passed"}]
    assert "timestamp" not in record


def test_run_without_audit_writes_nothing(tmp_path) -> None:
    contract = {"version": "1.0", "project": "p", "stages": [{"name": "a", "commands": [PASS]}]}
    run_stages(contract, tmp_path, base_env={})
    assert not (tmp_path / ".tonal").exists()


def test_run_rejects_unknown_sink(tmp_path) -> None:
    contract = {
        "version": "1.0",
        "project": "p",
        "logging": {"audit": "splunk"},
        "stages": [{"name": "a", "commands": [PASS]}],
    }
    with pytest.raises(RunError, match="unknown audit sink"):
        run_stages(contract, tmp_path, base_env={})


def test_audit_file_does_not_change_run_hash(tmp_path) -> None:
    contract = {
        "version": "1.0",
        "project": "p",
        "logging": {"audit": "audit-log"},
        "stages": [{"name": "a", "commands": [PASS]}],
    }
    first = run_stages(contract, tmp_path, deterministic=True, base_env={}).run_hash
    second = run_stages(contract, tmp_path, deterministic=True, base_env={}).run_hash
    assert first == second


def test_tezca_backend_records_a_verifiable_event(tmp_path) -> None:
    pytest.importorskip("tezca")
    from tezca import Ledger

    write_audit_record(tmp_path, {"run_hash": "abc", "exit_code": 0}, deterministic=True, backend="tezca")
    with Ledger(str(tmp_path / ".tonal" / "audit.db")) as ledger:
        assert len(ledger) == 1
        ok, _ = ledger.verify()
        assert ok


def test_tezca_backend_reports_missing_package(tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "tezca", None)
    with pytest.raises(AuditError, match="needs the tezca package"):
        write_audit_record(tmp_path, {"x": 1}, deterministic=True, backend="tezca")


def test_audit_backend_selection() -> None:
    from tonal_harness.audit import BACKEND_JSONL, BACKEND_TEZCA, audit_backend

    assert audit_backend(None) == BACKEND_JSONL
    assert audit_backend({"audit_backend": "tezca"}) == BACKEND_TEZCA
    with pytest.raises(AuditError, match="audit_backend must be one of"):
        audit_backend({"audit_backend": "splunk"})


def test_run_uses_tezca_when_configured(tmp_path) -> None:
    pytest.importorskip("tezca")
    contract = {
        "version": "1.0",
        "project": "p",
        "logging": {"audit": "audit-log", "audit_backend": "tezca"},
        "stages": [{"name": "a", "commands": [PASS]}],
    }
    run_stages(contract, tmp_path, deterministic=True, base_env={})
    assert (tmp_path / ".tonal" / "audit.db").is_file()
    assert not (tmp_path / ".tonal" / "audit.jsonl").exists()
