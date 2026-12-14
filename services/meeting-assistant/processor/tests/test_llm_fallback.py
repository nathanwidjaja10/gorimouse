"""Primary -> fallback model logic in RealBackend, with a fake Gemini client (no network)."""
import types as pytypes

import pytest
from google.genai import errors, types

from app import llm

P, F = "primary-model", "fallback-model"


def _err(cls, code, msg):
    return cls(code, {"error": {"message": msg, "status": "X"}})


class FakeModels:
    def __init__(self, script):
        self.script, self.calls = {k: list(v) for k, v in script.items()}, []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        step = self.script[model].pop(0)
        if isinstance(step, BaseException):
            raise step
        return pytypes.SimpleNamespace(
            parsed=llm.ChunkResult(utterances=[llm.Utterance(speaker="A", text=step)]), text=None,
            usage_metadata=pytypes.SimpleNamespace(prompt_token_count=10, candidates_token_count=5))


@pytest.fixture()
def make(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    def _make(script, models=(P, F)):
        b = llm.RealBackend.__new__(llm.RealBackend)
        b.client = pytypes.SimpleNamespace(models=FakeModels(script))
        b.types, b.errors, b.models, b.min_interval, b._last = types, errors, list(models), 0, 0.0
        return b

    return _make


def test_primary_ok_no_fallback(make):
    b = make({P: ["ok"], F: []})
    parsed, usage = b.generate("x", None, llm.ChunkResult)
    assert usage["model"] == P and "fallback_from" not in usage
    assert b.client.models.calls == [P]


def test_503_twice_then_fallback(make):
    e = _err(errors.ServerError, 503, "overloaded")
    b = make({P: [e, e], F: ["from fallback"]})
    parsed, usage = b.generate("x", None, llm.ChunkResult)
    assert usage["model"] == F and parsed.utterances[0].text == "from fallback"
    assert P in usage["fallback_from"] and "503" in usage["fallback_from"]
    assert b.client.models.calls == [P, P, F]


def test_404_model_removed_goes_straight_to_fallback(make):
    b = make({P: [_err(errors.ClientError, 404, "no longer available to new users")], F: ["ok"]})
    _, usage = b.generate("x", None, llm.ChunkResult)
    assert usage["model"] == F
    assert b.client.models.calls == [P, F]  # a 404 is not retried


def test_timeout_then_fallback(make):
    b = make({P: [TimeoutError("read timed out"), TimeoutError("read timed out")], F: ["ok"]})
    _, usage = b.generate("x", None, llm.ChunkResult)
    assert usage["model"] == F and "TimeoutError" in usage["fallback_from"]


def test_daily_quota_on_both_reports_clearly(make):
    q = _err(errors.ClientError, 429, "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    b = make({P: [q], F: [q]})
    with pytest.raises(llm.GeminiUnavailable, match="daily quota"):
        b.generate("x", None, llm.ChunkResult)
    assert b.client.models.calls == [P, F]  # a daily quota error is not retried


def test_both_down_gives_up_with_bounded_attempts(make):
    e = _err(errors.ServerError, 503, "overloaded")
    b = make({P: [e, e], F: [e, e, e]})
    with pytest.raises(llm.GeminiUnavailable) as ex:
        b.generate("x", None, llm.ChunkResult)
    assert len(b.client.models.calls) == 5  # 2 primary + 3 fallback, never hangs forever
    assert P in str(ex.value) and F in str(ex.value)


def test_single_model_gets_three_attempts(make):
    e = _err(errors.ServerError, 503, "overloaded")
    b = make({P: [e, e, "ok"]}, models=(P,))
    _, usage = b.generate("x", None, llm.ChunkResult)
    assert usage["model"] == P and len(b.client.models.calls) == 3


def test_duplicate_or_empty_model_names_are_ignored():
    # the real constructor (no network): an empty fallback or one equal to the primary does not cause duplicate attempts
    assert llm.RealBackend("fake-key", [P, "", P], 0).models == [P]
    assert llm.RealBackend("fake-key", [P, F], 0).models == [P, F]


def test_daily_quota_model_is_skipped_until_reset(make):
    q = errors.ClientError(429, {"error": {"message": "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier", "status": "RESOURCE_EXHAUSTED",
                                           "details": [{"retryDelay": "3950s"}]}})
    b = make({P: [q], F: ["a", "b"]})
    assert b.generate("x", None, llm.ChunkResult)[1]["model"] == F
    assert b.generate("x", None, llm.ChunkResult)[1]["model"] == F
    assert b.client.models.calls == [P, F, F]  # the second call does not touch the model whose quota is exhausted
    assert 3000 < b._skip_until[P] - __import__("time").time() <= 3950


def test_all_models_skipped_reports_clearly(make):
    q = errors.ClientError(429, {"error": {"message": "PerDay exhausted", "status": "X"}})
    b = make({P: [q], F: [q]})
    with pytest.raises(llm.GeminiUnavailable):
        b.generate("x", None, llm.ChunkResult)
    with pytest.raises(llm.GeminiUnavailable, match="skipped"):
        b.generate("x", None, llm.ChunkResult)
    assert b.client.models.calls == [P, F]
