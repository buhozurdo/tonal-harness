# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-28

### Added
- Initial `tonal-harness` package structure under `src/tonal_harness`.
- `pyproject.toml` configuration with `tonal` and `tonal-harness` CLI entrypoints and optional ecosystem extras.
- Initial CLI entrypoint (`tonal_harness.cli:main`) with `run` and `validate` subcommands.
- Smoke tests in `tests/test_cli.py`.

### Changed
- Updated `README.md` references, installation instructions, and CLI examples to `tonal-harness` and `tonal`.
