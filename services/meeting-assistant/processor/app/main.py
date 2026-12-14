"""Meeting Assistant API. A single uvicorn process only: the worker runs as a thread inside it."""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, db, exporter, glossary_api, llm, pdfexport, worker, whisper_local
from .config import cfg
from .db import bump, conn, meeting_dir, tx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")
STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    auth.validate_config()
    db.init()
    c = cfg()
    log.info("engine: %s | model: %s (fallback: %s, timeout %ss) | whisper fallback: %s | data: %s", c.engine_mode, c.gemini_model, c.gemini_fallback_model or "-", c.gemini_timeout, c.whisper_fallback, c.data_dir)
    if c.engine_mode == "none":
        log.warning("GEMINI_API_KEY is empty: transcription only works with captions or the Whisper fallback.")
    worker.start()
    yield
    worker.stop()


app = FastAPI(title="Meeting Assistant", lifespan=lifespan)
if cfg().cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=cfg().cors_origins, allow_methods=["*"], allow_headers=["*"], max_age=600)

AUTHED = [Depends(auth.require_auth)]
app.include_router(glossary_api.router)


@app.middleware("http")
async def static_revalidate(request: Request, call_next):
    """UI files are always revalidated (ETag), so updates are not held back by the browser cache."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# ---------------------------------------------------------------- utilities

def _get(mid: str):
    with conn() as c:
        m = c.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
    if not m:
        raise HTTPException(404, "Meeting not found")
    return m


def _glossary_stats(c, mid: str) -> dict:
    """Number of words replaced automatically from the glossary, and LLM corrections, summed from each chunk's statistics."""
    out = {"replaced": 0, "terms": 0, "llm_changed": 0}
    for r in c.execute("SELECT stats FROM chunks WHERE meeting_id=? AND stats IS NOT NULL", (mid,)).fetchall():
        try:
            st = json.loads(r["stats"])
        except ValueError:
            continue
        g = st.get("glossary") or {}
        out["replaced"] += g.get("replaced", 0)
        out["terms"] = max(out["terms"], g.get("terms", 0))
        out["llm_changed"] += (st.get("correction") or {}).get("changed", 0)
    return out


def _counts(c, mid: str) -> dict:
    out = {"total": 0, "queued": 0, "processing": 0, "done": 0, "error": 0}
    for r in c.execute("SELECT status, COUNT(*) n FROM chunks WHERE meeting_id=? GROUP BY status", (mid,)).fetchall():
        out[r["status"]] = r["n"]
        out["total"] += r["n"]
    return out


def _out(m, c, detail: bool = False) -> dict:
    d = {k: m[k] for k in ("id", "title", "source", "status", "glossary", "created_at", "updated_at", "finished_at", "duration_sec", "rev", "note")}
    d["summary"] = json.loads(m["summary"]) if m["summary"] else None
    d["chunks"] = _counts(c, m["id"])
    d["org_id"] = m["org_id"]
    d["summary_focus"] = m["summary_focus"] or ""
    o = c.execute("SELECT name FROM orgs WHERE id=?", (m["org_id"],)).fetchone() if m["org_id"] else None
    d["org_name"] = o["name"] if o else None
    if detail:
        d["glossary_stats"] = _glossary_stats(c, m["id"])
        d["chunk_list"] = [
            {"idx": r["idx"], "status": r["status"], "start_sec": r["start_sec"], "duration_sec": r["duration_sec"],
             "engine": r["engine"], "error": r["error"], "attempts": r["attempts"]}
            for r in c.execute("SELECT * FROM chunks WHERE meeting_id=? ORDER BY idx", (m["id"],)).fetchall()
        ]
    return d


async def _save_stream(request: Request, dest: Path, limit: int) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for part in request.stream():
                size += len(part)
                if size > limit:
                    raise HTTPException(413, f"File is larger than {limit // (1024 * 1024)} MB")
                await run_in_threadpool(f.write, part)
        if size == 0:
            raise HTTPException(400, "Empty body")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return size


# ---------------------------------------------------------------- public

@app.get("/api/health")
def health():
    return {"ok": True}


class LoginBody(BaseModel):
    password: str


@app.post("/api/login")
def login(body: LoginBody, request: Request, response: Response):
    if cfg().auth_disabled:
        return {"ok": True}
    ip = request.client.host if request.client else "?"
    if not cfg().app_password or not auth.check_password(body.password, ip):
        raise HTTPException(401, "Wrong password")
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(auth.COOKIE, auth.make_cookie(), max_age=auth.MAX_AGE, httponly=True, samesite="lax", secure=https)
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    if not auth.is_authed(request):
        raise HTTPException(401, "Not logged in")
    return {"ok": True}


# ---------------------------------------------------------------- authenticated

@app.get("/api/config", dependencies=AUTHED)
def config():
    c = cfg()
    return {"engine": c.engine_mode, "model": c.gemini_model, "fallback_model": c.gemini_fallback_model, "chunk_minutes": c.chunk_minutes,
            "whisper_fallback": c.whisper_fallback and whisper_local.available(), "max_upload_mb": c.max_upload_mb}


class NewMeeting(BaseModel):
    title: str = Field(default="", max_length=200)
    source: str = Field(default="tab", pattern="^(tab|upload|bot)$")
    glossary: str = Field(default="", max_length=4000)
    org_id: Optional[str] = Field(default=None, max_length=40)
    summary_focus: str = Field(default="", max_length=1500)


@app.post("/api/meetings", dependencies=AUTHED, status_code=201)
def create_meeting(body: NewMeeting):
    mid = secrets.token_hex(6)
    now = time.time()
    title = body.title.strip() or time.strftime("Meeting %d %b %Y %H:%M", time.localtime(now))
    status = "created" if body.source == "upload" else "recording"
    with conn() as c:
        if body.org_id and not c.execute("SELECT 1 FROM orgs WHERE id=?", (body.org_id,)).fetchone():
            raise HTTPException(404, "Organization not found")
        c.execute("INSERT INTO meetings(id, title, source, status, glossary, org_id, summary_focus, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                  (mid, title, body.source, status, body.glossary.strip(), body.org_id or None, body.summary_focus.strip(), now, now))
        m = c.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
        return _out(m, c, True)


@app.get("/api/meetings", dependencies=AUTHED)
def list_meetings(org_id: str = ""):
    """Empty org_id: all meetings. org_id="none": meetings without an organization."""
    with conn() as c:
        if org_id == "none":
            rows = c.execute("SELECT * FROM meetings WHERE org_id IS NULL ORDER BY created_at DESC LIMIT 500").fetchall()
        elif org_id:
            rows = c.execute("SELECT * FROM meetings WHERE org_id=? ORDER BY created_at DESC LIMIT 500", (org_id,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM meetings ORDER BY created_at DESC LIMIT 500").fetchall()
        return [_out(m, c) for m in rows]


@app.get("/api/meetings/{mid}", dependencies=AUTHED)
def get_meeting(mid: str):
    m = _get(mid)
    with conn() as c:
        return _out(m, c, True)


class Patch(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@app.patch("/api/meetings/{mid}", dependencies=AUTHED)
def patch_meeting(mid: str, body: Patch):
    _get(mid)
    with conn() as c:
        c.execute("UPDATE meetings SET title=? WHERE id=?", (body.title.strip(), mid))
        bump(c, mid)
        return _out(c.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone(), c, True)


@app.delete("/api/meetings/{mid}", dependencies=AUTHED)
def delete_meeting(mid: str):
    _get(mid)
    with conn() as c:
        c.execute("DELETE FROM meetings WHERE id=?", (mid,))
    shutil.rmtree(meeting_dir(mid), ignore_errors=True)
    return {"ok": True}


@app.get("/api/meetings/{mid}/utterances", dependencies=AUTHED)
def utterances(mid: str):
    _get(mid)
    with conn() as c:
        rows = c.execute("SELECT id, t, speaker, text, source, caption_text FROM utterances WHERE meeting_id=? ORDER BY t, id", (mid,)).fetchall()
    return [dict(r) for r in rows]


@app.put("/api/meetings/{mid}/chunks/{idx}", dependencies=AUTHED)
async def put_chunk(mid: str, idx: int, request: Request, x_start_sec: float = Header(...)):
    """Upload one chunk of the recording from the tab recorder. Idempotent: uploading the same index again replaces it."""
    if idx < 0 or x_start_sec < 0:
        raise HTTPException(400, "Invalid idx/start")
    m = await run_in_threadpool(_get, mid)
    if m["status"] != "recording":
        raise HTTPException(409, f"Meeting status is {m['status']}, it does not accept chunks")
    dest = meeting_dir(mid) / "raw" / f"chunk_{idx:03d}.audio"
    size = await _save_stream(request, dest, 300 * 1024 * 1024)

    def _db():
        with conn() as c:
            c.execute("INSERT INTO chunks(meeting_id, idx, status, raw_path, start_sec, updated_at) VALUES (?,?,?,?,?,?) "
                      "ON CONFLICT(meeting_id, idx) DO UPDATE SET status='queued', raw_path=excluded.raw_path, path=NULL, "
                      "start_sec=excluded.start_sec, duration_sec=NULL, error=NULL, attempts=0, updated_at=excluded.updated_at",
                      (mid, idx, "queued", str(dest), x_start_sec, time.time()))
            bump(c, mid)

    await run_in_threadpool(_db)
    return {"ok": True, "idx": idx, "bytes": size}


@app.put("/api/meetings/{mid}/upload", dependencies=AUTHED)
async def upload_file(mid: str, request: Request, filename: str = ""):
    """Upload one full recording file (audio or video). The server splits it every CHUNK_MINUTES."""
    m = await run_in_threadpool(_get, mid)
    if m["source"] != "upload" or m["status"] != "created":
        raise HTTPException(409, "This meeting is not waiting for a file upload")
    ext = Path(filename).suffix.lower()[:8] if filename else ""
    dest = meeting_dir(mid) / "source" / f"original{ext if ext.isalnum() or ext.startswith('.') else ''}"
    size = await _save_stream(request, dest, cfg().max_upload_mb * 1024 * 1024)

    def _db():
        with conn() as c:
            c.execute("UPDATE meetings SET source_file=?, status='splitting' WHERE id=?", (str(dest), mid))
            bump(c, mid)

    await run_in_threadpool(_db)
    return {"ok": True, "bytes": size}


class CaptionIn(BaseModel):
    t: float = Field(ge=0)
    t_end: Optional[float] = None
    speaker: str = Field(max_length=200)
    text: str = Field(max_length=5000)


class CaptionsBody(BaseModel):
    captions: list[CaptionIn] = Field(max_length=2000)


@app.post("/api/meetings/{mid}/captions", dependencies=AUTHED)
def add_captions(mid: str, body: CaptionsBody):
    """For a bot/extension that reads Meet captions. t = seconds since the start of the audio. Used for chunks that have not been processed yet."""
    _get(mid)
    with conn() as c, tx(c):
        c.executemany("INSERT INTO captions(meeting_id, t, t_end, speaker, text) VALUES (?,?,?,?,?)",
                      [(mid, x.t, x.t_end, x.speaker.strip(), x.text.strip()) for x in body.captions if x.text.strip()])
        bump(c, mid)
    return {"ok": True, "added": len(body.captions)}


@app.post("/api/meetings/{mid}/finish", dependencies=AUTHED)
def finish(mid: str):
    m = _get(mid)
    if m["status"] == "recording":
        with conn() as c:
            c.execute("UPDATE meetings SET status='finalizing', finished_at=? WHERE id=?", (time.time(), mid))
            bump(c, mid)
    return {"ok": True}


@app.post("/api/meetings/{mid}/retry", dependencies=AUTHED)
def retry(mid: str):
    """Retry the failed chunks and rebuild the summary."""
    m = _get(mid)
    if m["status"] in ("recording", "created", "splitting"):
        raise HTTPException(409, "The meeting has not finished recording")
    with conn() as c, tx(c):
        c.execute("UPDATE chunks SET status='queued', error=NULL, attempts=0, updated_at=? WHERE meeting_id=? AND status='error'", (time.time(), mid))
        c.execute("UPDATE meetings SET status='finalizing', note=NULL WHERE id=?", (mid,))
        bump(c, mid)
    return {"ok": True}


class ResummarizeIn(BaseModel):
    summary_focus: str = Field(max_length=1500)


@app.post("/api/meetings/{mid}/resummarize", dependencies=AUTHED)
def resummarize(mid: str, body: ResummarizeIn):
    """Save a new summary focus, then rebuild the summary from the existing transcript. The old summary stays if the rebuild fails."""
    m = _get(mid)
    if m["status"] not in ("done", "failed"):
        raise HTTPException(409, "Wait until the meeting has finished processing")
    with conn() as c:
        if not c.execute("SELECT 1 FROM utterances WHERE meeting_id=? LIMIT 1", (mid,)).fetchone():
            raise HTTPException(409, "There is no transcript to summarize yet")
        if c.execute("SELECT 1 FROM chunks WHERE meeting_id=? AND status IN ('queued','processing') LIMIT 1", (mid,)).fetchone():
            raise HTTPException(409, "Audio chunks are still being processed")
        c.execute("UPDATE meetings SET summary_focus=?, status='finalizing', note=NULL WHERE id=?", (body.summary_focus.strip(), mid))
        bump(c, mid)
    return {"ok": True}


def _clean_summary(sm: llm.MeetingSummary) -> dict:
    """Tidy a manual edit: strip whitespace and empty items, cap sizes."""
    def t(x, n=5000):
        return str(x or "").strip()[:n]
    out = {
        "topic": t(sm.topic, 300), "executive_summary": t(sm.executive_summary, 8000),
        "key_points": [t(x, 1000) for x in sm.key_points if t(x, 1000)][:100],
        "key_decisions": [t(x, 1000) for x in sm.key_decisions if t(x, 1000)][:100],
        "action_items": [{"task": t(a.task, 1000), "assignee": t(a.assignee, 200) or None, "due_date": t(a.due_date, 200) or None}
                         for a in sm.action_items if t(a.task, 1000)][:100],
        "custom_sections": [],
    }
    for sec in sm.custom_sections[:30]:
        if not t(sec.title, 200):
            continue
        items = [{"title": t(i.title, 500), "detail": t(i.detail, 5000), "example": t(i.example, 5000) or None, "at": t(i.at, 20) or None}
                 for i in sec.items if t(i.title, 500)][:300]
        out["custom_sections"].append({"title": t(sec.title, 200), "items": items})
    return out


@app.put("/api/meetings/{mid}/summary", dependencies=AUTHED)
def edit_summary(mid: str, body: llm.MeetingSummary):
    """Save a manually edited summary. Marked with edited_at; rebuilding with AI overwrites it."""
    m = _get(mid)
    if m["status"] not in ("done", "failed"):
        raise HTTPException(409, "Wait until the meeting has finished processing")
    new = _clean_summary(body)
    if not new["executive_summary"] and not new["key_points"] and not new["custom_sections"]:
        raise HTTPException(422, "The summary must not be empty")
    new["edited_at"] = time.time()
    with conn() as c:
        c.execute("UPDATE meetings SET summary=? WHERE id=?", (json.dumps(new, ensure_ascii=False), mid))
        bump(c, mid)
    return {"ok": True, "summary": new}


@app.get("/api/meetings/{mid}/export.md", dependencies=AUTHED)
def export_md(mid: str):
    m = _get(mid)
    with conn() as c:
        u = [dict(r) for r in c.execute("SELECT t, speaker, text FROM utterances WHERE meeting_id=? ORDER BY t, id", (mid,)).fetchall()]
    return PlainTextResponse(exporter.to_markdown(m, u), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{mid}.md"'})


@app.get("/api/meetings/{mid}/export.pdf", dependencies=AUTHED)
def export_pdf(mid: str):
    m = _get(mid)
    with conn() as c:
        u = [dict(r) for r in c.execute("SELECT t, speaker, text, source, caption_text FROM utterances WHERE meeting_id=? ORDER BY t, id", (mid,)).fetchall()]
        models = [r["model"] for r in c.execute("SELECT DISTINCT model FROM usage WHERE meeting_id=? AND kind='chunk' AND model IS NOT NULL", (mid,)).fetchall()]
        engines = [r["engine"] for r in c.execute("SELECT DISTINCT engine FROM chunks WHERE meeting_id=? AND engine IS NOT NULL AND engine!='silent'", (mid,)).fetchall()]
    names = {"whisper": f"Whisper {cfg().whisper_model}", "caption": "Meet captions"}
    corr: list[str] = []
    with conn() as c:
        for r in c.execute("SELECT stats FROM chunks WHERE meeting_id=? AND stats IS NOT NULL", (mid,)).fetchall():
            try:
                corr += [f"correction {x}" for x in (json.loads(r["stats"]).get("correction") or {}).get("models", []) if f"correction {x}" not in corr]
            except ValueError:
                pass
    with conn() as c:
        gs = _glossary_stats(c, mid)
        org = c.execute("SELECT name FROM orgs WHERE id=?", (m["org_id"],)).fetchone() if m["org_id"] else None
    extra = {"models": models + [names[e] for e in engines if e in names] + corr,
             "org": org["name"] if org else None, "glossary_replaced": gs["replaced"]}
    pdf = pdfexport.build_pdf(m, u, extra)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{mid}.pdf"'})


@app.get("/api/meetings/{mid}/export.txt", dependencies=AUTHED)
def export_txt(mid: str):
    _get(mid)
    with conn() as c:
        u = [dict(r) for r in c.execute("SELECT t, speaker, text FROM utterances WHERE meeting_id=? ORDER BY t, id", (mid,)).fetchall()]
    return PlainTextResponse(exporter.to_text(u), media_type="text/plain; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{mid}.txt"'})


def _rev(mid: str) -> Optional[int]:
    with conn() as c:
        r = c.execute("SELECT rev FROM meetings WHERE id=?", (mid,)).fetchone()
    return r["rev"] if r else None


@app.get("/api/meetings/{mid}/events", dependencies=AUTHED)
async def events(mid: str, request: Request):
    """SSE: send 'update' whenever the meeting changes. The client then fetches the latest data."""
    async def gen():
        last, idle = None, 0
        while not await request.is_disconnected():
            rev = await run_in_threadpool(_rev, mid)
            if rev is None:
                yield "event: gone\ndata: {}\n\n"
                return
            if rev != last:
                last, idle = rev, 0
                yield f"event: update\ndata: {json.dumps({'rev': rev})}\n\n"
            else:
                idle += 1
                if idle % 15 == 0:
                    yield ": ping\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# The static UI is mounted last so it does not shadow the /api routes
if STATIC.is_dir():
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
