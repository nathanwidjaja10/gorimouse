"""Full-flow tests with DRY_RUN (no network). Needs ffmpeg."""
import subprocess
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("APP_PASSWORD", "secret123")
    monkeypatch.setenv("API_TOKEN", "tok-abc")
    monkeypatch.setenv("CHUNK_MINUTES", "0.1")  # 6 seconds so an uploaded file gets split
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from app import config, llm
    config.cfg.cache_clear()
    llm._backend_key = None
    from app.main import app
    with TestClient(app) as c:
        yield c
    config.cfg.cache_clear()


def tone(path, secs=5, codec=("-c:a", "libopus")):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={secs}", *codec, str(path)], check=True)
    return path.read_bytes()


def wait(client, mid, want, timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        m = client.get(f"/api/meetings/{mid}").json()
        if m["status"] in want:
            return m
        time.sleep(0.4)
    raise AssertionError(f"timeout, last status: {m['status']} {m.get('note')} {m['chunks']}")


def login(client):
    assert client.post("/api/login", json={"password": "secret123"}).status_code == 200


def test_auth(client):
    assert client.get("/api/meetings").status_code == 401
    assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert client.get("/api/meetings", headers={"Authorization": "Bearer tok-abc"}).status_code == 200
    assert client.get("/api/meetings", headers={"Authorization": "Bearer wrong"}).status_code == 401
    login(client)
    assert client.get("/api/me").status_code == 200
    assert client.get("/api/health").json() == {"ok": True}


def test_tab_recording_flow(client, tmp_path):
    login(client)
    m = client.post("/api/meetings", json={"title": "Sprint planning", "source": "tab", "glossary": "sprint, staging"}).json()
    mid = m["id"]
    assert m["status"] == "recording"
    blob = tone(tmp_path / "a.webm")
    for i in range(2):
        r = client.put(f"/api/meetings/{mid}/chunks/{i}", content=blob, headers={"X-Start-Sec": str(i * 600)})
        assert r.status_code == 200, r.text
    # uploading the same index again must be idempotent
    assert client.put(f"/api/meetings/{mid}/chunks/1", content=blob, headers={"X-Start-Sec": "600"}).status_code == 200
    assert client.post(f"/api/meetings/{mid}/finish").status_code == 200
    m = wait(client, mid, {"done", "failed"})
    assert m["status"] == "done", m
    assert m["chunks"]["done"] == 2 and m["chunks"]["total"] == 2
    assert m["summary"]["executive_summary"].startswith("(dry-run)")
    u = client.get(f"/api/meetings/{mid}/utterances").json()
    assert len(u) == 4 and u[0]["speaker"] == "Speaker 1"
    assert u[2]["t"] >= 600  # the second chunk is shifted to meeting time
    assert "## Summary" in client.get(f"/api/meetings/{mid}/export.md").text
    assert "[10:03]" in client.get(f"/api/meetings/{mid}/export.txt").text
    # once finished, no more chunks are accepted
    assert client.put(f"/api/meetings/{mid}/chunks/2", content=blob, headers={"X-Start-Sec": "1200"}).status_code == 409


def test_upload_is_split(client, tmp_path):
    login(client)
    mid = client.post("/api/meetings", json={"title": "Upload", "source": "upload"}).json()["id"]
    data = tone(tmp_path / "long.mp3", secs=20, codec=("-c:a", "libmp3lame"))
    r = client.put(f"/api/meetings/{mid}/upload?filename=meeting.mp3", content=data)
    assert r.status_code == 200, r.text
    m = wait(client, mid, {"done", "failed"})
    assert m["status"] == "done", m
    assert m["chunks"]["total"] >= 3  # 20 seconds / 6 seconds
    assert abs(m["duration_sec"] - 20) < 1.5


def test_captions_are_validated(client, tmp_path):
    login(client)
    mid = client.post("/api/meetings", json={"title": "Caption", "source": "bot"}).json()["id"]
    caps = [{"t": 1, "speaker": "Alice", "text": "we need the deadline tomorrow"}, {"t": 4, "speaker": "Bob", "text": "okay, ready"}]
    assert client.post(f"/api/meetings/{mid}/captions", json={"captions": caps}).status_code == 200
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid, {"done", "failed"})
    assert m["status"] == "done"
    u = client.get(f"/api/meetings/{mid}/utterances").json()
    assert [x["speaker"] for x in u] == ["Alice", "Bob"]  # names from the captions are kept


def test_silent_chunk_skips_model(client, tmp_path):
    login(client)
    mid = client.post("/api/meetings", json={"title": "Silent"}).json()["id"]
    p = tmp_path / "s.webm"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "4", "-c:a", "libopus", str(p)], check=True)
    client.put(f"/api/meetings/{mid}/chunks/0", content=p.read_bytes(), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid, {"done", "failed"})
    assert m["status"] == "done" and "No speech" in (m["note"] or "")
    assert m["chunk_list"][0]["engine"] == "silent"


def test_sse_and_delete(client, tmp_path):
    login(client)
    mid = client.post("/api/meetings", json={"title": "x"}).json()["id"]
    with client.stream("GET", f"/api/meetings/{mid}/events") as r:
        assert r.status_code == 200
        first = next(r.iter_lines())
        assert first == "event: update"
    assert client.delete(f"/api/meetings/{mid}").status_code == 200
    assert client.get(f"/api/meetings/{mid}").status_code == 404


def test_stale_recording_is_closed_automatically(client, tmp_path, monkeypatch):
    """Tab closed without pressing Stop: the meeting is processed automatically after STALE_MINUTES."""
    from app import config, worker
    login(client)
    mid = client.post("/api/meetings", json={"title": "Interrupted"}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    monkeypatch.setenv("STALE_MINUTES", "0")
    config.cfg.cache_clear()
    time.sleep(0.05)
    worker._close_stale()
    m = wait(client, mid, {"done", "failed"})
    assert m["status"] == "done"
    assert "Recording was interrupted" in (m["note"] or "") or m["summary"]


def test_failed_chunk_can_be_retried(client, tmp_path, monkeypatch):
    """No Gemini, no captions, no Whisper: the chunk fails. Once configured, a retry fixes it."""
    from app import config
    login(client)
    monkeypatch.setenv("DRY_RUN", "0")
    config.cfg.cache_clear()
    mid = client.post("/api/meetings", json={"title": "Fails first"}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid, {"done", "failed"})
    assert m["chunks"]["error"] == 1 and "Gemini is not configured" in m["chunk_list"][0]["error"]
    assert "1 audio chunk(s) failed" in m["note"]
    monkeypatch.setenv("DRY_RUN", "1")
    config.cfg.cache_clear()
    assert client.post(f"/api/meetings/{mid}/retry").status_code == 200
    m = wait(client, mid, {"done"})
    assert m["chunks"]["done"] == 1 and m["summary"] and not m["note"]


def test_whisper_fallback_correction_and_pdf_export(client, tmp_path, monkeypatch):
    """Gemini down -> Whisper -> local LLM correction -> original text stored -> PDF with strike-throughs."""
    from app import config, corrector, llm, whisper_local
    login(client)
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("WHISPER_FALLBACK", "1")
    config.cfg.cache_clear()
    llm._backend_key = None
    segs = [{"t": 0.0, "end": 2.0, "speaker": "Speaker", "text": "the new sprint planing starts on monday", "source": "whisper", "caption_text": None},
            {"t": 2.5, "end": 4.0, "speaker": "Speaker", "text": "that is our main conserve for the launch", "source": "whisper", "caption_text": None}]
    monkeypatch.setattr(whisper_local, "transcribe_segments", lambda mp3, start, gloss: [dict(s) for s in segs])

    class Local:
        name = "local"
        def available(self): return True
        def fixes(self, prompt, audio):
            return llm.FixList(fixes=[llm.Fix(id=0, corrected="the new sprint planning starts on monday"), llm.Fix(id=1, corrected="that is our main concern for the launch")]), \
                {"provider": "local", "model": "llama-test", "prompt_tokens": 1, "output_tokens": 1, "latency_s": 0}

    monkeypatch.setattr(corrector, "providers_from_config", lambda: [Local()])
    mid = client.post("/api/meetings", json={"title": "Whisper fallback"}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid, {"done", "failed"})
    assert m["chunk_list"][0]["engine"] == "whisper" and m["chunks"]["done"] == 1, m
    u = client.get(f"/api/meetings/{mid}/utterances").json()
    assert len(u) == 1  # two nearby segments are merged into one paragraph
    assert u[0]["text"] == "the new sprint planning starts on monday that is our main concern for the launch"
    assert u[0]["caption_text"] == "the new sprint planing starts on monday that is our main conserve for the launch"  # the original ASR text is kept
    r = client.get(f"/api/meetings/{mid}/export.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
