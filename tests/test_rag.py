"""Tests for RAG evaluation with a deterministic cache (TH-TASK-2.3.2)."""

from __future__ import annotations

import json
import sys
import types

import pytest

from tonal_harness import rag
from tonal_harness.plugins import PluginError, run_plugin
from tonal_harness.rag import (
    CACHE_FILE,
    Case,
    RagError,
    ScoreCache,
    builtin_faithfulness,
    builtin_relevance,
    evaluate,
    load_dataset,
    load_judge,
)

DATASET = [
    {
        "id": "q1",
        "question": "What is the capital of France?",
        "answer": "The capital of France is Paris.",
        "contexts": ["Paris is the capital and largest city of France."],
    },
    {
        "id": "q2",
        "question": "Who wrote Hamlet?",
        "answer": "Hamlet was written by Charles Dickens.",
        "contexts": ["Hamlet is a tragedy written by William Shakespeare."],
    },
]


def _write_dataset(tmp_path, data=DATASET) -> str:
    (tmp_path / "golden.json").write_text(json.dumps(data), encoding="utf-8")
    return "golden.json"


def test_builtin_scores_are_lexical_shares() -> None:
    case = Case("c", "What is the capital of France?", "The capital of France is Paris.",
                ("Paris is the capital of France.",))
    assert builtin_faithfulness(case) == 1.0
    assert builtin_relevance(case) == 1.0
    unsupported = Case("u", "Who wrote Hamlet?", "Hamlet was written by Charles Dickens.",
                       ("Hamlet is a tragedy written by William Shakespeare.",))
    assert builtin_faithfulness(unsupported) < 1.0
    assert builtin_faithfulness(Case("e", "q", "the is a", ("x",))) == 1.0  # no content words
    assert builtin_relevance(Case("e", "the of", "anything", ("x",))) == 1.0


def test_load_dataset_validates_shape(tmp_path) -> None:
    assert [c.case_id for c in load_dataset(tmp_path / _write_dataset(tmp_path))] == ["q1", "q2"]
    cases = [
        ("[]", "non-empty"),
        ("not json", "not valid JSON"),
        ('[1]', "must be an object"),
        ('[{"question": "q", "answer": "a", "contexts": ["c"]}]', "needs a string 'id'"),
        ('[{"id": "x", "question": 1, "answer": "a", "contexts": ["c"]}]', "string 'question'"),
        ('[{"id": "x", "question": "q", "answer": "a", "contexts": []}]', "non-empty list"),
        ('[{"id": "x", "question": "q", "answer": "a", "contexts": ["c"]},'
         '{"id": "x", "question": "q", "answer": "a", "contexts": ["c"]}]', "duplicate case id"),
    ]
    for index, (text, message) in enumerate(cases):
        path = tmp_path / f"bad{index}.json"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(RagError, match=message):
            load_dataset(path)
    with pytest.raises(RagError, match="cannot read"):
        load_dataset(tmp_path / "missing.json")


def test_builtin_evaluation_means_and_cache(tmp_path) -> None:
    name = _write_dataset(tmp_path)
    means, counts = evaluate(tmp_path, {"dataset": name})
    assert counts == {"faithfulness": 2, "relevance": 2}
    assert 0.0 < means["faithfulness"] <= 1.0
    cache_file = tmp_path / CACHE_FILE
    assert cache_file.is_file()
    assert evaluate(tmp_path, {"dataset": name})[0] == means


def test_cache_returns_stored_values_without_recomputing(tmp_path, monkeypatch) -> None:
    name = _write_dataset(tmp_path)
    evaluate(tmp_path, {"dataset": name})
    monkeypatch.setattr(rag, "builtin_faithfulness", lambda case: pytest.fail("should come from cache"))
    monkeypatch.setattr(rag, "builtin_relevance", lambda case: pytest.fail("should come from cache"))
    evaluate(tmp_path, {"dataset": name})


def test_cache_rejects_corrupt_file(tmp_path) -> None:
    (tmp_path / CACHE_FILE).parent.mkdir(parents=True)
    (tmp_path / CACHE_FILE).write_text("{", encoding="utf-8")
    with pytest.raises(RagError, match="cache file"):
        ScoreCache(tmp_path / CACHE_FILE)
    (tmp_path / CACHE_FILE).write_text("[1]", encoding="utf-8")
    assert ScoreCache(tmp_path / CACHE_FILE).get("x") is None


def test_config_errors(tmp_path) -> None:
    name = _write_dataset(tmp_path)
    with pytest.raises(RagError, match="backend must be one of"):
        evaluate(tmp_path, {"dataset": name, "backend": "magic"})
    with pytest.raises(RagError, match="temperature must be 0"):
        evaluate(tmp_path, {"dataset": name, "temperature": 0.7})
    with pytest.raises(RagError, match="needs a 'dataset'"):
        evaluate(tmp_path, {})
    with pytest.raises(RagError, match="needs a 'judge'"):
        evaluate(tmp_path, {"dataset": name, "backend": "rag-evaluation-framework"})
    with pytest.raises(RagError, match="must be 'module:callable'"):
        load_judge("no-colon")
    with pytest.raises(RagError, match="cannot import judge module"):
        load_judge("tonal_no_such_module:fn")
    with pytest.raises(RagError, match="not a callable"):
        load_judge("json:__doc__")


def test_plugin_passes_and_fails_on_thresholds(tmp_path) -> None:
    name = _write_dataset(tmp_path)
    passing = run_plugin("rag-evaluation", {"dataset": name, "thresholds": {"faithfulness": 0.0}}, tmp_path)
    assert passing.passed
    assert "faithfulness=" in passing.detail and "relevance=" in passing.detail
    failing = run_plugin("rag-evaluation", {"dataset": name, "thresholds": {"faithfulness": 1.01}}, tmp_path)
    assert not failing.passed
    assert "below threshold" in failing.detail


def test_plugin_wraps_rag_errors(tmp_path) -> None:
    with pytest.raises(PluginError, match="needs a 'dataset'"):
        run_plugin("rag-evaluation", {}, tmp_path)
    with pytest.raises(PluginError, match="must be a mapping"):
        run_plugin("rag-evaluation", {"dataset": _write_dataset(tmp_path), "thresholds": "x"}, tmp_path)


def _fake_judge_module(monkeypatch, calls: list[str]) -> str:
    module = types.ModuleType("tonal_fake_judge")

    def judge(prompt: str) -> str:
        calls.append(prompt)
        return json.dumps({"score": 0.75, "reason": "stub judge"})

    module.judge = judge
    monkeypatch.setitem(sys.modules, "tonal_fake_judge", module)
    return "tonal_fake_judge:judge"


def test_framework_backend_uses_judge_and_caches(tmp_path, monkeypatch) -> None:
    pytest.importorskip("rag_evaluation")
    calls: list[str] = []
    spec = _fake_judge_module(monkeypatch, calls)
    name = _write_dataset(tmp_path)
    config = {"dataset": name, "backend": "rag-evaluation-framework", "judge": spec}
    means, counts = evaluate(tmp_path, config)
    assert means == {"faithfulness": 0.75, "relevance": 0.75}
    assert counts == {"faithfulness": 2, "relevance": 2}
    first_calls = len(calls)
    assert first_calls == 4
    evaluate(tmp_path, config)
    assert len(calls) == first_calls  # second run is served from the cache


def test_framework_backend_reports_missing_package(tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "rag_evaluation", None)
    calls: list[str] = []
    spec = _fake_judge_module(monkeypatch, calls)
    with pytest.raises(RagError, match="pip install"):
        evaluate(tmp_path, {"dataset": _write_dataset(tmp_path), "backend": "rag-evaluation-framework", "judge": spec})
