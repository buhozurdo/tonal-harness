"""Tests for the harness.yaml parser and validator (TH-FEAT-1.1)."""

from __future__ import annotations

import datetime as dt

import pytest
import yaml

from tonal_harness.contract import ContractError, load_contract, validate_contract

README_EXAMPLE = """\
version: "1.0"
project: "my-data-and-ai-service"

determinism:
  enabled: true
  seed: 42
  timezone: "UTC"
  as_of: "2026-12-27T00:00:00Z"
  network: "isolated"
  require_lockfile: true
  sort_json_keys: true

environment:
  runner: container
  hermetic: true
  secrets:
    provider: env # or vault / cloud-secrets

stages:
  - name: preflight
    profile: devops
    plugins: [envcheck, secret-scanner]

  - name: contract-check
    profile: dataops
    plugin: jsonschema-changelog
    config:
      base_ref: origin/main
      schema_path: schemas/events.json

  - name: test-unit
    profile: dev
    image: python:3.12-slim@sha256:0000000000000000000000000000000000000000000000000000000000000000
    commands:
      - pytest tests/unit --cov=src --cov-report=json

  - name: rag-eval
    profile: dataops
    plugin: rag-evaluation-framework
    config:
      dataset: tests/datasets/golden_qa.json
      metrics: [faithfulness, relevance]
      temperature: 0

  - name: quality-gate
    profile: devops
    plugin: rule-engine-mini
    rules:
      - "metrics.test_coverage >= 80"
      - "metrics.rag.faithfulness >= 0.85"

logging:
  sanitizer: jsonmask
  audit: audit-log
"""


def _minimal(**overrides) -> dict:
    data = {"version": "1.0", "project": "p", "stages": [{"name": "s", "commands": ["true"]}]}
    data.update(overrides)
    return data


# --- Contract validation ----------------------------------------------------


def test_readme_example_is_valid() -> None:
    assert validate_contract(yaml.safe_load(README_EXAMPLE)) == []


def test_yaml_native_timestamp_is_accepted() -> None:
    data = _minimal(determinism={"as_of": dt.datetime(2026, 12, 27, tzinfo=dt.timezone.utc)})
    assert validate_contract(data) == []


def test_non_mapping_top_level_is_rejected() -> None:
    assert validate_contract(None) == ["contract must be a mapping at the top level"]


def test_minimal_contract_is_valid() -> None:
    assert validate_contract(_minimal()) == []


def test_missing_required_fields_are_reported() -> None:
    errors = validate_contract({})
    assert "version: is required" in errors
    assert "project: is required and must be a non-empty string" in errors
    assert "stages: is required and must be a non-empty list" in errors


def test_contract_must_be_a_mapping() -> None:
    assert validate_contract(["not", "a", "mapping"]) == ["contract must be a mapping at the top level"]


def test_unsupported_version_and_unknown_top_level_key() -> None:
    errors = validate_contract(_minimal(version="2.0", extra=1))
    assert any("unsupported value '2.0'" in error for error in errors)
    assert "top level: unknown key 'extra'" in errors


def test_determinism_rules() -> None:
    errors = validate_contract(
        _minimal(
            determinism={
                "enabled": "yes",
                "seed": "42",
                "timezone": "Europe/Madrid",
                "as_of": "not-a-date",
                "network": "open",
                "require_lockfile": 1,
                "sort_json_keys": "true",
                "bogus": True,
            }
        )
    )
    assert "determinism.enabled: must be true or false" in errors
    assert "determinism.require_lockfile: must be true or false" in errors
    assert "determinism.sort_json_keys: must be true or false" in errors
    assert "determinism.seed: must be an integer" in errors
    assert 'determinism.timezone: must be "UTC"' in errors
    assert "determinism.network: must be one of ['allowed', 'isolated']" in errors
    assert "determinism.as_of: 'not-a-date' is not a valid ISO-8601 timestamp" in errors
    assert "determinism: unknown key 'bogus'" in errors


def test_determinism_enabled_must_be_boolean() -> None:
    errors = validate_contract(_minimal(determinism={"enabled": "yes"}))
    assert "determinism.enabled: must be true or false" in errors


def test_environment_rules() -> None:
    errors = validate_contract(
        _minimal(environment={"runner": "vm", "hermetic": "yes", "secrets": {"provider": "file"}, "x": 1})
    )
    assert any(error.startswith("environment.runner") for error in errors)
    assert "environment.hermetic: must be true or false" in errors
    assert any(error.startswith("environment.secrets.provider") for error in errors)
    assert "environment: unknown key 'x'" in errors


def test_environment_and_secrets_must_be_mappings() -> None:
    assert validate_contract(_minimal(environment="container")) == ["environment: must be a mapping"]
    assert validate_contract(_minimal(environment={"secrets": "env"})) == [
        "environment.secrets: must be a mapping"
    ]


def test_logging_rules() -> None:
    assert validate_contract(_minimal(logging="jsonmask")) == ["logging: must be a mapping"]
    errors = validate_contract(_minimal(logging={"sanitizer": 1, "other": "x"}))
    assert "logging.sanitizer: must be a string" in errors
    assert "logging: unknown key 'other'" in errors


def test_stage_rules() -> None:
    errors = validate_contract(
        {
            "version": "1.0",
            "project": "p",
            "stages": [
                "not-a-mapping",
                {"name": "", "commands": ["x"]},
                {"name": "dup", "plugin": "a"},
                {"name": "dup", "plugin": "b"},
                {"name": "no-action"},
                {"name": "bad", "plugins": [1], "commands": "ls", "profile": 3, "image": 4,
                 "config": [], "rules": "x", "plugin": 5, "extra": True},
            ],
        }
    )
    assert "stages[0]: must be a mapping" in errors
    assert "stages[1].name: is required and must be a non-empty string" in errors
    assert "stages[3].name: duplicate stage name 'dup'" in errors
    assert "stages[4]: needs at least one of 'plugin', 'plugins' or 'commands'" in errors
    assert "stages[5].plugins: must be a list of strings" in errors
    assert "stages[5].commands: must be a list of strings" in errors
    assert "stages[5].profile: must be a string" in errors
    assert "stages[5].image: must be a string" in errors
    assert "stages[5].config: must be a mapping" in errors
    assert "stages[5].rules: must be a list" in errors
    assert "stages[5].plugin: must be a string" in errors
    assert "stages[5]: unknown key 'extra'" in errors


# --- load_contract ----------------------------------------------------------


def test_load_contract_returns_data_for_valid_file(tmp_path) -> None:
    path = tmp_path / "harness.yaml"
    path.write_text(README_EXAMPLE.replace("require_lockfile: true", "require_lockfile: false"), encoding="utf-8")
    data = load_contract(path)
    assert data["project"] == "my-data-and-ai-service"
    assert data["stages"][0]["name"] == "preflight"


def test_load_contract_requires_lockfile_when_configured(tmp_path) -> None:
    path = tmp_path / "harness.yaml"
    path.write_text(README_EXAMPLE, encoding="utf-8")
    with pytest.raises(ContractError) as excinfo:
        load_contract(path)
    assert any("no lockfile found" in error for error in excinfo.value.errors)

    (tmp_path / "uv.lock").write_text("", encoding="utf-8")
    assert load_contract(path)["version"] == "1.0"


def test_load_contract_wraps_yaml_errors(tmp_path) -> None:
    path = tmp_path / "harness.yaml"
    path.write_text("a: [1, 2\n", encoding="utf-8")
    with pytest.raises(ContractError) as excinfo:
        load_contract(path)
    assert excinfo.value.errors[0].startswith("yaml: ")
    assert "line 1" in excinfo.value.errors[0]


def test_load_contract_missing_file(tmp_path) -> None:
    with pytest.raises(ContractError, match="file not found"):
        load_contract(tmp_path / "nope.yaml")


def test_load_contract_unreadable_path(tmp_path) -> None:
    # A directory cannot be read as a file; the OSError branch reports it.
    with pytest.raises(ContractError, match="cannot read"):
        load_contract(tmp_path)


def test_non_string_choice_values_are_reported_not_crashing() -> None:
    errors = validate_contract(
        _minimal(
            determinism={"network": ["isolated"]},
            environment={"runner": {"kind": "container"}, "secrets": {"provider": [1]}},
        )
    )
    assert "determinism.network: must be one of ['allowed', 'isolated']" in errors
    assert any(error.startswith("environment.runner") for error in errors)
    assert any(error.startswith("environment.secrets.provider") for error in errors)


def test_non_utf8_contract_is_a_contract_error(tmp_path) -> None:
    path = tmp_path / "harness.yaml"
    path.write_bytes(b"project: \xff\xfe\n")
    with pytest.raises(ContractError, match="must be UTF-8 encoded"):
        load_contract(path)


def test_hermetic_requires_isolated_network_and_container_runner() -> None:
    errors = validate_contract(
        _minimal(
            determinism={"network": "allowed"},
            environment={"hermetic": True, "runner": "local"},
        )
    )
    assert 'environment.hermetic: requires determinism.network to be "isolated"' in errors
    assert 'environment.hermetic: requires environment.runner to be "container"' in errors


def test_hermetic_with_defaults_is_valid() -> None:
    assert validate_contract(_minimal(environment={"hermetic": True})) == []
