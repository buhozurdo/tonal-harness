<div align="center">

# Tonal

**A unified, hermetic, fully deterministic execution harness for Devs, DevOps, and DataOps.**

*Same inputs. Same environment. Exactly the same result. Every time.*

[![Version](https://img.shields.io/badge/version-1.0.0-blue.svg)](https://github.com/buhozurdo/tonal-harness) [![Python](https://img.shields.io/badge/python-3.12%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/) [![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Deterministic](https://img.shields.io/badge/reproducibility-bit--for--bit-success.svg)](#-strict-determinism-bit-for-bit) [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#-contributing)

[Quick Start](#-quick-start) • [Problems It Solves](#-problems-it-solves) • [Goals](#-goals) • [Ecosystem Plugins](#-modular-architecture-búho-zurdo-ecosystem) • [Contributing](#-contributing)

</div>

---

## 📖 Overview

**Tonal** is a lightweight orchestration layer that connects your code, data, and infrastructure through a **single declarative contract** (`harness.yaml`).

Instead of building a monolith that tries to replace Terraform, dbt, Pytest, or Kubernetes, **Tonal** acts as the **intelligent glue**: it orchestrates your existing tools in isolated environments, applies declarative quality gates, and ensures **strict reproducibility** on both a developer's laptop and your production cluster.

---

## 😫 Problems It Solves

As teams grow, friction between development, infrastructure, and data becomes costly. **Tonal** tackles these pain points at their source:

* **“It worked on my machine”:** No more flaky tests, floating dependencies (`latest`), or timezone differences between local environments and CI/CD.
* **Inconsistent pipelines with changing results:** Running the same commit with the same variables should not produce different outputs. Deterministic mode eliminates randomness.
* **Friction between Devs, DevOps, and DataOps:** Teams no longer need to maintain their own Bash scripts or sprawling YAML files. Everyone uses the same language (`harness.yaml`), while enabling only the plugins they need.
* **Silent changes that break production:** Detects breaking changes in data contracts, credential leaks, and regressions in AI/RAG pipelines **before** they reach production.
* **Lack of traceability and security in CI/CD:** Helps prevent PII or secrets from appearing in logs and keeps an auditable record of every run and approval decision.

---

## 🎯 Goals

1. **Unify without coupling:** Provide a small, fast *Core* where **Devs, DevOps, and DataOps** can work together without imposing unnecessary dependencies.
2. **Deliver real determinism:** Ensure that any run with the same `RunHash` produces exactly the same artifact and verdict.
3. **Speed up feedback:** Enable instant local validation before waiting 15 minutes for a remote pipeline.
4. **Bring engineering rigor to AI and data:** Treat LLM/RAG evaluations and data contracts as first-class citizens in CI/CD.

---

## 👥 One Core, Three Experiences

| Role | What Tonal Provides | What It Helps Avoid |
| :--- | :--- | :--- |
| **👨‍💻 Devs** | Local runs in seconds (`tonal run --local`), fast feedback, and ready-to-use isolated environments. | Configuring Kubernetes or struggling with broken local environments. |
| **⚙️ DevOps** | Golden paths, secure secret injection, idempotency, and centralized policies as code. | Shadow IT, unauditable scripts, and “ClickOps.” |
| **📊 DataOps** | Data contract and quality validation, backfill support, and deterministic RAG/AI evaluation. | Treating data pipelines like stateless microservices or leaking sensitive data. |

---

## 🔒 Strict Determinism (Bit-for-Bit)

In **Tonal**, the same inputs mean **exactly the same result**. To achieve this, the engine controls six common sources of variation:

1. **Pinned dependencies:** Container images are pinned by digest (`@sha256:...`), and lockfiles (`uv.lock`, `poetry.lock`, etc.) are required and validated.
2. **Fixed seeds:** `HARNESS_SEED` is injected for tests, synthetic data, and randomized processes.
3. **Controlled clock and timezone:** Runs are forced to use `TZ=UTC`, with support for a frozen timestamp (`--as-of`).
4. **Deterministic ordering:** JSON keys are normalized and sorted before comparisons or checksum calculations.
5. **Network isolation and immutable cache:** Network access is blocked by default during evaluation stages, with cache/snapshot support for LLMs (`temperature=0`, fixed model and index versions).
6. **Run fingerprint (`RunHash`):**

$$
\text{RunHash} = \text{SHA256}(\text{code} + \text{variables} + \text{lockfile} + \text{seed} + \text{rules})
$$

If two runs share the same `RunHash`, their output artifacts and quality-gate decisions should match exactly.

---

## 🧩 Modular Architecture (Búho Zurdo Ecosystem)

Keep your environment lightweight: install only the *Core*, or enable the Búho Zurdo ecosystem modules your project needs.

```bash
# Base installation (Core + CLI)
pip install tonal-harness

# Add the declarative policy and quality-gate engine
pip install "tonal-harness[rules]"

# Add deterministic evaluation for RAG/LLM pipelines
pip install "tonal-harness[rag]"

# Add security, contract, and observability plugins
pip install "tonal-harness[security,contracts,audit]"

# Full suite (Devs + DevOps + DataOps + AI)
pip install "tonal-harness[all]"
```

### Plugins and Integrations

| Module | Role in the Harness | Primary Audience |
| :--- | :--- | :--- |
| **[`rule-engine-mini`](https://github.com/buhozurdo/rule-engine-mini)** | Declarative quality-gate and policy engine for approving merges, deployments, or datasets. | DevOps / DataOps |
| **[`rag-evaluation-framework`](https://github.com/buhozurdo/rag-evaluation-framework)** | Deterministic quality and regression evaluations for RAG/LLM systems in CI/CD. | DataOps / Devs |
| **[`ai-rag-common-framework`](https://github.com/buhozurdo/ai-rag-common-framework)** | Shared connectors and observability for AI-assisted utilities (e.g., log analysis). | Devs / DevOps |
| **[`tezca`](https://github.com/buhozurdo/tezca)** | Inspection, diagnostics, and tooling utilities for extending the ecosystem. | Everyone |
| **`envcheck` & `secret-scanner`** | Preflight checks (Step 0): validate environment variables and block credential leaks. | DevOps / Devs |
| **`jsonmask`** | Output middleware that sanitizes PII and sensitive fields in logs and test samples. | DevOps / DataOps |
| **`jsonschema-changelog`** | Detects breaking changes in data and API contracts by comparing them with the main branch. | DataOps / Devs |
| **`audit-log`** | Structured traceability for runs, backfills, `RunHash` values, and rule decisions. | DevOps / DataOps |

---

## 🚀 Quick Start

### 1. Define your contract (`harness.yaml`)

```yaml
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
      - "contracts.breaking_changes == 0"
      - "security.critical_vulns == 0"

logging:
  sanitizer: jsonmask
  audit: audit-log
```

### 2. Run locally or in CI/CD

```bash
# Full local workflow with strict determinism
tonal run --local --deterministic

# Run with a frozen clock (ideal for DataOps backfills)
tonal run --stage rag-eval --as-of 2026-12-15T00:00:00Z

# Run a single stage (fast feedback for Devs)
tonal run --stage test-unit

# Validate policies, lockfiles, and contracts without deploying (dry run)
tonal validate
```

---

## 🤝 Contributing

Contributions are welcome! To add a plugin or improve the *Core*:

1. Keep the **Core** free of heavy dependencies; specific integrations belong in optional plugins.
2. Avoid circular dependencies: the Harness consumes ecosystem packages, not the other way around.
3. Include hermetic and deterministic tests in your PR.

---

## 📄 License

Distributed under the **MIT** license. See [`LICENSE`](LICENSE) for details.
