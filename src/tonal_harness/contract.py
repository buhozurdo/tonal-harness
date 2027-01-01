"""Parsing and validation of the ``harness.yaml`` contract (TH-FEAT-1.1).

The file is read with PyYAML's safe loader, so only plain YAML data is accepted
(no arbitrary Python object tags). This module then checks that data against
the contract schema and reports every problem it finds with a readable path.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

import yaml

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
LOGGING_KEYS = frozenset({"sanitizer", "audit", "audit_backend"})
STAGE_KEYS = frozenset({"name", "profile", "image", "plugin", "plugins", "commands", "config", "rules"})

class ContractError(ValueError):
    """Raised when a ``harness.yaml`` file cannot be read, parsed or validated."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


# ---------------------------------------------------------------------------
# Contract validation
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_choice(value: Any, allowed: frozenset[str]) -> bool:
    """Return True when ``value`` is a string in ``allowed``; unhashable values are not choices."""
    return isinstance(value, str) and value in allowed


def _check_unknown(section: dict[str, Any], allowed: frozenset[str], path: str) -> list[str]:
    return [f"{path}: unknown key {key!r}" for key in section if key not in allowed]


def _check_iso_timestamp(value: Any, path: str) -> list[str]:
    if isinstance(value, (_dt.datetime, _dt.date)):
        return []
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
    if "network" in section and not _is_choice(section["network"], NETWORK_MODES):
        errors.append(f"determinism.network: must be one of {sorted(NETWORK_MODES)}")
    if "as_of" in section:
        errors.extend(_check_iso_timestamp(section["as_of"], "determinism.as_of"))
    return errors


def _validate_environment(section: Any) -> list[str]:
    if not isinstance(section, dict):
        return ["environment: must be a mapping"]
    errors = _check_unknown(section, ENVIRONMENT_KEYS, "environment")
    if "runner" in section and not _is_choice(section["runner"], RUNNERS):
        errors.append(f"environment.runner: must be one of {sorted(RUNNERS)}")
    if "hermetic" in section and not isinstance(section["hermetic"], bool):
        errors.append("environment.hermetic: must be true or false")
    if "secrets" in section:
        secrets = section["secrets"]
        if not isinstance(secrets, dict):
            errors.append("environment.secrets: must be a mapping")
        else:
            errors.extend(_check_unknown(secrets, frozenset({"provider"}), "environment.secrets"))
            if "provider" in secrets and not _is_choice(secrets["provider"], SECRET_PROVIDERS):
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


def _validate_hermetic(data: dict[str, Any]) -> list[str]:
    """``environment.hermetic: true`` needs the container runner and isolated network."""
    environment = data.get("environment")
    if not isinstance(environment, dict) or environment.get("hermetic") is not True:
        return []
    errors: list[str] = []
    determinism = data.get("determinism")
    if isinstance(determinism, dict) and determinism.get("network", "isolated") != "isolated":
        errors.append('environment.hermetic: requires determinism.network to be "isolated"')
    if environment.get("runner", "container") != "container":
        errors.append('environment.hermetic: requires environment.runner to be "container"')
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
    errors.extend(_validate_hermetic(data))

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
    except UnicodeDecodeError as exc:
        raise ContractError([f"{contract_path} must be UTF-8 encoded: {exc.reason}"]) from exc
    except OSError as exc:
        raise ContractError([f"cannot read {contract_path}: {exc.strerror}"]) from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContractError([f"yaml: {exc}"]) from exc

    errors = validate_contract(data)
    if not errors and data.get("determinism", {}).get("require_lockfile"):
        errors.extend(check_lockfile(contract_path.parent))
    if errors:
        raise ContractError(errors)
    return data
