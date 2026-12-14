"""Local transcription fallback (faster-whisper, CPU int8). Only used when Gemini cannot be used and there are no captions."""
from __future__ import annotations

import logging
import tempfile
import threading
import wave
from pathlib import Path

from . import audio
from .config import cfg

log = logging.getLogger("whisper")
_model = None
_lock = threading.Lock()


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        import numpy  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _load():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel

            c = cfg()
            log.info("loading Whisper model %s (int8, %s thread)", c.whisper_model, c.whisper_threads)
            _model = WhisperModel(c.whisper_model, device="cpu", compute_type="int8", cpu_threads=c.whisper_threads,
                                  download_root=c.whisper_model_dir)
        return _model


def _load_wav(path: Path):
    import numpy as np

    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_segments(mp3: Path, start_sec: float, glossary: str) -> list[dict]:
    """Whisper segments as they come (short), with the speaker 'Speaker' (Whisper does not separate voices)."""
    if not available():
        raise RuntimeError("faster-whisper is not installed (install requirements-whisper.txt, or build the Docker image with WITH_WHISPER=1)")
    c = cfg()
    model = _load()
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "a.wav"
        audio.to_wav16k(mp3, wav)
        samples = _load_wav(wav)
    segs, _info = model.transcribe(
        samples,
        language=c.whisper_language or None,
        multilingual=c.whisper_multilingual,
        beam_size=max(1, c.whisper_beam),
        vad_filter=True,
        condition_on_previous_text=False,
        initial_prompt=(glossary or "").strip()[:500] or None,
    )
    return [{"t": start_sec + s.start, "end": start_sec + s.end, "speaker": "Speaker", "text": s.text.strip(),
             "source": "whisper", "caption_text": None} for s in segs if s.text.strip()]


def merge_segments(units: list[dict]) -> list[dict]:
    """Merge nearby segments into paragraphs. The original (pre-correction) text is merged too when something was corrected."""
    out: list[dict] = []
    cur = None
    for u in units:
        if cur and u["t"] - cur["_end"] <= 2.0 and len(cur["text"]) < 400:
            cur["text"] += " " + u["text"]
            cur["_orig"] += " " + (u.get("caption_text") or u["text"])
            cur["_changed"] = cur["_changed"] or bool(u.get("caption_text"))
            cur["_end"] = u.get("end", u["t"])
        else:
            cur = {"t": u["t"], "speaker": u["speaker"], "text": u["text"], "source": u["source"], "_end": u.get("end", u["t"]),
                   "_orig": u.get("caption_text") or u["text"], "_changed": bool(u.get("caption_text"))}
            out.append(cur)
    for u in out:
        u["caption_text"] = u["_orig"] if u["_changed"] else None
        for k in ("_end", "_orig", "_changed"):
            u.pop(k)
    return out


def transcribe(mp3: Path, start_sec: float, glossary: str) -> list[dict]:
    return merge_segments(transcribe_segments(mp3, start_sec, glossary))
