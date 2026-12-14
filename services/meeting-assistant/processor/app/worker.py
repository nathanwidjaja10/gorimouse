"""A single sequential worker thread. The queue lives in SQLite, so it survives restarts."""
from __future__ import annotations

import logging
import threading
import time

from . import pipeline
from .config import cfg
from .db import bump, conn

log = logging.getLogger("worker")
_stop = threading.Event()
_thread: threading.Thread | None = None


def _close_stale() -> None:
    """Recordings whose client vanished (tab closed) are processed automatically after a few minutes without activity."""
    limit = time.time() - cfg().stale_minutes * 60
    with conn() as c:
        for r in c.execute("SELECT id FROM meetings WHERE status='recording' AND updated_at<?", (limit,)).fetchall():
            c.execute("UPDATE meetings SET status='finalizing', finished_at=?, note=? WHERE id=?",
                      (time.time(), "Recording was interrupted, processed automatically.", r["id"]))
            bump(c, r["id"])


def step() -> bool:
    """Do one job. True if something was done."""
    with conn() as c:
        m = c.execute("SELECT id FROM meetings WHERE status='splitting' ORDER BY created_at LIMIT 1").fetchone()
        if m:
            mid = m["id"]
            kind = "split"
        else:
            ch = c.execute("SELECT c.meeting_id, c.idx FROM chunks c JOIN meetings m ON m.id=c.meeting_id "
                           "WHERE c.status='queued' ORDER BY m.created_at, c.idx LIMIT 1").fetchone()
            if ch:
                mid, kind = (ch["meeting_id"], ch["idx"]), "chunk"
            else:
                m = c.execute("SELECT id FROM meetings WHERE status='finalizing' AND NOT EXISTS "
                              "(SELECT 1 FROM chunks WHERE meeting_id=meetings.id AND status IN ('queued','processing')) "
                              "ORDER BY created_at LIMIT 1").fetchone()
                if not m:
                    return False
                mid, kind = m["id"], "summary"
    if kind == "split":
        pipeline.split_meeting(mid)
    elif kind == "chunk":
        pipeline.process_chunk(*mid)
    else:
        pipeline.summarize(mid)
    return True


def _loop() -> None:
    last_stale = 0.0
    while not _stop.is_set():
        try:
            if time.time() - last_stale > 60:
                _close_stale()
                last_stale = time.time()
            if not step():
                _stop.wait(1.0)
        except Exception:  # noqa: BLE001
            log.exception("worker error")
            _stop.wait(3.0)


def start() -> None:
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="worker", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    if _thread:
        _thread.join(timeout=5)
