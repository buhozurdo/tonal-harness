"""Local runner for harness stages (TH-FEAT-1.3).

A stage's ``commands`` are executed in order from the contract's directory.
Commands are split with :func:`shlex.split` and run without a shell, so a
contract cannot inject shell syntax by accident. Stages that only reference
plugins are reported as ``skipped`` until plugin support lands.

Exit codes used by the CLI:

* ``0``: every selected stage passed (or was skipped);
* ``1``: a command failed, so the run stopped;
* ``2``: the request was invalid (bad contract, unknown stage, unsupported runner).
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from tonal_harness.contract import LOCKFILE_NAMES
from tonal_harness.determinism import (
    DeterminismError,
    DeterminismSettings,
    digest_file,
    digest_tree,
    run_hash,
)

STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"


class RunError(ValueError):
    """Raised when a run cannot start because the request is invalid."""


@dataclass
class CommandResult:
    command: str
    returncode: int


@dataclass
class StageResult:
    name: str
    status: str
    commands: list[CommandResult] = field(default_factory=list)
    detail: str = ""


@dataclass
class RunReport:
    run_hash: str
    deterministic: bool
    environment: dict[str, str]
    stages: list[StageResult]

    @property
    def exit_code(self) -> int:
        return 1 if any(stage.status == STATUS_FAILED for stage in self.stages) else 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _lockfile_digest(contract_dir: Path) -> str:
    for name in LOCKFILE_NAMES:
        candidate = contract_dir / name
        if candidate.is_file():
            return digest_file(candidate)
    return ""


def _select_stages(contract: Mapping[str, Any], stage_name: str | None) -> list[Mapping[str, Any]]:
    stages = list(contract["stages"])
    if stage_name is None:
        return stages
    selected = [stage for stage in stages if stage["name"] == stage_name]
    if not selected:
        known = ", ".join(stage["name"] for stage in stages)
        raise RunError(f"unknown stage {stage_name!r} (known stages: {known})")
    return selected


def run_stages(
    contract: Mapping[str, Any],
    contract_dir: str | Path,
    *,
    stage_name: str | None = None,
    deterministic: bool = False,
    as_of: str | None = None,
    base_env: Mapping[str, str] | None = None,
) -> RunReport:
    """Run the selected stages and return a :class:`RunReport`.

    Args:
        contract: the validated ``harness.yaml`` data.
        contract_dir: directory that contains the contract; commands run from here.
        stage_name: run only this stage, or every stage when ``None``.
        deterministic: enforce the determinism environment (``TZ=UTC``, seed, clock).
            Contracts that set ``determinism.enabled`` always enforce it.
        as_of: frozen clock that overrides ``determinism.as_of``.
        base_env: environment to start from; defaults to a copy of ``os.environ``.

    Raises:
        RunError: if the stage is unknown or the determinism settings are invalid.
    """
    root = Path(contract_dir)
    selected = _select_stages(contract, stage_name)

    try:
        settings = DeterminismSettings.from_contract(contract.get("determinism"))
        if as_of is not None:
            settings = DeterminismSettings(
                enabled=settings.enabled,
                seed=settings.seed,
                timezone=settings.timezone,
                as_of=DeterminismSettings.from_contract({"as_of": as_of}).as_of,
                sort_json_keys=settings.sort_json_keys,
            )
        enforce = deterministic or settings.enabled
        determinism_env = settings.environment() if enforce else {}
    except DeterminismError as exc:
        raise RunError(str(exc)) from exc

    env = dict(os.environ if base_env is None else base_env)
    env.update(determinism_env)

    rules = [rule for stage in selected for rule in stage.get("rules", [])]
    digest = run_hash(
        code_digest=digest_tree(root),
        variables=determinism_env,
        lockfile_digest=_lockfile_digest(root),
        seed=settings.seed,
        rules=rules,
    )

    results: list[StageResult] = []
    for stage in selected:
        commands = stage.get("commands") or []
        if not commands:
            results.append(StageResult(stage["name"], STATUS_SKIPPED, detail="no commands to run"))
            continue
        command_results: list[CommandResult] = []
        status = STATUS_PASSED
        for command in commands:
            completed = subprocess.run(shlex.split(command), cwd=root, env=env, check=False)
            command_results.append(CommandResult(command, completed.returncode))
            if completed.returncode != 0:
                status = STATUS_FAILED
                break
        results.append(StageResult(stage["name"], status, command_results))
        if status == STATUS_FAILED:
            break

    return RunReport(run_hash=digest, deterministic=enforce, environment=determinism_env, stages=results)


def format_report(report: RunReport) -> str:
    """Return a human-readable summary of ``report``."""
    lines = [
        f"RunHash: {report.run_hash}",
        f"Deterministic: {'yes' if report.deterministic else 'no'}",
    ]
    for stage in report.stages:
        lines.append(f"[{stage.status}] {stage.name}" + (f" ({stage.detail})" if stage.detail else ""))
    lines.append("Result: " + ("passed" if report.exit_code == 0 else "failed"))
    return "\n".join(lines)
