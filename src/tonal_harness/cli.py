"""Command-line interface for tonal-harness."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from tonal_harness import __version__
from tonal_harness.contract import ContractError, load_contract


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
    run_parser.add_argument("--local", action="store_true", help="Run locally.")
    run_parser.add_argument(
        "--deterministic",
        action="store_true",
        help="Enforce strict determinism.",
    )
    run_parser.add_argument("--stage", help="Run a specific stage.")
    run_parser.add_argument("--as-of", help="Frozen ISO-8601 timestamp (UTC).")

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
        print(f"tonal: '{args.command}' is not implemented yet.", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
