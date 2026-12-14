"""Processing flow: audio chunk -> transcript, then the final summary."""
from __future__ import annotations

import difflib
import json
import logging
import re
import shutil
import time
from pathlib import Path

from . import audio, corrector, glossary, llm, prompts, whisper_local
from .config import cfg
from .db import bump, conn, meeting_dir, tx

log = logging.getLogger("pipeline")


# ---------------------------------------------------------------- validation

def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", text.lower())).strip()


def ratio(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if not na and not nb:
        return 1.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def validate(captions: list[dict], got: list[llm.Utterance], min_sim: float) -> tuple[list[dict], dict]:
    """The Gemini result must have the same shape as the captions and must not stray too far. Otherwise the captions are used."""
    stats = {"accepted": 0, "rejected": 0, "structure_mismatch": False, "mean_similarity": None}
    same = len(got) == len(captions) and all(norm(g.speaker) == norm(c["speaker"]) for g, c in zip(got, captions))
    if not same:
        stats["structure_mismatch"] = True
        return [{"t": c["t"], "speaker": c["speaker"], "text": c["text"], "source": "caption", "caption_text": None} for c in captions], stats
    final, sims = [], []
    for c, g in zip(captions, got):
        r = ratio(c["text"], g.text)
        sims.append(r)
        if r >= min_sim:
            stats["accepted"] += 1
            final.append({"t": c["t"], "speaker": c["speaker"], "text": g.text, "source": "gemini",
                          "caption_text": c["text"] if g.text != c["text"] else None})
        else:
            stats["rejected"] += 1
            final.append({"t": c["t"], "speaker": c["speaker"], "text": c["text"], "source": "caption", "caption_text": None})
    stats["mean_similarity"] = round(sum(sims) / len(sims), 3) if sims else None
    return final, stats


def parse_mmss(s: str | None) -> float | None:
    if not s:
        return None
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?\s*", s)
    if not m:
        return None
    h, mi, se = (int(m.group(1) or 0), int(m.group(2)), int(m.group(3)))
    return h * 3600 + mi * 60 + se


# ---------------------------------------------------------------- chunks

def _usage(c, mid: str, kind: str, idx: int | None, u: dict) -> None:
    c.execute("INSERT INTO usage(meeting_id, kind, chunk_idx, model, prompt_tokens, output_tokens, latency_s, created_at) VALUES (?,?,?,?,?,?,?,?)",
              (mid, kind, idx, u.get("model"), u.get("prompt_tokens"), u.get("output_tokens"), u.get("latency_s"), time.time()))


def _prev_context(mid: str, idx: int) -> tuple[list[str], list[dict]]:
    with conn() as c:
        rows = c.execute("SELECT speaker, text FROM utterances WHERE meeting_id=? AND chunk_idx<? ORDER BY chunk_idx, t, id", (mid, idx)).fetchall()
    speakers: list[str] = []
    for r in rows:
        if r["speaker"] not in speakers:
            speakers.append(r["speaker"])
    return speakers[:12], [dict(r) for r in rows[-3:]]


def _transcribe(m, ch, mp3: Path, dur: float, caps: list[dict]) -> tuple[list[dict], str, dict]:
    backend = llm.get_backend()
    reason = None
    g = glossary.resolve(m)

    def gl(utts: list[dict], stats: dict) -> list[dict]:
        """Replace glossary aliases flagged auto, then record the count in the chunk statistics."""
        utts, n = glossary.apply_rules(utts, g.rules)
        if g.n_terms:
            stats["glossary"] = {"org": g.org_name, "terms": g.n_terms, "replaced": n, "dropped": g.dropped}
        return utts
    if backend:
        try:
            if caps:
                prompt = prompts.correct_prompt(caps, ch["start_sec"], g.llm_text)
                parsed, usage = backend.generate(prompt, mp3, llm.ChunkResult)
                with conn() as c:
                    _usage(c, m["id"], "chunk", ch["idx"], usage)
                final, stats = validate(caps, parsed.utterances, cfg().min_similarity)
                stats["captions"] = len(caps)
                return gl(final, stats), "gemini", stats
            speakers, tail = _prev_context(m["id"], ch["idx"])
            prompt = prompts.audio_prompt(g.llm_text, speakers, tail)
            parsed, usage = backend.generate(prompt, mp3, llm.TimedChunkResult)
            with conn() as c:
                _usage(c, m["id"], "chunk", ch["idx"], usage)
            final = []
            for u in parsed.utterances:
                text = u.text.strip()
                if not text:
                    continue
                off = parse_mmss(u.start)
                off = min(max(off, 0.0), dur) if off is not None else 0.0
                final.append({"t": ch["start_sec"] + off, "speaker": u.speaker.strip() or "Speaker", "text": text,
                              "source": "gemini", "caption_text": None})
            st = {"captions": 0, "utterances": len(final)}
            return gl(final, st), "gemini", st
        except llm.GeminiUnavailable as e:
            reason = str(e)
            log.warning("Gemini unavailable for chunk %s: %s", ch["idx"], reason)
    else:
        reason = "Gemini is not configured"

    if caps:  # uncorrected captions are better than nothing
        final = [{"t": c["t"], "speaker": c["speaker"], "text": c["text"], "source": "caption", "caption_text": None} for c in caps]
        st = {"fallback_reason": reason, "captions": len(caps)}
        return gl(final, st), "caption", st
    if cfg().whisper_fallback:
        units = whisper_local.transcribe_segments(mp3, ch["start_sec"], g.whisper_text)
        stats = {"fallback_reason": reason, "segments": len(units)}
        units = gl(units, stats)  # aliases first (no LLM), then LLM correction on the rest
        if cfg().whisper_correction and units:
            units, cst = corrector.correct(units, g.llm_text, audio=mp3, use_audio=cfg().correction_use_audio)
            stats["correction"] = {k: cst[k] for k in ("changed", "words_changed", "rejected", "failed_batches", "providers", "models",
                                                       "prompt_tokens", "output_tokens", "errors")}
        final = whisper_local.merge_segments(units)
        stats["utterances"] = len(final)
        return final, "whisper", stats
    raise RuntimeError(f"{reason}; Whisper fallback is disabled")


def process_chunk(mid: str, idx: int) -> None:
    with conn() as c:
        c.execute("UPDATE chunks SET status='processing', attempts=attempts+1, error=NULL, updated_at=? WHERE meeting_id=? AND idx=?", (time.time(), mid, idx))
        bump(c, mid)
        m = c.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
        ch = c.execute("SELECT * FROM chunks WHERE meeting_id=? AND idx=?", (mid, idx)).fetchone()
    if not m or not ch:
        return
    try:
        _run_chunk(m, ch)
    except Exception as e:  # noqa: BLE001
        log.exception("chunk %s/%s failed", mid, idx)
        with conn() as c:
            c.execute("UPDATE chunks SET status='error', error=?, updated_at=? WHERE meeting_id=? AND idx=?", (str(e)[:500], time.time(), mid, idx))
            bump(c, mid)


def _run_chunk(m, ch) -> None:
    mid, idx = m["id"], ch["idx"]
    mp3 = Path(ch["path"]) if ch["path"] else None
    if not mp3 or not mp3.exists():
        raw = Path(ch["raw_path"])
        mp3 = meeting_dir(mid) / "chunks" / f"chunk_{idx:03d}.mp3"
        audio.to_mp3(raw, mp3)
        dur = audio.probe_duration(mp3)
        with conn() as c:
            c.execute("UPDATE chunks SET path=?, duration_sec=? WHERE meeting_id=? AND idx=?", (str(mp3), dur, mid, idx))
            c.execute("UPDATE meetings SET duration_sec=MAX(duration_sec, ?) WHERE id=?", (ch["start_sec"] + dur, mid))
        raw.unlink(missing_ok=True)
    else:
        dur = ch["duration_sec"] or audio.probe_duration(mp3)

    vol = audio.max_volume_db(mp3)
    if vol is not None and vol < cfg().silence_db:
        _store(mid, idx, [], "silent", {"max_volume_db": vol})
        return

    with conn() as c:
        # The caption window continues from the end of the previous chunk: no gap and no duplicate at the chunk boundary.
        prev = c.execute("SELECT start_sec, duration_sec FROM chunks WHERE meeting_id=? AND idx=? AND duration_sec IS NOT NULL", (mid, idx - 1)).fetchone()
        w_start = (prev["start_sec"] + prev["duration_sec"]) if prev else (0.0 if idx == 0 else ch["start_sec"])
        caps = [dict(r) for r in c.execute("SELECT t, speaker, text FROM captions WHERE meeting_id=? AND t>=? AND t<? ORDER BY t, id",
                                           (mid, w_start, ch["start_sec"] + dur)).fetchall()]
    utts, engine, stats = _transcribe(m, ch, mp3, dur, caps)
    if vol is not None:
        stats["max_volume_db"] = vol
    _store(mid, idx, utts, engine, stats)


def _store(mid: str, idx: int, utts: list[dict], engine: str, stats: dict) -> None:
    with conn() as c:
        if not c.execute("SELECT 1 FROM meetings WHERE id=?", (mid,)).fetchone():
            return  # the meeting was deleted while it was being processed
        with tx(c):
            c.execute("DELETE FROM utterances WHERE meeting_id=? AND chunk_idx=?", (mid, idx))
            c.executemany("INSERT INTO utterances(meeting_id, chunk_idx, t, speaker, text, source, caption_text) VALUES (?,?,?,?,?,?,?)",
                          [(mid, idx, u["t"], u["speaker"], u["text"], u["source"], u.get("caption_text")) for u in utts])
            c.execute("UPDATE chunks SET status='done', engine=?, stats=?, error=NULL, updated_at=? WHERE meeting_id=? AND idx=?",
                      (engine, json.dumps(stats, ensure_ascii=False), time.time(), mid, idx))
            bump(c, mid)


# ---------------------------------------------------------------- splitting an uploaded file

def split_meeting(mid: str) -> None:
    try:
        with conn() as c:
            m = c.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
        if not m or not m["source_file"]:
            raise RuntimeError("source file is missing")
        paths = audio.split_to_mp3(Path(m["source_file"]), meeting_dir(mid) / "chunks", cfg().chunk_minutes * 60)
        if not paths:
            raise RuntimeError("no audio in that file")
        rows, start = [], 0.0
        for i, p in enumerate(paths):
            d = audio.probe_duration(p)
            rows.append((mid, i, "queued", str(p), start, d, time.time()))
            start += d
        with conn() as c, tx(c):
            c.execute("DELETE FROM chunks WHERE meeting_id=?", (mid,))
            c.executemany("INSERT INTO chunks(meeting_id, idx, status, path, start_sec, duration_sec, updated_at) VALUES (?,?,?,?,?,?,?)", rows)
            c.execute("UPDATE meetings SET status='finalizing', duration_sec=?, finished_at=? WHERE id=?", (start, time.time(), mid))
            bump(c, mid)
    except Exception as e:  # noqa: BLE001
        log.exception("splitting file %s failed", mid)
        note = "The file could not be read as audio or video. Try another format (mp3, m4a, wav, mp4)." if "Invalid data" in str(e) else f"Failed to process the file: {str(e)[:300]}"
        with conn() as c:
            c.execute("UPDATE meetings SET status='failed', note=? WHERE id=?", (note, mid))
            bump(c, mid)


# ---------------------------------------------------------------- summary

def fmt_time(sec: float) -> str:
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60:02d}:{rem % 60:02d}"


def transcript_text(utts: list) -> str:
    return "\n".join(f"[{fmt_time(u['t'])}] {u['speaker']}: {u['text']}" for u in utts)


def _finish(mid: str, status: str, note: str | None, summary: dict | None = None, keep_summary: bool = False) -> None:
    with conn() as c:
        bad = c.execute("SELECT COUNT(*) FROM chunks WHERE meeting_id=? AND status='error'", (mid,)).fetchone()[0]
        parts = [p for p in (note, f"{bad} audio chunk(s) failed to process." if bad else None) if p]
        if keep_summary:
            c.execute("UPDATE meetings SET status=?, note=? WHERE id=?", (status, " ".join(parts) or None, mid))
        else:
            c.execute("UPDATE meetings SET status=?, note=?, summary=? WHERE id=?",
                      (status, " ".join(parts) or None, json.dumps(summary, ensure_ascii=False) if summary else None, mid))
        bump(c, mid)
    if status == "done" and cfg().delete_audio_after_done:
        d = meeting_dir(mid)
        for sub in ("chunks", "raw", "source"):
            shutil.rmtree(d / sub, ignore_errors=True)


def summarize(mid: str) -> None:
    with conn() as c:
        c.execute("UPDATE meetings SET status='summarizing' WHERE id=?", (mid,))
        bump(c, mid)
        m = c.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
        utts = [dict(r) for r in c.execute("SELECT t, speaker, text FROM utterances WHERE meeting_id=? ORDER BY t, id", (mid,)).fetchall()]
    if not m:
        return
    if not utts:
        _finish(mid, "done", "No speech was detected.", None)
        return
    backend = llm.get_backend()
    if not backend:
        _finish(mid, "failed", "Summary was not created: GEMINI_API_KEY is not set. The transcript is still available.", keep_summary=True)
        return
    try:
        parsed, usage = backend.generate(prompts.summary_prompt(m["title"], glossary.resolve(m).llm_text, transcript_text(utts), m["summary_focus"] or ""), None, llm.MeetingSummary)
        with conn() as c:
            _usage(c, mid, "summary", None, usage)
        _finish(mid, "done", None, parsed.model_dump())
    except llm.GeminiUnavailable as e:
        log.warning("summary %s failed: %s", mid, e)
        _finish(mid, "failed", f"Summary failed: {e}. The transcript is still available, try again later.", keep_summary=True)
    except Exception as e:  # noqa: BLE001
        log.exception("summary %s error", mid)
        _finish(mid, "failed", f"Summary error: {str(e)[:200]}", keep_summary=True)
