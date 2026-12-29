"""Tests for the container runner and hermetic network isolation (TH-FEAT-2.1)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from tonal_harness import runner as runner_module
from tonal_harness.container import (
    ContainerError,
    build_docker_command,
    network_mode,
    validate_pinned_image,
)
from tonal_harness.determinism import DeterminismSettings
from tonal_harness.runner import RUNNER_CONTAINER, RunError, run_stages

DIGEST = "a" * 64
IMAGE = f"python:3.12-slim@sha256:{DIGEST}"
PY = f'"{sys.executable.replace(chr(92), "/")}"'
PASS = f'{PY} -c "import sys; sys.exit(0)"'


def _contract(stages: list[dict], **extra) -> dict:
    data = {"version": "1.0", "project": "p", "stages": stages}
    data.update(extra)
    return data


@pytest.mark.parametrize(
    "image",
    [IMAGE, "ghcr.io/org/app:1.0@sha256:" + "0" * 64, "alpine@sha256:" + "f" * 64],
)
def test_accepts_digest_pinned_images(image) -> None:
    assert validate_pinned_image(image) == image


@pytest.mark.parametrize(
    "image",
    [
        "python:3.12-slim",  # tag only
        f"python@sha256:{'A' * 64}",  # uppercase digest
        f"python@sha256:{'a' * 63}",  # short digest
        None,
        42,
        "",
    ],
)
def test_rejects_unpinned_or_malformed_images(image) -> None:
    with pytest.raises(ContainerError, match="pinned by digest"):
        validate_pinned_image(image)


def test_network_mode_maps_isolation() -> None:
    assert network_mode(True) == "none"
    assert network_mode(False) == "bridge"


def test_build_docker_command_is_hermetic(tmp_path) -> None:
    command = build_docker_command(
        image=IMAGE,
        argv=["pytest", "tests/unit"],
        workdir=tmp_path,
        env={"TZ": "UTC", "HARNESS_SEED": "42"},
        isolated=True,
        docker="docker",
    )
    assert command[:2] == ["docker", "run"]
    assert "--pull" in command and command[command.index("--pull") + 1] == "never"
    assert command[command.index("--network") + 1] == "none"
    assert command[command.index("-w") + 1] == "/workspace"
    assert f"{tmp_path.resolve()}:/workspace" in command
    assert command[command.index("--entrypoint") + 1] == "pytest"
    assert command[-2:] == [IMAGE, "tests/unit"]
    assert "-e" in command and "HARNESS_SEED=42" in command and "TZ=UTC" in command


def test_build_docker_command_rejects_empty_argv_and_tags(tmp_path) -> None:
    with pytest.raises(ContainerError, match="at least one argument"):
        build_docker_command(image=IMAGE, argv=[], workdir=tmp_path, env={}, isolated=True)
    with pytest.raises(ContainerError, match="pinned by digest"):
        build_docker_command(image="python:3.12", argv=["x"], workdir=tmp_path, env={}, isolated=True)


def test_settings_default_to_isolated_network() -> None:
    assert DeterminismSettings().network == "isolated"
    assert DeterminismSettings.from_contract({"network": "allowed"}).network == "allowed"


def test_container_stage_runs_through_docker(tmp_path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(runner_module.subprocess, "run", fake_run)
    contract = _contract(
        [{"name": "unit", "image": IMAGE, "commands": ["pytest tests/unit"]}],
        determinism={"network": "isolated", "seed": 7},
    )
    report = run_stages(contract, tmp_path, runner=RUNNER_CONTAINER, base_env={})
    assert report.exit_code == 0
    assert report.runner == RUNNER_CONTAINER
    assert len(calls) == 1
    assert calls[0][:2] == ["docker", "run"]
    assert calls[0][calls[0].index("--network") + 1] == "none"
    assert IMAGE in calls[0]


def test_network_allowed_uses_bridge(tmp_path, monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        runner_module.subprocess,
        "run",
        lambda argv, **kw: calls.append(list(argv)) or subprocess.CompletedProcess(argv, 0),
    )
    contract = _contract(
        [{"name": "net", "image": IMAGE, "commands": ["curl https://example.invalid"]}],
        determinism={"network": "allowed"},
    )
    run_stages(contract, tmp_path, runner=RUNNER_CONTAINER, base_env={})
    assert calls[0][calls[0].index("--network") + 1] == "bridge"


def test_container_stage_without_digest_is_a_run_error(tmp_path) -> None:
    contract = _contract([{"name": "unit", "image": "python:3.12", "commands": ["pytest"]}])
    with pytest.raises(RunError, match="stage 'unit'.*pinned by digest"):
        run_stages(contract, tmp_path, runner=RUNNER_CONTAINER, base_env={})


def test_missing_docker_is_a_run_error(tmp_path, monkeypatch) -> None:
    def missing(argv, **kwargs):
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(runner_module.subprocess, "run", missing)
    contract = _contract([{"name": "unit", "image": IMAGE, "commands": ["pytest"]}])
    with pytest.raises(RunError, match="executable not found"):
        run_stages(contract, tmp_path, runner=RUNNER_CONTAINER, base_env={})


def test_plugin_only_container_stage_needs_no_image(tmp_path) -> None:
    contract = _contract([{"name": "plug", "plugin": "envcheck", "config": {"required": []}}])
    report = run_stages(contract, tmp_path, runner=RUNNER_CONTAINER, base_env={})
    assert report.stages[0].status == "passed"


def test_unknown_runner_is_rejected(tmp_path) -> None:
    with pytest.raises(RunError, match="unknown runner 'vm'"):
        run_stages(_contract([{"name": "a", "commands": [PASS]}]), tmp_path, runner="vm")


def test_image_digest_is_part_of_run_hash(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(runner_module.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0))
    first = run_stages(
        _contract([{"name": "u", "image": IMAGE, "commands": ["pytest"]}]), tmp_path, runner=RUNNER_CONTAINER, base_env={}
    ).run_hash
    other = f"python:3.12-slim@sha256:{'b' * 64}"
    second = run_stages(
        _contract([{"name": "u", "image": other, "commands": ["pytest"]}]), tmp_path, runner=RUNNER_CONTAINER, base_env={}
    ).run_hash
    assert first != second
