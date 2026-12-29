"""Determinism engine and RunHash (TH-FEAT-1.2).

The same inputs must always produce the same fingerprint, so this module:

* serialises data to canonical JSON (sorted keys, fixed separators);
* computes ``RunHash = SHA256(code + variables + lockfile + seed + rules)``;
* turns the ``determinism`` section of a contract into the environment that a
  run must use (``TZ=UTC``, ``HARNESS_SEED``, and an optional frozen clock).

Only the standard library is used.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SEED = 0
UTC_TIMEZONE = "UTC"


class DeterminismError(ValueError):
    """Raised when a determinism setting cannot be applied safely."""


def canonical_json(value: Any) -> str:
    """Serialise ``value`` deterministically: sorted keys, no extra whitespace, ASCII output."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_hex(data: bytes) -> str:
    """Return the hexadecimal SHA-256 digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def digest_file(path: str | Path) -> str:
    """Return the SHA-256 of a file's bytes."""
    return sha256_hex(Path(path).read_bytes())


DEFAULT_EXCLUDED_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", ".venv", ".tonal"})


def digest_tree(root: str | Path, exclude_dirs: Iterable[str] = DEFAULT_EXCLUDED_DIRS) -> str:
    """Return a SHA-256 over every file under ``root``, in sorted relative-path order.

    Each file contributes its POSIX relative path and its content digest, so
    renaming or moving a file changes the result. Directories contribute nothing.
    Any path with a component named in ``exclude_dirs`` is skipped.
    """
    base = Path(root)
    if not base.is_dir():
        raise DeterminismError(f"not a directory: {base}")
    excluded = frozenset(exclude_dirs)
    entries = []
    for path in base.rglob("*"):
        relative = path.relative_to(base)
        if not path.is_file() or excluded.intersection(relative.parts):
            continue
        entries.append((relative.as_posix(), digest_file(path)))
    entries.sort()
    return sha256_hex(canonical_json(entries).encode("utf-8"))


def parse_as_of(value: Any) -> _dt.datetime:
    """Parse a frozen clock value into an aware UTC datetime.

    Accepts ISO-8601 strings (``Z`` or an explicit offset) and YAML-native
    datetimes. Naive datetimes are rejected because their meaning depends on
    the machine; offsets are converted to UTC.
    """
    if isinstance(value, _dt.datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise DeterminismError(f"invalid as_of timestamp: {value!r}") from exc
    else:
        raise DeterminismError(f"as_of must be an ISO-8601 timestamp, got {type(value).__name__}")
    if parsed.tzinfo is None:
        raise DeterminismError("as_of must include a timezone offset or 'Z'")
    return parsed.astimezone(_dt.timezone.utc)


@dataclass(frozen=True)
class DeterminismSettings:
    """Normalised ``determinism`` section of a contract."""

    enabled: bool = False
    seed: int = DEFAULT_SEED
    timezone: str = UTC_TIMEZONE
    as_of: _dt.datetime | None = None
    sort_json_keys: bool = True
    network: str = "isolated"

    @classmethod
    def from_contract(cls, section: Mapping[str, Any] | None) -> DeterminismSettings:
        """Build settings from a contract's ``determinism`` mapping (or ``None``)."""
        if not section:
            return cls()
        as_of = section.get("as_of")
        return cls(
            enabled=bool(section.get("enabled", False)),
            seed=int(section.get("seed", DEFAULT_SEED)),
            timezone=str(section.get("timezone", UTC_TIMEZONE)),
            as_of=parse_as_of(as_of) if as_of is not None else None,
            sort_json_keys=bool(section.get("sort_json_keys", True)),
            network=str(section.get("network", "isolated")),
        )

    def environment(self) -> dict[str, str]:
        """Return the environment variables a deterministic run must use."""
        if self.timezone != UTC_TIMEZONE:
            raise DeterminismError(f"timezone must be {UTC_TIMEZONE!r}, got {self.timezone!r}")
        env = {"TZ": UTC_TIMEZONE, "HARNESS_SEED": str(self.seed)}
        if self.as_of is not None:
            env["HARNESS_AS_OF"] = self.as_of.strftime("%Y-%m-%dT%H:%M:%SZ")
        return env


def run_hash(
    *,
    code_digest: str,
    variables: Mapping[str, Any],
    lockfile_digest: str,
    seed: int,
    rules: Iterable[str],
) -> str:
    """Return ``SHA256(code + variables + lockfile + seed + rules)`` as hex.

    Two runs with the same RunHash must produce the same artifacts and verdicts.
    The inputs are serialised with :func:`canonical_json`, so dictionary order
    and whitespace never change the result.
    """
    payload = {
        "code": code_digest,
        "variables": dict(variables),
        "lockfile": lockfile_digest,
        "seed": int(seed),
        "rules": list(rules),
    }
    return sha256_hex(canonical_json(payload).encode("utf-8"))
