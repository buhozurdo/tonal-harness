"""Tests for the determinism engine and RunHash (TH-FEAT-1.2)."""

from __future__ import annotations

import datetime as dt

import pytest

from tonal_harness.determinism import (
    DeterminismError,
    DeterminismSettings,
    canonical_json,
    digest_file,
    digest_tree,
    parse_as_of,
    run_hash,
)

BASE_INPUTS = {
    "code_digest": "c" * 64,
    "variables": {"B": "2", "A": "1"},
    "lockfile_digest": "l" * 64,
    "seed": 42,
    "rules": ["metrics.test_coverage >= 80"],
}


def test_canonical_json_sorts_keys_and_is_compact() -> None:
    assert canonical_json({"b": 1, "a": {"d": 2, "c": 3}}) == '{"a":{"c":3,"d":2},"b":1}'


def test_canonical_json_rejects_nan() -> None:
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})


def test_run_hash_is_stable_and_ignores_key_order() -> None:
    first = run_hash(**BASE_INPUTS)
    reordered = dict(BASE_INPUTS, variables={"A": "1", "B": "2"})
    assert run_hash(**reordered) == first
    assert len(first) == 64


@pytest.mark.parametrize(
    "change",
    [
        {"code_digest": "d" * 64},
        {"variables": {"A": "1", "B": "3"}},
        {"lockfile_digest": "m" * 64},
        {"seed": 43},
        {"rules": []},
    ],
)
def test_run_hash_changes_when_any_input_changes(change) -> None:
    assert run_hash(**dict(BASE_INPUTS, **change)) != run_hash(**BASE_INPUTS)


def test_digest_file_and_tree_are_deterministic(tmp_path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "b.txt").write_text("beta", encoding="utf-8")
    assert len(digest_file(tmp_path / "b.txt")) == 64
    first = digest_tree(tmp_path)
    assert digest_tree(tmp_path) == first


def test_digest_tree_changes_when_a_file_is_renamed(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("same", encoding="utf-8")
    before = digest_tree(tmp_path)
    (tmp_path / "a.txt").rename(tmp_path / "renamed.txt")
    assert digest_tree(tmp_path) != before


def test_digest_tree_rejects_non_directory(tmp_path) -> None:
    with pytest.raises(DeterminismError, match="not a directory"):
        digest_tree(tmp_path / "missing")


def test_parse_as_of_accepts_z_offset_and_yaml_datetime() -> None:
    expected = dt.datetime(2026, 12, 27, tzinfo=dt.timezone.utc)
    assert parse_as_of("2026-12-27T00:00:00Z") == expected
    assert parse_as_of("2026-12-27T02:00:00+02:00") == expected
    assert parse_as_of(expected) == expected


@pytest.mark.parametrize("value", ["2026-12-27T00:00:00", "not-a-date", 20261227])
def test_parse_as_of_rejects_bad_values(value) -> None:
    with pytest.raises(DeterminismError):
        parse_as_of(value)


def test_settings_default_when_section_missing() -> None:
    settings = DeterminismSettings.from_contract(None)
    assert settings == DeterminismSettings()
    assert settings.environment() == {"TZ": "UTC", "HARNESS_SEED": "0"}


def test_settings_from_contract_section() -> None:
    settings = DeterminismSettings.from_contract(
        {"enabled": True, "seed": 42, "timezone": "UTC", "as_of": "2026-12-27T00:00:00Z", "sort_json_keys": False}
    )
    assert settings.enabled is True
    assert settings.sort_json_keys is False
    assert settings.environment() == {
        "TZ": "UTC",
        "HARNESS_SEED": "42",
        "HARNESS_AS_OF": "2026-12-27T00:00:00Z",
    }


def test_settings_reject_non_utc_timezone() -> None:
    settings = DeterminismSettings.from_contract({"timezone": "Europe/Madrid"})
    with pytest.raises(DeterminismError, match="timezone must be 'UTC'"):
        settings.environment()
