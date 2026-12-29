"""RAG evaluation with a deterministic cache (TH-TASK-2.3.2).

A golden dataset is a JSON list of cases::

    [{"id": "q1", "question": "...", "answer": "...", "contexts": ["...", "..."]}]

Two backends score each case:

* ``builtin`` (default): deterministic lexical proxies that need no model.
  ``faithfulness`` is the share of the answer's content words found in the
  contexts. ``relevance`` is the share of the question's content words that
  the answer mentions. These are cheap checks, not a substitute for LLM judging.
* ``rag-evaluation-framework``: the optional package ``rag-evaluation-framework``
  (``pip install "tonal-harness[rag]"``). It uses its own ``faithfulness`` and
  ``answer_relevancy`` metrics with a judge provided by the contract.

The judge is configured as ``judge: "module:callable"``, where the callable
takes a prompt and returns text. No provider is hardcoded. The framework
backend needs ``judge`` and ``temperature: 0``.

Scores are cached in ``.tonal/cache/rag-eval.json``, keyed by a SHA-256 of the
metric name, backend, judge id, and case content. A repeated run therefore
returns the same numbers without asking the judge again.
"""

from __future__ import annotations

import importlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tonal_harness.determinism import canonical_json, sha256_hex

BACKEND_BUILTIN = "builtin"
BACKEND_FRAMEWORK = "rag-evaluation-framework"
BACKENDS = (BACKEND_BUILTIN, BACKEND_FRAMEWORK)
METRICS = ("faithfulness", "relevance")
BUILTIN_VERSION = "lexical-v1"
CACHE_FILE = Path(".tonal") / "cache" / "rag-eval.json"

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by did do does for from has have how in is it its of on or that the this to "
    "was were what when where which who why with".split()
)


class RagError(ValueError):
    """Raised when the dataset, configuration or backend cannot be used."""


@dataclass(frozen=True)
class Case:
    case_id: str
    question: str
    answer: str
    contexts: tuple[str, ...]


def load_dataset(path: Path) -> list[Case]:
    """Read and validate a golden dataset."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RagError(f"cannot read dataset {path.name}: {exc.strerror}") from exc
    except ValueError as exc:
        raise RagError(f"dataset {path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, list) or not data:
        raise RagError(f"dataset {path.name} must be a non-empty JSON list")
    cases: list[Case] = []
    seen: set[str] = set()
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise RagError(f"dataset case {index} must be an object")
        case_id = item.get("id")
        question, answer, contexts = item.get("question"), item.get("answer"), item.get("contexts")
        if not isinstance(case_id, str) or not case_id:
            raise RagError(f"dataset case {index} needs a string 'id'")
        if case_id in seen:
            raise RagError(f"duplicate case id {case_id!r}")
        seen.add(case_id)
        if not isinstance(question, str) or not isinstance(answer, str):
            raise RagError(f"case {case_id!r} needs string 'question' and 'answer'")
        if not isinstance(contexts, list) or not contexts or not all(isinstance(c, str) for c in contexts):
            raise RagError(f"case {case_id!r} needs a non-empty list of string 'contexts'")
        cases.append(Case(case_id, question, answer, tuple(contexts)))
    return cases


def _content_words(text: str) -> set[str]:
    return {word for word in _WORD_RE.findall(text.lower()) if word not in _STOPWORDS and len(word) > 1}


def builtin_faithfulness(case: Case) -> float:
    """Share of the answer's content words that appear in the contexts (1.0 if none)."""
    answer_words = _content_words(case.answer)
    if not answer_words:
        return 1.0
    context_words = set().union(*(_content_words(c) for c in case.contexts))
    return len(answer_words & context_words) / len(answer_words)


def builtin_relevance(case: Case) -> float:
    """Share of the question's content words that the answer mentions (1.0 if none)."""
    question_words = _content_words(case.question)
    if not question_words:
        return 1.0
    return len(question_words & _content_words(case.answer)) / len(question_words)


class ScoreCache:
    """A JSON file of computed scores, keyed by a SHA-256 of the inputs."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, float] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise RagError(f"cache file {path} is not valid JSON") from exc
            if isinstance(loaded, dict):
                self._data = {str(k): float(v) for k, v in loaded.items()}

    @staticmethod
    def key(metric: str, backend: str, judge_id: str, case: Case) -> str:
        payload = {
            "metric": metric,
            "backend": backend,
            "judge": judge_id,
            "version": BUILTIN_VERSION,
            "question": case.question,
            "answer": case.answer,
            "contexts": list(case.contexts),
        }
        return sha256_hex(canonical_json(payload).encode("utf-8"))

    def get(self, key: str) -> float | None:
        return self._data.get(key)

    def put(self, key: str, value: float) -> None:
        self._data[key] = value

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(canonical_json(self._data), encoding="utf-8")


def load_judge(spec: str) -> Callable[[str], str]:
    """Import a ``module:callable`` judge. The callable takes a prompt and returns text."""
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise RagError(f"judge must be 'module:callable', got {spec!r}")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise RagError(f"cannot import judge module {module_name!r}: {exc}") from exc
    fn = getattr(module, attr, None)
    if not callable(fn):
        raise RagError(f"judge {spec!r} is not a callable")
    return fn


def _framework_scores(
    cases: Sequence[Case], metric: str, judge_fn: Callable[[str], str], cache: ScoreCache, judge_id: str
) -> dict[str, float]:
    try:
        from rag_evaluation import CallableJudge, answer_relevancy, faithfulness
    except ImportError as exc:
        raise RagError(
            "backend 'rag-evaluation-framework' needs the package; install it with "
            "pip install \"tonal-harness[rag]\""
        ) from exc
    judge = CallableJudge(judge_fn)
    scores: dict[str, float] = {}
    for case in cases:
        key = cache.key(metric, BACKEND_FRAMEWORK, judge_id, case)
        cached = cache.get(key)
        if cached is None:
            if metric == "faithfulness":
                result = faithfulness(case.answer, list(case.contexts), judge)
            else:
                result = answer_relevancy(case.question, case.answer, judge)
            cached = float(result.score)
            cache.put(key, cached)
        scores[case.case_id] = cached
    return scores


def evaluate(
    contract_dir: Path,
    config: Mapping[str, Any],
) -> tuple[dict[str, float], dict[str, float]]:
    """Score every case for each metric. Returns (per-metric means, per-metric case scores)."""
    backend = config.get("backend", BACKEND_BUILTIN)
    if backend not in BACKENDS:
        raise RagError(f"backend must be one of {list(BACKENDS)}, got {backend!r}")
    temperature = config.get("temperature", 0)
    if temperature != 0 or isinstance(temperature, bool):
        raise RagError("temperature must be 0 for deterministic RAG evaluation")

    dataset_name = config.get("dataset")
    if not isinstance(dataset_name, str):
        raise RagError("rag-evaluation needs a 'dataset' path")
    cases = load_dataset(contract_dir / dataset_name)

    judge_id = "none"
    judge_fn: Callable[[str], str] | None = None
    if backend == BACKEND_FRAMEWORK:
        spec = config.get("judge")
        if not isinstance(spec, str):
            raise RagError("backend 'rag-evaluation-framework' needs a 'judge' of the form module:callable")
        judge_fn = load_judge(spec)
        judge_id = spec

    cache = ScoreCache(contract_dir / CACHE_FILE)
    per_metric: dict[str, dict[str, float]] = {}
    for metric in METRICS:
        if backend == BACKEND_FRAMEWORK:
            assert judge_fn is not None
            per_metric[metric] = _framework_scores(cases, metric, judge_fn, cache, judge_id)
            continue
        scorer = builtin_faithfulness if metric == "faithfulness" else builtin_relevance
        scores: dict[str, float] = {}
        for case in cases:
            key = cache.key(metric, BACKEND_BUILTIN, judge_id, case)
            cached = cache.get(key)
            if cached is None:
                cached = scorer(case)
                cache.put(key, cached)
            scores[case.case_id] = cached
        per_metric[metric] = scores
    cache.save()

    means = {metric: sum(scores.values()) / len(scores) for metric, scores in per_metric.items()}
    return means, {metric: len(scores) for metric, scores in per_metric.items()}


def rag_evaluation(config: Mapping[str, Any], contract_dir: Path):  # -> PluginResult
    """Plugin entry point: pass when each metric mean meets its ``thresholds`` entry."""
    from tonal_harness.plugins import PluginResult

    means, counts = evaluate(contract_dir, config)
    thresholds = config.get("thresholds") or {}
    if not isinstance(thresholds, Mapping):
        raise RagError("'thresholds' must be a mapping of metric to minimum score")
    failures: list[str] = []
    parts: list[str] = []
    for metric in METRICS:
        parts.append(f"{metric}={means[metric]:.3f} (n={counts[metric]})")
        if metric in thresholds:
            minimum = float(thresholds[metric])
            if means[metric] < minimum:
                failures.append(f"{metric} {means[metric]:.3f} < {minimum:g}")
    detail = ", ".join(parts)
    if failures:
        return PluginResult(False, detail + "; below threshold: " + "; ".join(failures))
    return PluginResult(True, detail)
