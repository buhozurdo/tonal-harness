"""Parsing and validation of the ``harness.yaml`` contract (TH-FEAT-1.1).

Tonal follows a zero runtime dependency rule, so this module ships its own
parser for the YAML subset used by ``harness.yaml``:

* block mappings and block sequences, indented with spaces;
* plain, single-quoted and double-quoted scalars;
* integers, floats, booleans and null;
* flow sequences on one line, such as ``[faithfulness, relevance]``;
* ``#`` comments.

Anchors, aliases, tags, flow mappings and block scalars (``|`` and ``>``) are
rejected with a clear error instead of being guessed at.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path
from typing import Any

LOCKFILE_NAMES: tuple[str, ...] = (
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    "requirements.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.lock",
    "go.sum",
)

SUPPORTED_VERSIONS: tuple[str, ...] = ("1.0",)
TOP_LEVEL_KEYS = frozenset({"version", "project", "determinism", "environment", "stages", "logging"})
DETERMINISM_KEYS = frozenset(
    {"enabled", "seed", "timezone", "as_of", "network", "require_lockfile", "sort_json_keys"}
)
NETWORK_MODES = frozenset({"isolated", "allowed"})
ENVIRONMENT_KEYS = frozenset({"runner", "hermetic", "secrets"})
RUNNERS = frozenset({"container", "local"})
SECRET_PROVIDERS = frozenset({"env", "vault", "cloud-secrets"})
LOGGING_KEYS = frozenset({"sanitizer", "audit"})
STAGE_KEYS = frozenset({"name", "profile", "image", "plugin", "plugins", "commands", "config", "rules"})

_KEY_RE = re.compile(r'^((?:"[^"]*")|(?:\'[^\']*\')|[^\s"\'\[\]{}#][^:]*?)\s*:(?:\s+(.*))?$')
_INT_RE = re.compile(r"[-+]?\d+")
_FLOAT_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


class YamlSubsetError(ValueError):
    """Raised when the input uses YAML that this parser does not support or is malformed."""

    def __init__(self, lineno: int, message: str) -> None:
        super().__init__(f"line {lineno}: {message}")
        self.lineno = lineno


class ContractError(ValueError):
    """Raised when a ``harness.yaml`` file cannot be read, parsed or validated."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


# ---------------------------------------------------------------------------
# YAML subset parser
# ---------------------------------------------------------------------------


def _strip_comment(raw: str) -> str:
    """Remove a trailing ``#`` comment, ignoring ``#`` inside quoted strings."""
    quote: str | None = None
    escaped = False
    for index, char in enumerate(raw):
        if quote == '"':
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quote = None
        elif quote == "'":
            if char == "'":
                quote = None
        elif char in "\"'" and (index == 0 or raw[index - 1] in " \t[,"):
            quote = char
        elif char == "#" and (index == 0 or raw[index - 1] in " \t"):
            return raw[:index]
    return raw


def _split_flow_items(inner: str) -> list[str]:
    """Split the inside of a flow sequence on commas that are outside quotes."""
    items: list[str] = []
    buffer: list[str] = []
    quote: str | None = None
    for char in inner:
        if quote:
            buffer.append(char)
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
            buffer.append(char)
        elif char == ",":
            items.append("".join(buffer).strip())
            buffer = []
        else:
            buffer.append(char)
    items.append("".join(buffer).strip())
    return [item for item in items if item]


def _parse_scalar(raw: str, lineno: int) -> Any:
    """Convert one scalar (or one-line flow sequence) into a Python value."""
    text = raw.strip()
    if text.startswith('"'):
        try:
            return json.loads(text)
        except ValueError as exc:
            raise YamlSubsetError(lineno, "invalid double-quoted string") from exc
    if text.startswith("'"):
        if len(text) < 2 or not text.endswith("'"):
            raise YamlSubsetError(lineno, "unterminated single-quoted string")
        return text[1:-1].replace("''", "'")
    if text.startswith("["):
        if not text.endswith("]"):
            raise YamlSubsetError(lineno, "unterminated flow sequence")
        return [_parse_scalar(item, lineno) for item in _split_flow_items(text[1:-1])]
    if text[:1] in ("{", "|", ">", "&", "*", "!"):
        raise YamlSubsetError(lineno, f"unsupported YAML construct starting with {text[0]!r}")
    lowered = text.lower()
    if text in ("", "~") or lowered == "null":
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_RE.fullmatch(text):
        return int(text)
    if _FLOAT_RE.fullmatch(text) and ("." in text or "e" in lowered):
        return float(text)
    return text


def _parse_key(raw: str, lineno: int) -> str:
    """Return a mapping key, unquoting it when needed."""
    key = raw.strip()
    if key[:1] in ("\"", "'"):
        return str(_parse_scalar(key, lineno))
    return key


def _is_sequence_item(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _parse_block(lines: list[list[Any]], pos: int, indent: int) -> tuple[Any, int]:
    if _is_sequence_item(lines[pos][2]):
        return _parse_sequence(lines, pos, indent)
    return _parse_mapping(lines, pos, indent)


def _parse_mapping(lines: list[list[Any]], pos: int, indent: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    while pos < len(lines) and lines[pos][0] == indent:
        _, lineno, content = lines[pos]
        match = _KEY_RE.match(content)
        if match is None:
            raise YamlSubsetError(lineno, f"expected 'key: value', got {content!r}")
        key = _parse_key(match.group(1), lineno)
        if key in result:
            raise YamlSubsetError(lineno, f"duplicate key {key!r}")
        rest = match.group(2)
        pos += 1
        if rest:
            result[key] = _parse_scalar(rest, lineno)
        elif pos < len(lines) and lines[pos][0] > indent:
            result[key], pos = _parse_block(lines, pos, lines[pos][0])
        elif pos < len(lines) and lines[pos][0] == indent and _is_sequence_item(lines[pos][2]):
            # A sequence may sit at the same indentation as its parent key.
            result[key], pos = _parse_sequence(lines, pos, indent)
        else:
            result[key] = None
    if pos < len(lines) and lines[pos][0] > indent:
        raise YamlSubsetError(lines[pos][1], "unexpected indentation")
    return result, pos


def _parse_sequence(lines: list[list[Any]], pos: int, indent: int) -> tuple[list[Any], int]:
    result: list[Any] = []
    while pos < len(lines) and lines[pos][0] == indent and _is_sequence_item(lines[pos][2]):
        _, lineno, content = lines[pos]
        item = content[1:].lstrip()
        if item == "":
            pos += 1
            if pos < len(lines) and lines[pos][0] > indent:
                value, pos = _parse_block(lines, pos, lines[pos][0])
            else:
                value = None
        elif _KEY_RE.match(item) and not item.startswith("- "):
            # "- key: value" starts a mapping whose keys sit at the item's column.
            item_indent = indent + (len(content) - len(item))
            lines[pos] = [item_indent, lineno, item]
            value, pos = _parse_block(lines, pos, item_indent)
        else:
            value = _parse_scalar(item, lineno)
            pos += 1
        result.append(value)
    if pos < len(lines) and lines[pos][0] > indent:
        raise YamlSubsetError(lines[pos][1], "unexpected indentation")
    return result, pos


def parse_yaml_subset(text: str) -> Any:
    """Parse ``text`` using the supported YAML subset and return plain Python objects.

    Raises:
        YamlSubsetError: if the text is malformed or uses unsupported YAML.
    """
    lines: list[list[Any]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        content = _strip_comment(raw).rstrip()
        stripped = content.lstrip()
        if "\t" in content[: len(content) - len(stripped)]:
            raise YamlSubsetError(lineno, "tabs are not allowed for indentation")
        if not stripped or stripped in ("---", "..."):
            continue
        lines.append([len(content) - len(stripped), lineno, stripped])
    if not lines:
        return None
    value, pos = _parse_block(lines, 0, lines[0][0])
    if pos != len(lines):
        raise YamlSubsetError(lines[pos][1], "unexpected indentation")
    return value


# ---------------------------------------------------------------------------
# Contract validation
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_unknown(section: dict[str, Any], allowed: frozenset[str], path: str) -> list[str]:
    return [f"{path}: unknown key {key!r}" for key in section if key not in allowed]


def _check_iso_timestamp(value: Any, path: str) -> list[str]:
    if not isinstance(value, str):
        return [f"{path}: must be an ISO-8601 string"]
    try:
        _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return [f"{path}: {value!r} is not a valid ISO-8601 timestamp"]
    return []


def _validate_determinism(section: Any) -> list[str]:
    if not isinstance(section, dict):
        return ["determinism: must be a mapping"]
    errors = _check_unknown(section, DETERMINISM_KEYS, "determinism")
    for flag in ("enabled", "require_lockfile", "sort_json_keys"):
        if flag in section and not isinstance(section[flag], bool):
            errors.append(f"determinism.{flag}: must be true or false")
    if "seed" in section and not _is_int(section["seed"]):
        errors.append("determinism.seed: must be an integer")
    if "timezone" in section and section["timezone"] != "UTC":
        errors.append("determinism.timezone: must be \"UTC\"")
    if "network" in section and section["network"] not in NETWORK_MODES:
        errors.append(f"determinism.network: must be one of {sorted(NETWORK_MODES)}")
    if "as_of" in section:
        errors.extend(_check_iso_timestamp(section["as_of"], "determinism.as_of"))
    return errors


def _validate_environment(section: Any) -> list[str]:
    if not isinstance(section, dict):
        return ["environment: must be a mapping"]
    errors = _check_unknown(section, ENVIRONMENT_KEYS, "environment")
    if "runner" in section and section["runner"] not in RUNNERS:
        errors.append(f"environment.runner: must be one of {sorted(RUNNERS)}")
    if "hermetic" in section and not isinstance(section["hermetic"], bool):
        errors.append("environment.hermetic: must be true or false")
    if "secrets" in section:
        secrets = section["secrets"]
        if not isinstance(secrets, dict):
            errors.append("environment.secrets: must be a mapping")
        else:
            errors.extend(_check_unknown(secrets, frozenset({"provider"}), "environment.secrets"))
            if "provider" in secrets and secrets["provider"] not in SECRET_PROVIDERS:
                errors.append(
                    f"environment.secrets.provider: must be one of {sorted(SECRET_PROVIDERS)}"
                )
    return errors


def _validate_stage(stage: Any, index: int, seen_names: set[str]) -> list[str]:
    path = f"stages[{index}]"
    if not isinstance(stage, dict):
        return [f"{path}: must be a mapping"]
    errors = _check_unknown(stage, STAGE_KEYS, path)
    name = stage.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"{path}.name: is required and must be a non-empty string")
    elif name in seen_names:
        errors.append(f"{path}.name: duplicate stage name {name!r}")
    else:
        seen_names.add(name)
    if not any(key in stage for key in ("plugin", "plugins", "commands")):
        errors.append(f"{path}: needs at least one of 'plugin', 'plugins' or 'commands'")
    if "plugin" in stage and not isinstance(stage["plugin"], str):
        errors.append(f"{path}.plugin: must be a string")
    for key in ("plugins", "commands"):
        if key in stage:
            value = stage[key]
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                errors.append(f"{path}.{key}: must be a list of strings")
    for key in ("profile", "image"):
        if key in stage and not isinstance(stage[key], str):
            errors.append(f"{path}.{key}: must be a string")
    if "config" in stage and not isinstance(stage["config"], dict):
        errors.append(f"{path}.config: must be a mapping")
    if "rules" in stage and not isinstance(stage["rules"], list):
        errors.append(f"{path}.rules: must be a list")
    return errors


def _validate_logging(section: Any) -> list[str]:
    if not isinstance(section, dict):
        return ["logging: must be a mapping"]
    errors = _check_unknown(section, LOGGING_KEYS, "logging")
    for key in LOGGING_KEYS & section.keys():
        if not isinstance(section[key], str):
            errors.append(f"logging.{key}: must be a string")
    return errors


def validate_contract(data: Any) -> list[str]:
    """Return a list of human-readable validation errors; an empty list means valid."""
    if not isinstance(data, dict):
        return ["contract must be a mapping at the top level"]

    errors = _check_unknown(data, TOP_LEVEL_KEYS, "top level")

    version = data.get("version")
    if version is None:
        errors.append("version: is required")
    elif str(version) not in SUPPORTED_VERSIONS:
        errors.append(f"version: unsupported value {version!r}, expected one of {list(SUPPORTED_VERSIONS)}")

    project = data.get("project")
    if not isinstance(project, str) or not project.strip():
        errors.append("project: is required and must be a non-empty string")

    if "determinism" in data:
        errors.extend(_validate_determinism(data["determinism"]))
    if "environment" in data:
        errors.extend(_validate_environment(data["environment"]))
    if "logging" in data:
        errors.extend(_validate_logging(data["logging"]))

    stages = data.get("stages")
    if not isinstance(stages, list) or not stages:
        errors.append("stages: is required and must be a non-empty list")
    else:
        seen_names: set[str] = set()
        for index, stage in enumerate(stages):
            errors.extend(_validate_stage(stage, index, seen_names))
    return errors


def check_lockfile(contract_dir: Path) -> list[str]:
    """Return an error when no known lockfile exists next to the contract."""
    if any((contract_dir / name).is_file() for name in LOCKFILE_NAMES):
        return []
    return [f"determinism.require_lockfile: no lockfile found in {contract_dir} ({', '.join(LOCKFILE_NAMES)})"]


def load_contract(path: str | Path) -> dict[str, Any]:
    """Read, parse and validate a ``harness.yaml`` file.

    Raises:
        ContractError: if the file is missing, malformed, invalid, or lacks a
            required lockfile when ``determinism.require_lockfile`` is true.
    """
    contract_path = Path(path)
    try:
        text = contract_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ContractError([f"file not found: {contract_path}"]) from exc
    except OSError as exc:
        raise ContractError([f"cannot read {contract_path}: {exc.strerror}"]) from exc

    try:
        data = parse_yaml_subset(text)
    except YamlSubsetError as exc:
        raise ContractError([f"yaml: {exc}"]) from exc

    errors = validate_contract(data)
    if not errors and data.get("determinism", {}).get("require_lockfile"):
        errors.extend(check_lockfile(contract_path.parent))
    if errors:
        raise ContractError(errors)
    return data
