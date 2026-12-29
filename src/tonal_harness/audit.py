"""Audit trail for runs (TH-TASK-2.2.3).

When a contract sets ``logging.audit: audit-log``, every run appends one JSON
line to ``.tonal/audit.jsonl`` inside the contract directory. Each record holds
the RunHash, the runner, the per-stage outcomes and the exit code, so a run can
be traced back to the exact inputs that produced it.

Deterministic runs omit the wall-clock timestamp, so two identical runs write
identical records. Other runs add a UTC ``timestamp``.

Only the standard library is used.
"""

from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

AUDIT_SINK = "audit-log"
AUDIT_DIR = ".tonal"
AUDIT_FILE = "audit.jsonl"
AUDIT_DB = "audit.db"
BACKEND_JSONL = "jsonl"
BACKEND_TEZCA = "tezca"
AUDIT_BACKENDS = (BACKEND_JSONL, BACKEND_TEZCA)


class AuditError(ValueError):
    """Raised when the configured audit sink is not supported."""


def audit_sink_enabled(logging_section: Mapping[str, Any] | None) -> bool:
    """Return True when the contract asks for the audit trail; reject unknown sinks."""
    if not logging_section or "audit" not in logging_section:
        return False
    sink = logging_section["audit"]
    if sink != AUDIT_SINK:
        raise AuditError(f"unknown audit sink {sink!r} (supported: {AUDIT_SINK!r})")
    return True


def audit_backend(logging_section: Mapping[str, Any] | None) -> str:
    """Return the configured audit backend: ``jsonl`` (default) or ``tezca``."""
    backend = (logging_section or {}).get("audit_backend", BACKEND_JSONL)
    if backend not in AUDIT_BACKENDS:
        raise AuditError(f"audit_backend must be one of {list(AUDIT_BACKENDS)}, got {backend!r}")
    return backend


def _write_tezca(contract_dir: Path, record: Mapping[str, Any]) -> Path:
    """Record the run in a tezca hash-chained ledger (optional package, extra ``audit``)."""
    try:
        from tezca import Ledger
    except ImportError as exc:
        raise AuditError(
            "audit_backend 'tezca' needs the tezca package; install it with pip install \"tonal-harness[audit]\""
        ) from exc
    target = contract_dir / AUDIT_DIR / AUDIT_DB
    target.parent.mkdir(parents=True, exist_ok=True)
    with Ledger(str(target)) as ledger:
        ledger.record("tonal-harness", "run", dict(record))
    return target


def write_audit_record(
    contract_dir: str | Path,
    record: Mapping[str, Any],
    *,
    deterministic: bool,
    now: _dt.datetime | None = None,
    backend: str = BACKEND_JSONL,
) -> Path:
    """Append ``record`` to the audit trail and return its file path.

    ``jsonl`` appends one JSON line to ``.tonal/audit.jsonl``. ``tezca`` records
    a hash-chained event in ``.tonal/audit.db``. Note that the tezca receipt
    carries the ledger's own timestamp, even for deterministic runs.
    """
    if backend == BACKEND_TEZCA:
        return _write_tezca(Path(contract_dir), record)
    entry = dict(record)
    if not deterministic:
        moment = now or _dt.datetime.now(_dt.timezone.utc)
        entry["timestamp"] = moment.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    target = Path(contract_dir) / AUDIT_DIR / AUDIT_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
    return target
