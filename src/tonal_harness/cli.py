"""Command-line interface for tonal-harness."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from tonal_harness import __version__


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

    subparsers.add_parser(
        "validate",
        help="Validate policies, lockfiles, and contracts without executing.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command in {"run", "validate"}:
        print(f"tonal: '{args.command}' is not implemented yet.", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
