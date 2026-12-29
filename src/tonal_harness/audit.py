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


def write_audit_record(
    contract_dir: str | Path,
    record: Mapping[str, Any],
    *,
    deterministic: bool,
    now: _dt.datetime | None = None,
) -> Path:
    """Append ``record`` as one JSON line and return the audit file path."""
    entry = dict(record)
    if not deterministic:
        moment = now or _dt.datetime.now(_dt.timezone.utc)
        entry["timestamp"] = moment.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    target = Path(contract_dir) / AUDIT_DIR / AUDIT_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
    return target
