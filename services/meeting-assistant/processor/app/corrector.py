"""Selective LLM correction of ASR (Whisper) output.

Principle: the LLM may only fix words that are almost certainly misheard, and only returns the
utterances it changed. Every change is validated (similarity, length, numbers). Accepted changes
are stored together with the original text, so the PDF/UI can show the wrong word struck through and its correction.
Providers: Gemini (primary/fallback model chain) and a local model through Ollama.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from . import llm, textdiff
from .config import cfg

log = logging.getLogger("corrector")

# A provider that just failed is skipped for a while, so a Gemini that is down does not waste minutes on every batch.
COOLDOWN_S = 600
_cool: dict[str, float] = {}


def reset_cooldowns() -> None:
    _cool.clear()

RULES = """You are an editor of automatic speech recognition (ASR, Whisper) output from a meeting, which may mix languages. The text contains mishearings.
Task: fix ONLY words that are almost certainly misheard, based on the context of the sentence{audio_hint}.
Kinds of errors to fix: misspellings or words wrongly split or merged, words from another language written the way they sound in the main language (for example "conserve" instead of "concern"), wrong names of people or products, and clearly wrong capitalization or punctuation.
Keep the language that was spoken. Do not translate.
Rules:
1. Do not paraphrase, do not summarize, do not add or delete sentences, do not reorder sentences. Keep the spoken style.
2. When in doubt, leave it as it is. Do not invent content that is not in the text{audio_hint2}. Do not change numbers.
3. Return ONLY the utterances you changed, with the id and the full corrected text. Do not return utterances that are already correct.
4. Return JSON: {{"fixes": [{{"id": 0, "corrected": "..."}}]}}. If nothing needs to change: {{"fixes": []}}."""


def build_prompt(batch: list[dict], glossary: str, use_audio: bool) -> str:
    p = RULES.format(audio_hint=" and the accompanying audio recording" if use_audio else "",
                     audio_hint2=" or the audio" if use_audio else "")
    g = (glossary or "").strip()
    if g:
        p += f"\n\nImportant terms, names and abbreviations for this meeting (use these spellings when they match what is heard):\n{g[:2000]}"
    p += "\n\nUtterances (format: [id] text):\n" + "\n".join(f"[{u['_id']}] {u['text']}" for u in batch)
    return p


# ---------------------------------------------------------------- validation

def _digits(s: str) -> list[str]:
    return sorted(re.findall(r"\d+", s))


def accept(original: str, corrected: str, min_sim: float = 0.55) -> tuple[bool, str]:
    """Reject corrections that stray far from the original: that is paraphrase or invention, not a fix for a mishearing."""
    c = corrected.strip()
    if not c:
        return False, "empty"
    if textdiff.words(original) == textdiff.words(c):
        return False, "same"
    if _digits(original) != _digits(c):
        return False, "numbers changed"
    wr = len(textdiff.words(c)) / max(1, len(textdiff.words(original)))
    if not 0.6 <= wr <= 1.6:
        return False, f"length changed ({wr:.2f}x)"
    sim = difflib.SequenceMatcher(None, original.lower(), c.lower()).ratio()
    if sim < min_sim:
        return False, f"too different ({sim:.2f})"
    # Word-level fixes only: small models often delete clauses or add invented sentences.
    ops = textdiff.word_diff(original, c)
    if sum(len(o) for t, o, _ in ops if t == "delete") > 1 or sum(len(n) for t, _, n in ops if t == "insert") > 1:
        return False, "content removed/added"
    if any(t == "replace" and (len(o) > 4 or len(n) > 4) for t, o, n in ops):
        return False, "replacement too long"
    return True, "ok"


# ---------------------------------------------------------------- providers

class GeminiProvider:
    name = "gemini"
    max_chars = 20000  # Gemini has a large context: one request per chunk, which saves daily quota

    def available(self) -> bool:
        return llm.get_backend() is not None

    def fixes(self, prompt: str, audio: Optional[Path]) -> tuple[llm.FixList, dict]:
        backend = llm.get_backend()
        if backend is None:
            raise llm.GeminiUnavailable("Gemini is not configured")
        parsed, usage = backend.generate(prompt, audio, llm.FixList)
        return parsed, {"provider": "gemini", "model": usage.get("model"), "prompt_tokens": usage.get("prompt_tokens"),
                        "output_tokens": usage.get("output_tokens"), "latency_s": usage.get("latency_s")}


class OllamaProvider:
    """Local model through Ollama (e.g. llama3.1:8b, mistral:7b). Text only, no audio."""
    name = "local"
    max_chars = 3500  # a 7B model stays accurate only on short input

    def __init__(self, url: str, model: str, timeout: float):
        self.url, self.model, self.timeout = url.rstrip("/"), model, timeout

    def available(self) -> bool:
        if not self.model:
            return False
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags", timeout=3) as r:
                names = [m["name"] for m in json.load(r).get("models", [])]
            return any(n == self.model or n.split(":")[0] == self.model for n in names)
        except Exception:  # noqa: BLE001
            return False

    def fixes(self, prompt: str, audio: Optional[Path]) -> tuple[llm.FixList, dict]:
        body = json.dumps({
            "model": self.model, "stream": False, "format": llm.FixList.model_json_schema(),
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0, "num_ctx": 8192},
        }).encode()
        t0 = time.time()
        req = urllib.request.Request(f"{self.url}/api/chat", body, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise RuntimeError(f"Ollama did not respond: {e}") from e
        try:
            parsed = llm.FixList.model_validate_json(data["message"]["content"])
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"invalid output from the local model: {str(e)[:100]}") from e
        return parsed, {"provider": "local", "model": self.model, "prompt_tokens": data.get("prompt_eval_count"),
                        "output_tokens": data.get("eval_count"), "latency_s": round(time.time() - t0, 2)}


def providers_from_config() -> list:
    c = cfg()
    out = []
    for name in [x.strip() for x in c.correction_providers.split(",") if x.strip()]:
        if name == "gemini":
            out.append(GeminiProvider())
        elif name == "local" and c.local_llm_model:
            out.append(OllamaProvider(c.local_llm_url, c.local_llm_model, c.local_llm_timeout))
    return out


# ---------------------------------------------------------------- core

def batches(utts: list[dict], max_chars: int = 3500) -> list[list[dict]]:
    out, cur, size = [], [], 0
    for u in utts:
        if cur and size + len(u["text"]) > max_chars:
            out.append(cur)
            cur, size = [], 0
        cur.append(u)
        size += len(u["text"])
    if cur:
        out.append(cur)
    return out


def correct(utts: list[dict], glossary: str = "", providers: Optional[list] = None, audio: Optional[Path] = None,
            use_audio: bool = False, min_sim: float = 0.55) -> tuple[list[dict], dict]:
    """Return (corrected utterances, statistics). Changed utterances keep the original text in 'caption_text'.
    Never raises: if every provider fails, the utterances are returned as they were and the statistics record the errors."""
    providers = providers if providers is not None else providers_from_config()
    stats = {"utterances": len(utts), "changed": 0, "words_changed": 0, "rejected": {}, "failed_batches": 0,
             "providers": {}, "models": [], "prompt_tokens": 0, "output_tokens": 0, "latency_s": 0.0, "errors": []}
    out = [dict(u, _id=i) for i, u in enumerate(utts)]
    if not out:
        return utts, stats
    if not providers:
        stats["errors"].append("no correction provider available")
        stats["failed_batches"] = 1
        return utts, stats
    # audio mode sends the whole audio: a single request only
    groups = [out] if use_audio else batches(out, getattr(providers[0], "max_chars", 3500))
    for batch in groups:
        done = False
        for prov in providers:
            if time.time() < _cool.get(prov.name, 0):
                continue
            try:
                parsed, meta = prov.fixes(build_prompt(batch, glossary, use_audio and prov.name == "gemini"),
                                          audio if (use_audio and prov.name == "gemini") else None)
            except Exception as e:  # noqa: BLE001  llm.GeminiUnavailable, RuntimeError, etc.
                stats["errors"].append(f"{prov.name}: {str(e)[:120]}")
                log.warning("correction failed (%s): %s; skipped for %s seconds", prov.name, e, COOLDOWN_S)
                _cool[prov.name] = time.time() + COOLDOWN_S
                continue
            stats["providers"][meta["provider"]] = stats["providers"].get(meta["provider"], 0) + 1
            if meta["model"] not in stats["models"]:
                stats["models"].append(meta["model"])
            stats["prompt_tokens"] += meta.get("prompt_tokens") or 0
            stats["output_tokens"] += meta.get("output_tokens") or 0
            stats["latency_s"] = round(stats["latency_s"] + (meta.get("latency_s") or 0), 2)
            by_id = {u["_id"]: u for u in batch}
            for fx in parsed.fixes:
                u = by_id.get(fx.id)
                if not u:
                    stats["rejected"]["unknown id"] = stats["rejected"].get("unknown id", 0) + 1
                    continue
                ok, why = accept(u["text"], fx.corrected, min_sim)
                if not ok:
                    if why != "same":
                        stats["rejected"][why.split(" (")[0]] = stats["rejected"].get(why.split(" (")[0], 0) + 1
                    continue
                stats["words_changed"] += textdiff.changed_words(u["text"], fx.corrected.strip())
                u["caption_text"] = u.get("caption_text") or u["text"]
                u["text"] = fx.corrected.strip()
                stats["changed"] += 1
            done = True
            break
        if not done:
            stats["failed_batches"] += 1
    for u in out:
        u.pop("_id", None)
    return out, stats
