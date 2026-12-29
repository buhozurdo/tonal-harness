"""Tests for the built-in preflight, security and contract plugins (TH-FEAT-2.2)."""

from __future__ import annotations

import json
import subprocess

import pytest

from tonal_harness.plugins import (
    PLUGINS,
    PluginError,
    _breaking_changes,
    _schema_facts,
    envcheck,
    jsonmask,
    jsonschema_changelog,
    run_plugin,
    secret_scanner,
)

AWS_KEY = "AKIA" + "A" * 16  # shaped like an AWS access key id, not a real credential


def test_registry_lists_the_plugins() -> None:
    assert set(PLUGINS) == {
        "envcheck",
        "secret-scanner",
        "jsonmask",
        "jsonschema-changelog",
        "rule-engine-mini",
        "rag-evaluation",
    }


def test_unknown_plugin_raises() -> None:
    with pytest.raises(PluginError, match="unknown plugin"):
        run_plugin("nope", {}, None)


# --- envcheck ---------------------------------------------------------------


def test_envcheck_passes_when_variables_are_set(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TH_A", "1")
    result = envcheck({"required": ["TH_A"]}, tmp_path)
    assert result.passed and result.detail == "1 variable(s) set"


def test_envcheck_reports_missing_and_empty(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TH_MISSING", raising=False)
    monkeypatch.setenv("TH_EMPTY", "")
    result = envcheck({"required": ["TH_MISSING", "TH_EMPTY"]}, tmp_path)
    assert not result.passed
    assert "TH_MISSING, TH_EMPTY" in result.detail


def test_envcheck_rejects_bad_config(tmp_path) -> None:
    with pytest.raises(PluginError, match="must be a list of strings"):
        envcheck({"required": "TH_A"}, tmp_path)


# --- secret-scanner ---------------------------------------------------------


def test_secret_scanner_passes_clean_project(tmp_path) -> None:
    (tmp_path / "src.py").write_text("print('hello')\n", encoding="utf-8")
    assert secret_scanner({}, tmp_path).passed


def test_secret_scanner_flags_file_and_line_without_leaking_value(tmp_path) -> None:
    (tmp_path / "config.py").write_text(f"x = 1\nkey = '{AWS_KEY}'\n", encoding="utf-8")
    result = secret_scanner({}, tmp_path)
    assert not result.passed
    assert "config.py:2 (AWS access key id)" in result.detail
    assert AWS_KEY not in result.detail


@pytest.mark.parametrize(
    "line",
    [
        "-----BEGIN RSA PRIVATE KEY-----",
        "api_key = 'abcdefgh12345'",
        "password: \"hunter2hunter2\"",
        "ghp_" + "a" * 36,
    ],
)
def test_secret_scanner_patterns(tmp_path, line) -> None:
    (tmp_path / "f.txt").write_text(line + "\n", encoding="utf-8")
    assert not secret_scanner({}, tmp_path).passed


def test_secret_scanner_skips_excluded_dirs_and_binary_files(tmp_path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(AWS_KEY, encoding="utf-8")
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe" + AWS_KEY.encode())
    assert secret_scanner({}, tmp_path).passed


# --- jsonmask ---------------------------------------------------------------


def _write_json(path, data) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_jsonmask_passes_when_fields_are_masked(tmp_path) -> None:
    (tmp_path / "samples").mkdir()
    _write_json(tmp_path / "samples" / "a.json", {"email": "***", "items": [{"ssn": "***"}]})
    assert jsonmask({"paths": ["samples/*.json"], "fields": ["email", "ssn"]}, tmp_path).passed


def test_jsonmask_flags_unmasked_fields(tmp_path) -> None:
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")
    _write_json(tmp_path / "a.json", {"Email": "ana@example.com", "nested": {"ssn": "123"}})
    result = jsonmask({"paths": ["a.json"], "fields": ["email", "ssn"]}, tmp_path)
    assert not result.passed
    assert "a.json:Email" in result.detail and "a.json:nested.ssn" in result.detail


def test_jsonmask_handles_no_match_invalid_json_and_bad_config(tmp_path) -> None:
    assert not jsonmask({"paths": ["none/*.json"], "fields": ["x"]}, tmp_path).passed
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert "not valid JSON" in jsonmask({"paths": ["bad.json"], "fields": ["x"]}, tmp_path).detail
    with pytest.raises(PluginError, match="non-empty"):
        jsonmask({"paths": [], "fields": ["x"]}, tmp_path)


# --- jsonschema-changelog ---------------------------------------------------


def _git(repo, *args) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _repo_with_schema(tmp_path, base_schema, new_schema):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "ci@example.invalid")
    _git(tmp_path, "config", "user.name", "ci")
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "events.json").write_text(json.dumps(base_schema), encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "branch", "-M", "main")
    (tmp_path / "schemas" / "events.json").write_text(json.dumps(new_schema), encoding="utf-8")
    return {"base_ref": "main", "schema_path": "schemas/events.json"}


BASE = {
    "type": "object",
    "required": ["id"],
    "properties": {
        "id": {"type": "string"},
        "kind": {"type": "string", "enum": ["a", "b"]},
    },
}


def test_schema_compatible_change_passes(tmp_path) -> None:
    new = json.loads(json.dumps(BASE))
    new["properties"]["extra"] = {"type": "integer"}
    config = _repo_with_schema(tmp_path, BASE, new)
    assert jsonschema_changelog(config, tmp_path).passed


def test_removed_property_is_breaking(tmp_path) -> None:
    new = {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}
    config = _repo_with_schema(tmp_path, BASE, new)
    result = jsonschema_changelog(config, tmp_path)
    assert not result.passed
    assert "removed property /kind" in result.detail


def test_type_enum_and_required_changes_are_breaking(tmp_path) -> None:
    new = {
        "type": "object",
        "required": ["id", "kind"],
        "properties": {"id": {"type": "integer"}, "kind": {"type": "string", "enum": ["a"]}},
    }
    config = _repo_with_schema(tmp_path, BASE, new)
    detail = jsonschema_changelog(config, tmp_path).detail
    assert "type changed at /id" in detail
    assert "enum values removed at /kind" in detail
    assert "new required field kind" in detail


def test_schema_compare_errors_are_reported(tmp_path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "events.json").write_text("{}", encoding="utf-8")
    result = jsonschema_changelog({"base_ref": "nope", "schema_path": "events.json"}, tmp_path)
    assert not result.passed
    assert "cannot compare schemas" in result.detail
    with pytest.raises(PluginError, match="string"):
        jsonschema_changelog({"base_ref": 1, "schema_path": "x"}, tmp_path)


def test_schema_facts_and_breaking_changes_helpers() -> None:
    facts: dict = {}
    _schema_facts({"properties": {"a": {"type": "string", "enum": ["x"]}}, "required": ["a"]}, "", facts)
    assert facts["/a#type"] == "string"
    assert facts["/a#enum"] == ["x"]
    assert facts["#required:a"] is True
    assert _breaking_changes({"/a#type": "string"}, {"/a#type": "string"}) == []
    assert _breaking_changes({"#required:a": True}, {}) == ["removed required at "]
    assert _schema_facts("not-a-dict", "", {}) is None
