"""Export a meeting to Markdown and plain text."""
from __future__ import annotations

import json
from datetime import datetime

from .pipeline import fmt_time, transcript_text


def to_text(utts: list) -> str:
    return transcript_text(utts) + "\n"


def to_markdown(m, utts: list) -> str:
    when = datetime.fromtimestamp(m["created_at"]).strftime("%d %b %Y %H:%M")
    out = [f"# {m['title']}", "", f"{when} · duration {fmt_time(m['duration_sec'])}", ""]
    s = json.loads(m["summary"]) if m["summary"] else None
    if s:
        if s.get("topic"):
            out += [f"**Topic:** {s['topic']}", ""]
        out += ["## Summary", "", s["executive_summary"], ""]
        if s.get("key_points"):
            out += ["## Key points", ""] + [f"- {d}" for d in s["key_points"]] + [""]
        for sec in s.get("custom_sections") or []:
            if not sec.get("items"):
                continue
            out += [f"## {sec['title']}", ""]
            for it in sec["items"]:
                at = f" ({it['at']})" if it.get("at") else ""
                out.append(f"### {it['title']}{at}")
                if it.get("detail"):
                    out += ["", it["detail"]]
                if it.get("example"):
                    out += ["", f"**Example:** {it['example']}"]
                out.append("")
        if s["key_decisions"]:
            out += ["## Decisions", ""] + [f"- {d}" for d in s["key_decisions"]] + [""]
        if s["action_items"]:
            out += ["## Action items", "", "| Task | Assignee | Due date |", "|---|---|---|"]
            for a in s["action_items"]:
                out.append(f"| {a['task']} | {a.get('assignee') or '-'} | {a.get('due_date') or '-'} |")
            out.append("")
    out += ["## Transcript", "", transcript_text(utts), ""]
    return "\n".join(out)
