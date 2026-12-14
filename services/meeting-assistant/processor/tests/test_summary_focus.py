"""Per-meeting summary focus, custom summary sections, regeneration and manual editing. DRY_RUN, no network."""
import json
import time

from test_api import client, login, tone, wait  # noqa: F401  (fixture client)

from app import pdfexport, prompts

FOCUS = "Record all Q&A plus bugs and workflows with their example cases."


def make_meeting(client, tmp_path, focus=FOCUS):
    login(client)
    m = client.post("/api/meetings", json={"title": "Website briefing", "source": "tab", "summary_focus": focus}).json()
    mid = m["id"]
    assert client.put(f"/api/meetings/{mid}/chunks/0", content=tone(tmp_path / "a.webm"), headers={"X-Start-Sec": "0"}).status_code == 200
    assert client.post(f"/api/meetings/{mid}/finish").status_code == 200
    return mid, wait(client, mid, {"done", "failed"})


def test_prompt_focus_block():
    p = prompts.summary_prompt("Meeting", "", "[00:01] A: hello", FOCUS)
    assert "Additional focus" in p and FOCUS in p and "custom_sections" in p and "do not invent" in p.lower()
    assert p.index("Additional focus") < p.index("Transcript:")  # the focus sits with the rules, the transcript stays last
    plain = prompts.summary_prompt("Meeting", "", "[00:01] A: hello")
    assert "Additional focus" not in plain and "custom_sections" not in plain  # no focus: the plain prompt
    long = prompts.summary_prompt("Meeting", "", "x", "a" * 5000)
    assert "a" * 1500 in long and "a" * 1501 not in long


def test_focus_flow_exports_and_resummarize(client, tmp_path):
    mid, m = make_meeting(client, tmp_path)
    assert m["status"] == "done" and m["summary_focus"] == FOCUS
    secs = m["summary"]["custom_sections"]
    assert [x["title"] for x in secs] == ["(dry-run) Q&A", "(dry-run) Bug"]
    assert secs[1]["items"][0]["example"] == "(dry-run) sample case"

    md = client.get(f"/api/meetings/{mid}/export.md").text
    assert "## (dry-run) Bug" in md and "**Example:** (dry-run) sample case" in md and "### (dry-run) sample question? (00:03)" in md
    pdf = client.get(f"/api/meetings/{mid}/export.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # set the focus to empty and regenerate: the custom sections disappear
    assert client.post(f"/api/meetings/{mid}/resummarize", json={"summary_focus": ""}).status_code == 200
    m2 = wait(client, mid, {"done", "failed"})
    assert m2["summary_focus"] == "" and m2["summary"]["custom_sections"] == []
    # the new focus is used
    client.post(f"/api/meetings/{mid}/resummarize", json={"summary_focus": "Another focus"})
    m3 = wait(client, mid, {"done", "failed"})
    assert m3["summary_focus"] == "Another focus" and len(m3["summary"]["custom_sections"]) == 2


def test_resummarize_guards(client, tmp_path):
    login(client)
    mid = client.post("/api/meetings", json={"title": "Recording now", "source": "tab"}).json()["id"]
    assert client.post(f"/api/meetings/{mid}/resummarize", json={"summary_focus": "x"}).status_code == 409  # not finished yet
    assert client.post(f"/api/meetings/{mid}/resummarize", json={"summary_focus": "x" * 1501}).status_code == 422
    assert client.post("/api/meetings/missing/resummarize", json={"summary_focus": "x"}).status_code == 404
    assert client.put(f"/api/meetings/{mid}/summary", json={"executive_summary": "a", "key_decisions": [], "action_items": []}).status_code == 409


def test_manual_edit_summary(client, tmp_path):
    mid, m = make_meeting(client, tmp_path)
    edited = {
        "topic": "  New topic ", "executive_summary": "Manual summary.",
        "key_points": ["point", "", "   "], "key_decisions": ["decide"],
        "action_items": [{"task": "Task A", "assignee": "Bob", "due_date": ""}, {"task": "  ", "assignee": "x", "due_date": None}],
        "custom_sections": [
            {"title": "Q&A", "items": [{"title": "What is X?", "detail": "Answer X", "example": "", "at": "01:30"}, {"title": "", "detail": "empty", "example": None, "at": None}]},
            {"title": "   ", "items": [{"title": "no section title", "detail": "", "example": None, "at": None}]},
        ],
    }
    r = client.put(f"/api/meetings/{mid}/summary", json=edited)
    assert r.status_code == 200, r.text
    s = client.get(f"/api/meetings/{mid}").json()["summary"]
    assert s["topic"] == "New topic" and s["key_points"] == ["point"]  # empty lines are dropped
    assert s["action_items"] == [{"task": "Task A", "assignee": "Bob", "due_date": None}]
    assert [x["title"] for x in s["custom_sections"]] == ["Q&A"] and len(s["custom_sections"][0]["items"]) == 1
    assert s["custom_sections"][0]["items"][0]["example"] is None and s["edited_at"] > 0
    assert "Answer X" in client.get(f"/api/meetings/{mid}/export.md").text
    assert client.get(f"/api/meetings/{mid}/export.pdf").content.startswith(b"%PDF")

    # an empty summary is rejected; a wrong schema is rejected
    assert client.put(f"/api/meetings/{mid}/summary", json={"executive_summary": " ", "key_decisions": [], "action_items": []}).status_code == 422
    assert client.put(f"/api/meetings/{mid}/summary", json={"executive_summary": "a"}).status_code == 422

    # regenerating with AI overwrites the edit (the edited_at marker disappears)
    client.post(f"/api/meetings/{mid}/resummarize", json={"summary_focus": ""})
    s2 = wait(client, mid, {"done", "failed"})["summary"]
    assert "edited_at" not in s2 and s2["executive_summary"].startswith("(dry-run)")


def test_pdf_custom_sections_robust():
    base = {"title": "Meeting", "created_at": time.time(), "duration_sec": 5, "source": "tab", "note": None}
    summ = {"executive_summary": "R.", "key_decisions": [], "action_items": [], "edited_at": 1,
            "custom_sections": [{"title": "Bug <b>&", "items": [{"title": "Button <x> error", "detail": "detail & long " * 80, "example": "example <1>", "at": "10:00"},
                                                                {"title": "No detail", "detail": "", "example": None, "at": None}]},
                                {"title": "Empty", "items": []}]}
    assert pdfexport.build_pdf(dict(base, summary=json.dumps(summ)), [], {}).startswith(b"%PDF")


def test_migration_adds_summary_focus(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app import config, db
    config.cfg.cache_clear()
    db.init()
    with db.conn() as c:
        c.execute("ALTER TABLE meetings DROP COLUMN summary_focus")  # imitate an old database
    db.init()
    with db.conn() as c:
        assert "summary_focus" in {r["name"] for r in c.execute("PRAGMA table_info(meetings)")}
    config.cfg.cache_clear()
