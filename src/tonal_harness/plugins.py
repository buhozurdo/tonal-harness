"""Built-in preflight, security and contract plugins (TH-FEAT-2.2).

Each plugin takes a stage's ``config`` mapping and the contract directory, and
returns a :class:`PluginResult`. They use only the standard library, so the
Core stays dependency-free. Where the ecosystem packages named in the Local
Project Manager (``envcheck``, ``secret-scanner``, ``jsonschema-changelog``,
``jsonmask``) offer more, these are deliberately small checks that cover the
contract-level behaviour.

Plugins:

* ``envcheck``: fails when an environment variable listed in ``required`` is unset or empty.
* ``secret-scanner``: fails when a file under the project contains a likely credential.
  It reports the file and line, never the secret value.
* ``jsonmask``: fails when a JSON file listed in ``paths`` holds a value for a sensitive
  key in ``fields`` that is not already masked (``"***"``).
* ``rule-engine-mini``: evaluates the stage's ``rules`` (for example ``metrics.test_coverage >= 80``)
  against the JSON metrics file in ``metrics``. A missing metric fails the gate.
* ``rag-evaluation``: scores a golden dataset with faithfulness and relevance and fails when a
  mean is below its ``thresholds`` entry. See :mod:`tonal_harness.rag`.
* ``jsonschema-changelog``: fails when the JSON schema at ``schema_path`` breaks the
  version at ``base_ref`` (a removed property, a changed type, a new required field,
  or a removed enum value).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tonal_harness.determinism import DEFAULT_EXCLUDED_DIRS

MASK = "***"
MAX_SCAN_BYTES = 1_000_000

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bghp_[A-Za-z0-9]{36}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    (
        "hard-coded secret",
        re.compile(r"""(?i)\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*["'][^"'\s]{8,}["']"""),
    ),
)


class PluginError(ValueError):
    """Raised when a plugin is unknown or its configuration is invalid."""


@dataclass(frozen=True)
class PluginResult:
    passed: bool
    detail: str = ""


def _string_list(config: Mapping[str, Any], key: str) -> list[str]:
    value = config.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise PluginError(f"{key!r} must be a list of strings")
    return value


def envcheck(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    """Check that every variable in ``required`` is set and not empty."""
    required = _string_list(config, "required")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        return PluginResult(False, "missing environment variables: " + ", ".join(missing))
    return PluginResult(True, f"{len(required)} variable(s) set")


def _project_files(contract_dir: Path) -> list[Path]:
    files = []
    for path in sorted(contract_dir.rglob("*")):
        relative = path.relative_to(contract_dir)
        if path.is_file() and not DEFAULT_EXCLUDED_DIRS.intersection(relative.parts):
            files.append(path)
    return files


def secret_scanner(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    """Report credentials-looking text in project files without printing the secret."""
    findings: list[str] = []
    for path in _project_files(contract_dir):
        if path.stat().st_size > MAX_SCAN_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(f"{path.relative_to(contract_dir).as_posix()}:{line_number} ({label})")
    if findings:
        return PluginResult(False, f"{len(findings)} possible secret(s): " + "; ".join(findings))
    return PluginResult(True, "no secrets found")


def _find_masked_violations(node: Any, fields: set[str], path: str, out: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}" if path else str(key)
            if str(key).lower() in fields and value != MASK:
                out.append(here)
            _find_masked_violations(value, fields, here, out)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _find_masked_violations(item, fields, f"{path}[{index}]", out)


def jsonmask(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    """Fail when sensitive JSON fields are present and unmasked in the listed files."""
    patterns = _string_list(config, "paths")
    fields = {name.lower() for name in _string_list(config, "fields")}
    if not patterns or not fields:
        raise PluginError("jsonmask needs non-empty 'paths' and 'fields'")
    files = sorted({path for pattern in patterns for path in contract_dir.glob(pattern) if path.is_file()})
    if not files:
        return PluginResult(False, "no files matched jsonmask paths")
    violations: list[str] = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            return PluginResult(False, f"{path.name} is not valid JSON: {exc}")
        found: list[str] = []
        _find_masked_violations(data, fields, "", found)
        violations.extend(f"{path.name}:{item}" for item in found)
    if violations:
        return PluginResult(False, "unmasked sensitive fields: " + ", ".join(violations))
    return PluginResult(True, f"{len(files)} file(s) masked")


def _schema_facts(node: Any, path: str, out: dict[str, Any]) -> None:
    """Flatten a JSON schema into comparable facts keyed by location."""
    if not isinstance(node, dict):
        return
    if "type" in node:
        out[f"{path}#type"] = node["type"]
    if "enum" in node:
        out[f"{path}#enum"] = list(node["enum"])
    for name in node.get("required", []) or []:
        out[f"{path}#required:{name}"] = True
    for name, child in (node.get("properties") or {}).items():
        out[f"{path}/{name}"] = True
        _schema_facts(child, f"{path}/{name}", out)


def _breaking_changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    changes: list[str] = []
    for key, old_value in old.items():
        if key not in new:
            if "#" in key:
                location, _, kind = key.partition("#")
                changes.append(f"removed {kind.split(':')[0]} at {location}")
            else:
                changes.append(f"removed property {key}")
            continue
        if key.endswith("#type") and new[key] != old_value:
            changes.append(f"type changed at {key.split('#')[0]}: {old_value} -> {new[key]}")
        if key.endswith("#enum"):
            removed = [value for value in old_value if value not in new[key]]
            if removed:
                changes.append(f"enum values removed at {key.split('#')[0]}: {removed}")
    for key in new:
        if "#required:" in key and key not in old:
            changes.append(f"new required field {key.split('#required:')[1]} at {key.split('#')[0]}")
    return changes


def _git_show(contract_dir: Path, ref: str, path: str) -> str:
    completed = subprocess.run(
        ["git", "show", f"{ref}:{path}"],
        cwd=contract_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise PluginError(f"cannot read {path} at {ref}: {completed.stderr.strip()}")
    return completed.stdout


def jsonschema_changelog(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    """Fail when the schema breaks the version at ``base_ref``."""
    base_ref = config.get("base_ref")
    schema_path = config.get("schema_path")
    if not isinstance(base_ref, str) or not isinstance(schema_path, str):
        raise PluginError("jsonschema-changelog needs string 'base_ref' and 'schema_path'")
    try:
        old_text = _git_show(contract_dir, base_ref, schema_path)
        old_schema = json.loads(old_text)
        new_schema = json.loads((contract_dir / schema_path).read_text(encoding="utf-8"))
    except (PluginError, OSError, ValueError) as exc:
        return PluginResult(False, f"cannot compare schemas: {exc}")
    old_facts: dict[str, Any] = {}
    new_facts: dict[str, Any] = {}
    _schema_facts(old_schema, "", old_facts)
    _schema_facts(new_schema, "", new_facts)
    changes = _breaking_changes(old_facts, new_facts)
    if changes:
        return PluginResult(False, f"{len(changes)} breaking change(s): " + "; ".join(changes))
    return PluginResult(True, f"no breaking changes against {base_ref}")


def _rule_engine_mini(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    from tonal_harness.quality import QualityError, rule_engine_mini

    try:
        return rule_engine_mini(config, contract_dir)
    except QualityError as exc:
        raise PluginError(str(exc)) from exc


def _rag_evaluation(config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    from tonal_harness.rag import RagError, rag_evaluation

    try:
        return rag_evaluation(config, contract_dir)
    except RagError as exc:
        raise PluginError(str(exc)) from exc


PLUGINS: dict[str, Callable[[Mapping[str, Any], Path], PluginResult]] = {
    "rag-evaluation": _rag_evaluation,
    "rule-engine-mini": _rule_engine_mini,
    "envcheck": envcheck,
    "secret-scanner": secret_scanner,
    "jsonmask": jsonmask,
    "jsonschema-changelog": jsonschema_changelog,
}


def run_plugin(name: str, config: Mapping[str, Any], contract_dir: Path) -> PluginResult:
    """Run the named built-in plugin. Raises :class:`PluginError` if the name is unknown."""
    if name not in PLUGINS:
        raise PluginError(f"unknown plugin {name!r} (available: {', '.join(sorted(PLUGINS))})")
    return PLUGINS[name](config, contract_dir)
