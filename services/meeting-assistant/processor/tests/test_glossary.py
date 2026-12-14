"""Per-organization glossary: import, alias replacement, prompt block, API, and the Gemini/Whisper flow. No network."""
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from app import glossary


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("APP_PASSWORD", "secret123")
    monkeypatch.setenv("API_TOKEN", "tok-abc")
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from app import config, llm
    config.cfg.cache_clear()
    llm._backend_key = None
    from app.main import app
    with TestClient(app) as c:
        assert c.post("/api/login", json={"password": "secret123"}).status_code == 200
        yield c
    config.cfg.cache_clear()


def tone(path, secs=5):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={secs}", "-c:a", "libopus", str(path)], check=True)
    return path.read_bytes()


def wait(client, mid, want=("done", "failed"), timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        m = client.get(f"/api/meetings/{mid}").json()
        if m["status"] in want:
            return m
        time.sleep(0.4)
    raise AssertionError(f"timeout: {m['status']} {m.get('note')}")


def org(client, name="Acme Corp"):
    return client.post("/api/orgs", json={"name": name}).json()["id"]


def term(client, oid, **kw):
    body = {"term": "x", "aliases": [], "kind": "term", "note": "", "auto": False, **kw}
    r = client.post(f"/api/orgs/{oid}/terms", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- pure logic

def T(term, aliases=(), auto=True, kind="term", id=1, note=""):
    return {"id": id, "term": term, "aliases": list(aliases), "kind": kind, "note": note, "auto": auto}


def test_parse_import_pipe_format_comments_and_invalid_rows():
    ok, bad = glossary.parse_import("# comment\n\nKPI | kay pee eye, kpi | abbreviation | Key Performance Indicator | yes\nbacklog\nX | | color | bad kind\n")
    assert [o["term"] for o in ok] == ["KPI", "backlog"]
    assert ok[0]["aliases"] == ["kay pee eye"]  # "kpi" equals the term (case-insensitive), dropped
    assert ok[0]["kind"] == "abbreviation" and ok[0]["auto"] is True
    assert ok[1]["kind"] == "term" and ok[1]["auto"] is False  # only the term is required
    assert len(bad) == 1 and bad[0]["line"] == 5 and "unknown kind" in bad[0]["reason"]


def test_alias_equal_to_term_is_dropped_and_deduped():
    assert glossary.parse_aliases("KPI, kpi, kay pee eye; KAY PEE EYE\n", "KPI") == ["kay pee eye"]


def test_apply_rules_whole_word_case_insensitive_and_flexible_separators():
    rules = glossary.build_rules([T("KPI", ["kay pee eye", "cap"]), T("trade-off", ["trade off", "tradeoff"]), T("Jane Doe", ["jane dough"], auto=False)])
    utts = [{"t": 0, "text": "Ask kay pee eye about the capital and KPI, also the trade off.", "caption_text": None},
            {"t": 1, "text": "the word jane dough is not automatic", "caption_text": None}]
    out, n = glossary.apply_rules(utts, rules)
    assert out[0]["text"] == "Ask KPI about the capital and KPI, also the trade-off."  # "capital" is untouched (whole words only)
    assert out[0]["caption_text"] == utts[0]["text"] and n == 2  # the already-correct "KPI" is not counted
    assert out[1]["text"] == utts[1]["text"] and out[1]["caption_text"] is None  # auto off: not replaced
    assert utts[0]["caption_text"] is None  # the input is not modified


def test_apply_rules_keeps_the_earliest_original():
    rules = glossary.build_rules([T("deep learning", ["tip learning"])])
    out, _ = glossary.apply_rules([{"t": 0, "text": "we use tip learning", "caption_text": "we use dip lerning"}], rules)
    assert out[0]["caption_text"] == "we use dip lerning"  # the original ASR text, not an intermediate result


def test_no_rules_returns_input_untouched():
    u = [{"t": 0, "text": "a", "caption_text": None}]
    assert glossary.apply_rules(u, glossary.build_rules([T("A", ["b"], auto=False)])) == (u, 0)


def test_whisper_prompt_respects_limit_and_priority():
    terms = [T("plain-term", id=1), T("KPI", ["kay pee eye"], kind="abbreviation", id=2), T("Jane Doe", ["jane dough"], kind="name", id=3)]
    p = glossary.whisper_prompt("client Acme", terms, 500)
    assert p.split(", ")[:3] == ["client Acme", "Jane Doe", "KPI"]  # meeting text, then the ones with aliases
    long_terms = [T(f"term-number-{i:03d}", id=i) for i in range(100)]
    cut = glossary.whisper_prompt("", long_terms, 500)
    assert len(cut) <= 500 and cut.endswith(("099", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9")) and not cut.endswith(",")


# ---------------------------------------------------------------- API

def test_org_crud_and_unique_name(client):
    oid = org(client, "Acme Corp")
    assert client.post("/api/orgs", json={"name": "acme corp"}).status_code == 409
    assert client.patch(f"/api/orgs/{oid}", json={"name": "Acme"}).json()["name"] == "Acme"
    assert [o["name"] for o in client.get("/api/orgs").json()] == ["Acme"]
    assert client.get("/api/orgs/zzz/terms").status_code == 404


def test_term_crud_validation_and_duplicates(client):
    oid = org(client)
    t = term(client, oid, term="deep learning", aliases="tip learning, dip learning", kind="term", auto=True)
    assert t["aliases"] == ["tip learning", "dip learning"]
    assert client.post(f"/api/orgs/{oid}/terms", json={"term": "DEEP LEARNING"}).status_code == 409
    assert client.post(f"/api/orgs/{oid}/terms", json={"term": "x", "kind": "color"}).status_code == 422
    r = client.put(f"/api/orgs/{oid}/terms/{t['id']}", json={"term": "deep learning", "aliases": ["tip learning"], "kind": "term", "note": "DL", "auto": False})
    assert r.status_code == 200 and r.json()["aliases"] == ["tip learning"] and r.json()["note"] == "DL"
    listed = client.get(f"/api/orgs/{oid}/terms?q=tip").json()
    assert len(listed["terms"]) == 1 and listed["counts"]["total"] == 1 and listed["budget"]["terms"] == 1
    assert client.get(f"/api/orgs/{oid}/terms?kind=name").json()["terms"] == []
    assert client.delete(f"/api/orgs/{oid}/terms/{t['id']}").status_code == 200
    assert client.delete(f"/api/orgs/{oid}/terms/{t['id']}").status_code == 404


def test_warning_counts_alias_in_existing_transcripts(client, tmp_path):
    oid = org(client)
    mid = client.post("/api/meetings", json={"title": "r", "org_id": oid}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    wait(client, mid)
    r = client.post(f"/api/orgs/{oid}/terms", json={"term": "first section", "aliases": ["first part"], "auto": True}).json()
    assert any("first part" in w and "1 time" in w for w in r["warnings"])  # DryBackend writes "transcript from the first part of the audio"
    short = client.post(f"/api/orgs/{oid}/terms", json={"term": "Tool", "aliases": ["tl"], "auto": True}).json()
    assert any("very short" in w for w in short["warnings"])


def test_import_preview_apply_merge_and_export_roundtrip(client):
    oid = org(client)
    term(client, oid, term="KPI", aliases=["kay pee eye"], note="")
    text = "KPI | kpi, kay pee eye | abbreviation | Key Performance Indicator\nOKR | | abbreviation | Objectives and Key Results\nKPI | kpi-new\nbad | | color\n"
    dry = client.post(f"/api/orgs/{oid}/terms/import", json={"text": text, "dry_run": True}).json()
    assert dry["new"] == 1 and dry["merged"] == 1 and len(dry["invalid"]) == 1 and dry["applied"] is False
    assert client.get(f"/api/orgs/{oid}/terms").json()["counts"]["total"] == 1  # a preview writes nothing
    done = client.post(f"/api/orgs/{oid}/terms/import", json={"text": text}).json()
    assert done["applied"] is True
    terms = {t["term"]: t for t in client.get(f"/api/orgs/{oid}/terms").json()["terms"]}
    assert set(terms) == {"KPI", "OKR"}
    assert terms["KPI"]["aliases"] == ["kay pee eye", "kpi-new"] and terms["KPI"]["note"] == "Key Performance Indicator"
    assert terms["KPI"]["kind"] == "term"  # an existing kind is not overwritten
    csv_text = client.get(f"/api/orgs/{oid}/terms/export.csv").text
    assert csv_text.splitlines()[0] == "term,aliases,kind,note,auto"
    oid2 = org(client, "Other")
    again = client.post(f"/api/orgs/{oid2}/terms/import", json={"text": csv_text}).json()
    assert again["new"] == 2 and not again["invalid"]


def test_shipped_glossary_file_is_valid():
    from pathlib import Path
    ok, bad = glossary.parse_import((Path(__file__).resolve().parent.parent / "glossary" / "example.txt").read_text(encoding="utf-8"))
    assert len(ok) >= 8 and not bad
    assert len({o["term"].lower() for o in ok}) == len(ok)


def test_meeting_org_filter_unknown_org_and_delete_org(client):
    a, b = org(client, "A"), org(client, "B")
    m1 = client.post("/api/meetings", json={"title": "ra", "org_id": a}).json()
    client.post("/api/meetings", json={"title": "rb", "org_id": b})
    client.post("/api/meetings", json={"title": "none"})
    assert m1["org_id"] == a and m1["org_name"] == "A"
    assert client.post("/api/meetings", json={"title": "x", "org_id": "does-not-exist"}).status_code == 404
    assert [m["title"] for m in client.get(f"/api/meetings?org_id={a}").json()] == ["ra"]
    assert [m["title"] for m in client.get("/api/meetings?org_id=none").json()] == ["none"]
    assert client.get("/api/orgs").json()[0]["meetings"] == 1
    assert client.delete(f"/api/orgs/{a}").status_code == 200
    assert client.get(f"/api/meetings/{m1['id']}").json()["org_id"] is None  # the meeting stays


def test_resolve_isolates_orgs_and_fits_prompt_budget(client, monkeypatch):
    a, b = org(client, "A"), org(client, "B")
    term(client, a, term="Backlog", aliases="back log", note="work not yet scheduled", kind="term")
    term(client, b, term="Kubernetes", kind="product")
    from app import config, db
    with db.conn() as c:
        m_a = c.execute("INSERT INTO meetings(id,title,source,status,glossary,org_id,created_at,updated_at) VALUES ('ma','t','tab','done','sprint',?,1,1)", (a,)) and c.execute("SELECT * FROM meetings WHERE id='ma'").fetchone()
    r = glossary.resolve(m_a)
    assert "Backlog" in r.llm_text and "back log" in r.llm_text and "work not yet scheduled" in r.llm_text and r.llm_text.startswith("sprint")
    assert "Kubernetes" not in r.llm_text and "Kubernetes" not in r.whisper_text  # the other organization is not included
    for i in range(400):
        term(client, a, term=f"long-term-{i:04d}", note="an explanation long enough to fill up the prompt budget")
    monkeypatch.setenv("GLOSSARY_PROMPT_CHARS", "3000")
    config.cfg.cache_clear()
    r = glossary.resolve(m_a)
    assert len(r.llm_text) <= 3000 and r.dropped > 0 and "Backlog" in r.llm_text  # terms with aliases go first
    assert len(r.whisper_text) <= 500


# ---------------------------------------------------------------- flow

class FakeGemini:
    """Captures the prompt and returns an utterance that contains a glossary alias."""
    name = "gemini"

    def __init__(self):
        self.prompts = []

    def generate(self, prompt, audio, schema):
        from app import llm
        self.prompts.append(prompt)
        usage = {"model": "fake", "latency_s": 0, "prompt_tokens": 1, "output_tokens": 1}
        if schema is llm.MeetingSummary:
            return llm.MeetingSummary(topic="t", executive_summary="r", key_points=[], key_decisions=[], action_items=[]), usage
        return llm.TimedChunkResult(utterances=[llm.TimedUtterance(speaker="Speaker 1", text="Ask kay pee eye about the backlog again", start="00:02")]), usage


def test_gemini_prompt_has_org_glossary_and_alias_is_replaced(client, tmp_path, monkeypatch):
    from app import llm
    fake = FakeGemini()
    monkeypatch.setattr(llm, "get_backend", lambda: fake)
    oid = org(client)
    term(client, oid, term="KPI", aliases="kay pee eye", kind="abbreviation", note="Key Performance Indicator", auto=True)
    term(client, oid, term="backlog", aliases="back log", auto=False)
    mid = client.post("/api/meetings", json={"title": "r", "org_id": oid, "glossary": "client Acme"}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid)
    assert m["status"] == "done", m
    p = fake.prompts[0]
    assert "client Acme" in p and "Glossary of organization Acme Corp" in p and "KPI — Key Performance Indicator (often heard as: kay pee eye)" in p
    assert "backlog" in fake.prompts[-1]  # the summary uses the same glossary
    u = client.get(f"/api/meetings/{mid}/utterances").json()
    assert u[0]["text"] == "Ask KPI about the backlog again"  # the auto alias is replaced
    assert u[0]["caption_text"] == "Ask kay pee eye about the backlog again"  # the original text is stored, shown struck through in the PDF
    assert m["glossary_stats"]["replaced"] == 1 and m["glossary_stats"]["terms"] == 2
    assert client.get(f"/api/meetings/{mid}/export.pdf").status_code == 200


def test_meeting_without_org_uses_only_its_own_text(client, tmp_path, monkeypatch):
    from app import llm
    fake = FakeGemini()
    monkeypatch.setattr(llm, "get_backend", lambda: fake)
    oid = org(client)
    term(client, oid, term="KPI", aliases="kay pee eye", auto=True)
    mid = client.post("/api/meetings", json={"title": "r", "glossary": "sprint"}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid)
    assert "Glossary of organization" not in fake.prompts[0] and "sprint" in fake.prompts[0]
    assert client.get(f"/api/meetings/{mid}/utterances").json()[0]["text"] == "Ask kay pee eye about the backlog again"
    assert m["glossary_stats"]["replaced"] == 0


def test_whisper_path_replaces_alias_before_llm_correction(client, tmp_path, monkeypatch):
    from app import config, corrector, llm, whisper_local
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("WHISPER_FALLBACK", "1")
    config.cfg.cache_clear()
    llm._backend_key = None
    seen = {}

    def fake_transcribe(mp3, start, gloss):
        seen["whisper_prompt"] = gloss
        return [{"t": 0.0, "end": 2.0, "speaker": "Speaker", "text": "ask kay pee eye now", "source": "whisper", "caption_text": None}]

    monkeypatch.setattr(whisper_local, "transcribe_segments", fake_transcribe)
    monkeypatch.setattr(corrector, "providers_from_config", lambda: [])
    oid = org(client)
    term(client, oid, term="KPI", aliases="kay pee eye", kind="abbreviation", auto=True)
    mid = client.post("/api/meetings", json={"title": "w", "org_id": oid}).json()["id"]
    client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"})
    client.post(f"/api/meetings/{mid}/finish")
    m = wait(client, mid)
    assert m["chunk_list"][0]["engine"] == "whisper"
    assert seen["whisper_prompt"] == "KPI"  # the Whisper prompt carries the organization's terms
    u = client.get(f"/api/meetings/{mid}/utterances").json()
    assert u[0]["text"] == "ask KPI now" and u[0]["caption_text"] == "ask kay pee eye now"
    assert m["glossary_stats"]["replaced"] == 1
