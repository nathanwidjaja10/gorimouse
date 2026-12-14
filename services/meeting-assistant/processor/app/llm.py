"""Gemini backend (free tier) and a fake backend for offline tests."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from .config import cfg

log = logging.getLogger("llm")
INLINE_LIMIT = 15 * 1024 * 1024  # above this size the audio is uploaded through the Files API


class GeminiUnavailable(RuntimeError):
    """Gemini cannot be used right now (quota exhausted, wrong key, repeated errors). The caller may fall back."""


class Utterance(BaseModel):
    speaker: str
    text: str


class TimedUtterance(BaseModel):
    speaker: str
    text: str
    start: Optional[str] = None  # "MM:SS" from the start of the chunk


class ChunkResult(BaseModel):
    utterances: list[Utterance]


class TimedChunkResult(BaseModel):
    utterances: list[TimedUtterance]


class ActionItem(BaseModel):
    task: str
    assignee: Optional[str] = None
    due_date: Optional[str] = None


class SummaryItem(BaseModel):
    """One item of a custom summary section: Q&A (title=question, detail=answer), bug or workflow (detail + example), etc."""
    title: str
    detail: str = ""
    example: Optional[str] = None  # concrete example case mentioned in the meeting
    at: Optional[str] = None  # time the discussion started, same format as in the transcript


class SummarySection(BaseModel):
    title: str
    items: list[SummaryItem] = []


class MeetingSummary(BaseModel):
    topic: str = ""  # meeting topic, one line
    executive_summary: str
    key_points: list[str] = []  # key points of the summary
    key_decisions: list[str]
    action_items: list[ActionItem]
    custom_sections: list[SummarySection] = []  # only filled when the meeting has a summary focus


class Fix(BaseModel):
    id: int
    corrected: str


class FixList(BaseModel):
    """Selective correction result: only the utterances that changed are returned."""
    fixes: list[Fix]


def _retry_delay(e) -> float:
    """Seconds until the quota recovers according to Google (retryDelay in the error details). If absent: 1 hour."""
    d = getattr(e, "details", None)
    items = d.get("error", {}).get("details", []) if isinstance(d, dict) else []
    for det in items:
        m = re.match(r"([\d.]+)s", str(det.get("retryDelay", "")))
        if m:
            return min(float(m.group(1)), 6 * 3600)
    return 3600.0


class _ModelFailed(Exception):
    """One model failed after retries. permanent=True: retrying the same model is pointless."""

    def __init__(self, reason: str, permanent: bool = False):
        super().__init__(reason)
        self.permanent = permanent


class RealBackend:
    """Gemini with an ordered list of models: the primary first, then the fallback if it fails (503, timeout, quota, model missing)."""

    name = "gemini"

    def __init__(self, api_key: str, models: list[str], min_interval: float, timeout_s: float = 120):
        from google import genai
        from google.genai import errors, types

        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))
        self.types, self.errors = types, errors
        self.models = [m for i, m in enumerate(models) if m and m not in models[:i]]
        self.min_interval = min_interval
        self._last = 0.0

    def _audio_part(self, path: Path):
        if path.stat().st_size <= INLINE_LIMIT:
            return self.types.Part.from_bytes(data=path.read_bytes(), mime_type="audio/mp3"), None
        f = self.client.files.upload(file=str(path))
        while getattr(f.state, "name", "") == "PROCESSING":
            time.sleep(2)
            f = self.client.files.get(name=f.name)
        return f, f.name

    def _call(self, model: str, parts: list, cfgx, schema, max_attempts: int):
        reason = "unknown"
        for attempt in range(1, max_attempts + 1):
            wait = self.min_interval - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            t0 = time.time()
            last = attempt == max_attempts
            try:
                resp = self.client.models.generate_content(model=model, contents=parts, config=cfgx)
                u = resp.usage_metadata
                usage = {
                    "model": model,
                    "latency_s": round(time.time() - t0, 2),
                    "prompt_tokens": getattr(u, "prompt_token_count", None),
                    "output_tokens": getattr(u, "candidates_token_count", None),
                }
                parsed = resp.parsed if resp.parsed is not None else schema.model_validate_json(resp.text)
                return parsed, usage
            except self.errors.APIError as e:
                code = getattr(e, "code", None)
                reason = f"API {code}: {str(e)[:160]}"
                if code == 429 and re.search(r"per ?day", str(e), re.I):
                    # skip this model until the quota recovers, so each call does not waste a request on a model that will certainly fail
                    self.__dict__.setdefault("_skip_until", {})[model] = time.time() + _retry_delay(e)
                    raise _ModelFailed(f"daily quota exhausted ({reason})", permanent=True) from e
                if code not in (429, 500, 503, 504):  # 400/401/403/404: retrying does not help
                    raise _ModelFailed(reason, permanent=True) from e
                if last:
                    raise _ModelFailed(reason) from e
                delay = 10 * 2 ** (attempt - 1)
                log.warning("Gemini %s %s, retrying in %ss (attempt %s/%s)", model, code, delay, attempt, max_attempts)
                time.sleep(delay)
            except (ValueError, TypeError) as e:  # invalid JSON/schema
                reason = f"invalid output: {str(e)[:120]}"
                if last:
                    raise _ModelFailed(reason) from e
            except Exception as e:  # noqa: BLE001  timeout/network (httpx etc.), not an API error
                reason = f"{type(e).__name__}: {str(e)[:120]}"
                log.warning("Gemini %s network error/timeout: %s (attempt %s/%s)", model, reason, attempt, max_attempts)
                if last:
                    raise _ModelFailed(reason) from e
                time.sleep(3)
        raise _ModelFailed(reason)

    def generate(self, prompt: str, audio: Optional[Path], schema):
        parts: list = [prompt]
        uploaded = None
        try:
            if audio:
                part, uploaded = self._audio_part(audio)
                parts.insert(0, part)
            cfgx = self.types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0)
            failures: list[str] = []
            skip = self.__dict__.setdefault("_skip_until", {})
            for i, model in enumerate(self.models):
                if time.time() < skip.get(model, 0):
                    failures.append(f"{model}: daily quota exhausted, skipped until it recovers")
                    continue
                # the primary model gives up quickly (2 attempts) so the fallback is used soon
                attempts = 2 if i < len(self.models) - 1 else 3
                try:
                    parsed, usage = self._call(model, parts, cfgx, schema, attempts)
                    if failures:
                        usage["fallback_from"] = "; ".join(failures)
                        log.warning("Using fallback model %s after: %s", model, usage["fallback_from"])
                    return parsed, usage
                except _ModelFailed as e:
                    failures.append(f"{model}: {e}")
            raise GeminiUnavailable(" | ".join(failures) or "no model configured")
        finally:
            if uploaded:
                try:
                    self.client.files.delete(name=uploaded)
                except Exception:  # noqa: BLE001
                    pass


class DryBackend:
    """No network. Used to try the flow and the UI without an API key."""

    name = "dry-run"

    def generate(self, prompt: str, audio: Optional[Path], schema):
        usage = {"model": "dry-run", "latency_s": 0.0, "prompt_tokens": len(prompt) // 4, "output_tokens": 50}
        if schema is FixList:
            return FixList(fixes=[]), usage
        if schema is MeetingSummary:
            n = len(re.findall(r"^\S.*?: ", prompt.split("Transcript:", 1)[-1], re.M))
            custom = []
            if "Additional focus" in prompt:
                custom = [SummarySection(title="(dry-run) Q&A", items=[SummaryItem(title="(dry-run) sample question?", detail="(dry-run) sample answer", at="00:03")]),
                          SummarySection(title="(dry-run) Bug", items=[SummaryItem(title="(dry-run) sample bug", detail="(dry-run) steps", example="(dry-run) sample case")])]
            return MeetingSummary(topic="(dry-run) sample topic", custom_sections=custom, executive_summary=f"(dry-run) Sample summary of {n} utterances.",
                                  key_points=["(dry-run) sample point 1", "(dry-run) sample point 2"], key_decisions=["(dry-run) sample decision"],
                                  action_items=[ActionItem(task="(dry-run) sample task", assignee=None, due_date=None)]), usage
        lines = [x for x in prompt.splitlines() if re.match(r"^\[\d\d:\d\d\] ", x)]
        if lines:  # caption correction mode: return as is
            utts = []
            for x in lines:
                speaker, _, text = x[8:].partition(": ")
                utts.append(Utterance(speaker=speaker, text=text))
            return ChunkResult(utterances=utts), usage
        return TimedChunkResult(utterances=[
            TimedUtterance(speaker="Speaker 1", text="(dry-run) transcript from the first part of the audio.", start="00:03"),
            TimedUtterance(speaker="Speaker 2", text="(dry-run) a reply from the second speaker.", start="00:20"),
        ]), usage


_backend = None
_backend_key = None


def get_backend():
    """The backend for the current configuration, or None if Gemini is not configured."""
    global _backend, _backend_key
    c = cfg()
    key = (c.dry_run, c.gemini_api_key, c.gemini_model, c.gemini_fallback_model, c.gemini_timeout)
    if _backend_key != key:
        if c.dry_run:
            _backend = DryBackend()
        elif c.gemini_api_key:
            _backend = RealBackend(c.gemini_api_key, [c.gemini_model, c.gemini_fallback_model], c.gemini_min_interval, c.gemini_timeout)
        else:
            _backend = None
        _backend_key = key
    return _backend
