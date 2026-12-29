"""Tests for the harness.yaml parser and validator (TH-FEAT-1.1)."""

from __future__ import annotations

import pytest

from tonal_harness.contract import (
    ContractError,
    YamlSubsetError,
    load_contract,
    parse_yaml_subset,
    validate_contract,
)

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


# --- YAML subset parser -----------------------------------------------------


def test_parses_scalars() -> None:
    data = parse_yaml_subset("a: 1\nb: 2.5\nc: true\nd: False\ne: null\nf: ~\ng: plain text\n")
    assert data == {"a": 1, "b": 2.5, "c": True, "d": False, "e": None, "f": None, "g": "plain text"}


def test_parses_quoted_strings_and_keeps_hash_inside_quotes() -> None:
    data = parse_yaml_subset("a: \"x # not a comment\"\nb: 'it''s'\nc: value # comment\n")
    assert data == {"a": "x # not a comment", "b": "it's", "c": "value"}


def test_parses_flow_sequence_and_nested_sequence_of_mappings() -> None:
    text = (
        "items: [a, \"b, c\", 3]\n"
        "stages:\n"
        "  - name: one\n"
        "    commands:\n"
        "      - echo hi\n"
        "  - name: two\n"
    )
    assert parse_yaml_subset(text) == {
        "items": ["a", "b, c", 3],
        "stages": [{"name": "one", "commands": ["echo hi"]}, {"name": "two"}],
    }


def test_parses_sequence_at_same_indent_as_parent_key() -> None:
    text = "stages:\n- name: one\n- name: two\n"
    assert parse_yaml_subset(text) == {"stages": [{"name": "one"}, {"name": "two"}]}


def test_parses_empty_values_and_nested_dash_blocks() -> None:
    text = "a:\nb: 1\nlist:\n  -\n    x: 2\n  -\n"
    assert parse_yaml_subset(text) == {"a": None, "b": 1, "list": [{"x": 2}, None]}


def test_comment_handling_respects_escaped_quotes() -> None:
    assert parse_yaml_subset('a: "say \\"hi # there\\"" # tail\n') == {"a": 'say "hi # there"'}


def test_empty_document_parses_to_none() -> None:
    assert parse_yaml_subset("# only a comment\n\n") is None


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: 1\n\tb: 2\n", "tabs are not allowed"),
        ("a: 1\na: 2\n", "duplicate key"),
        ("a: |\n  text\n", "unsupported YAML construct"),
        ("a: {x: 1}\n", "unsupported YAML construct"),
        ("a: &anchor 1\n", "unsupported YAML construct"),
        ("a: \"unterminated\n", "invalid double-quoted string"),
        ("a: 'unterminated\n", "unterminated single-quoted string"),
        ("a: [1, 2\n", "unterminated flow sequence"),
        ("just text\n", "expected 'key: value'"),
        ("a:\n    b: 1\n  c: 2\n", "unexpected indentation"),
    ],
)
def test_parser_rejects_unsupported_or_malformed_yaml(text: str, message: str) -> None:
    with pytest.raises(YamlSubsetError, match=message):
        parse_yaml_subset(text)


# --- Contract validation ----------------------------------------------------


def test_readme_example_is_valid() -> None:
    assert validate_contract(parse_yaml_subset(README_EXAMPLE)) == []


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
    path.write_text("version: |\n  x\n", encoding="utf-8")
    with pytest.raises(ContractError) as excinfo:
        load_contract(path)
    assert excinfo.value.errors[0].startswith("yaml: line 1")


def test_load_contract_missing_file(tmp_path) -> None:
    with pytest.raises(ContractError, match="file not found"):
        load_contract(tmp_path / "nope.yaml")


def test_load_contract_unreadable_path(tmp_path) -> None:
    # A directory cannot be read as a file; the OSError branch reports it.
    with pytest.raises(ContractError, match="cannot read"):
        load_contract(tmp_path)
