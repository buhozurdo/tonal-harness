"""Command-line interface for tonal-harness."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from tonal_harness import __version__
from tonal_harness.contract import ContractError, load_contract
from tonal_harness.runner import RUNNER_CONTAINER, RUNNER_LOCAL, RunError, format_report, run_stages


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tonal",
        description="Unified, hermetic, deterministic execution harness.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="Execute harness stages.")
    run_parser.add_argument(
        "--local",
        action="store_true",
        help="Run on the host, ignoring environment.runner in the contract.",
    )
    run_parser.add_argument(
        "--deterministic",
        action="store_true",
        help="Enforce strict determinism.",
    )
    run_parser.add_argument("--stage", help="Run a specific stage.")
    run_parser.add_argument("--as-of", help="Frozen ISO-8601 timestamp (UTC).")
    run_parser.add_argument(
        "--file",
        default="harness.yaml",
        help="Path to the harness contract (default: harness.yaml).",
    )
    run_parser.add_argument(
        "--json",
        action="store_true",
        help="Print the run report as JSON on stdout.",
    )

    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate policies, lockfiles, and contracts without executing.",
    )
    validate_parser.add_argument(
        "--file",
        default="harness.yaml",
        help="Path to the harness contract (default: harness.yaml).",
    )

    return parser


def _run_validate(contract_file: str) -> int:
    """Validate the contract file and report the result. Returns the exit code."""
    try:
        load_contract(contract_file)
    except ContractError as exc:
        for error in exc.errors:
            print(f"tonal: {contract_file}: {error}", file=sys.stderr)
        return 1
    print(f"tonal: {contract_file} is valid.")
    return 0


def _run_run(args: argparse.Namespace) -> int:
    """Execute `tonal run`. Exit codes: 0 passed, 1 stage failed, 2 invalid request."""
    contract_path = Path(args.file)
    try:
        contract = load_contract(contract_path)
        if args.local:
            runner = RUNNER_LOCAL
        else:
            runner = (contract.get("environment") or {}).get("runner", RUNNER_CONTAINER)
        report = run_stages(
            contract,
            contract_path.resolve().parent,
            stage_name=args.stage,
            deterministic=args.deterministic,
            as_of=args.as_of,
            runner=runner,
        )
    except (ContractError, RunError) as exc:
        errors = exc.errors if isinstance(exc, ContractError) else [str(exc)]
        for error in errors:
            print(f"tonal: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return report.exit_code


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "validate":
        return _run_validate(args.file)

    if args.command == "run":
        return _run_run(args)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
