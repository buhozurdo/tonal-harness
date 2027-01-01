# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- The README and the package description now present Tonal as quality gates for AI and RAG systems, deterministic by default. Agent evaluation is listed in the roadmap as not implemented, and DataOps backfill is no longer planned.
- The README documents installation from PyPI and what `environment.hermetic` enforces.

## [0.2.1] - 2026-12-29

### Changed
- `README.md` now describes what 0.2.x implements: the container and local runners, determinism settings, built-in plugins, quality gates, RAG evaluation, audit trail and optional extras. Features that are not implemented (for example `environment.secrets`, `logging.sanitizer` and `environment.hermetic`) are listed under a Roadmap section.
- The README quick-start contract uses the built-in plugin names (`rag-evaluation`, not `rag-evaluation-framework`) and has been checked against the CLI.
- The README states that PyYAML is the only runtime dependency. The `tezca` extra is documented as an optional audit backend, and the `security` and `contracts` extras as reserved.

## [0.2.0] - 2026-12-28

### Added
- `harness.yaml` contract loader and validator (`tonal_harness.contract`), using PyYAML's safe loader.
- `tonal validate [--file harness.yaml]` checks the schema, stage definitions and, when `determinism.require_lockfile` is true, the presence of a lockfile.
- Determinism engine (`tonal_harness.determinism`): canonical JSON, `RunHash` (SHA-256 over code, variables, lockfile, seed and rules), and the `TZ=UTC` / `HARNESS_SEED` / frozen-clock environment for a run.
- Local runner and `tonal run --local [--deterministic] [--stage NAME] [--as-of TS] [--json]`. Exit codes: 0 passed, 1 a stage failed, 2 invalid request.
- Container runner (`tonal_harness.container`): stages run in digest-pinned images through Docker with `--pull never`; `determinism.network: isolated` (the default) runs them with `--network none`. `tonal run` uses `environment.runner` from the contract unless `--local` is passed.
- Built-in plugins (`tonal_harness.plugins`): `envcheck`, `secret-scanner`, `jsonmask` and `jsonschema-changelog`. Stages can name plugins with `plugin`/`plugins` and their `config`; a failing plugin fails the run.
- Audit trail: `logging.audit: audit-log` appends one JSON line per run to `.tonal/audit.jsonl` (RunHash, runner, stage outcomes, exit code). The `.tonal` directory is excluded from the code digest.
- Optional packages: `rule-engine-mini` evaluates quality-gate rules with `engine: package` (extra `rules`). `tezca` records audit events with `logging.audit_backend: tezca` (extra `audit`). The built-in engines stay the default.
- RAG evaluation (`rag-evaluation` plugin): scores a golden dataset with faithfulness and relevance. The built-in `builtin` backend is deterministic and needs no model. The optional `rag-evaluation-framework` backend (extra `rag`) takes a judge as `module:callable`. Scores are cached in `.tonal/cache/rag-eval.json`.
- Quality gates (`rule-engine-mini` plugin): stages evaluate rules such as `metrics.test_coverage >= 80` against a JSON metrics file. A missing metric fails the gate.

## [0.1.0] - 2026-12-28

### Added
- Initial `tonal-harness` package structure under `src/tonal_harness`.
- `pyproject.toml` configuration with `tonal` and `tonal-harness` CLI entrypoints and optional ecosystem extras.
- Initial CLI entrypoint (`tonal_harness.cli:main`) with `run` and `validate` subcommands.
- Smoke tests in `tests/test_cli.py`.

### Changed
- Updated `README.md` references, installation instructions, and CLI examples to `tonal-harness` and `tonal`.
