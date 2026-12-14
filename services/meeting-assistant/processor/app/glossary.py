"""Per-organization glossary: storage, import/export, prompt block, and automatic alias replacement.

One term = correct spelling + list of aliases (common mishearings) + kind + note.
Aliases flagged `auto` are replaced with the correct spelling without an LLM; the result is stored as a
correction (original text in caption_text), so it shows struck through in the PDF.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import time
from dataclasses import dataclass, field

from .config import cfg
from .db import conn

log = logging.getLogger("glossary")

KINDS = ("name", "term", "abbreviation", "product")
KIND_ORDER = {"name": 0, "abbreviation": 1, "product": 2, "term": 3}
MAX_TERM, MAX_ALIAS, MAX_NOTE, MAX_ALIASES = 80, 80, 200, 20
_TRUE = {"1", "y", "true", "yes", "auto"}


# ---------------------------------------------------------------- normalization

def parse_aliases(value, term: str = "") -> list[str]:
    """A list or text (separated by commas, semicolons or newlines) -> unique aliases, excluding any equal to the term itself."""
    if value is None:
        return []
    items = re.split(r"[,;\n]", value) if isinstance(value, str) else list(value)
    out: list[str] = []
    seen = {term.strip().lower()}
    for a in items:
        a = re.sub(r"\s+", " ", str(a)).strip()
        if a and a.lower() not in seen:
            seen.add(a.lower())
            out.append(a)
    return out


def validate_fields(term: str, aliases: list[str], kind: str, note: str) -> str | None:
    """Error message if invalid, otherwise None."""
    if not term:
        return "term is empty"
    if len(term) > MAX_TERM:
        return f"term is longer than {MAX_TERM} characters"
    if kind not in KINDS:
        return f"unknown kind ({kind}); choose one of: {', '.join(KINDS)}"
    if len(aliases) > MAX_ALIASES:
        return f"more than {MAX_ALIASES} aliases"
    if any(len(a) > MAX_ALIAS for a in aliases):
        return f"an alias is longer than {MAX_ALIAS} characters"
    if len(note) > MAX_NOTE:
        return f"note is longer than {MAX_NOTE} characters"
    return None


def _row(r) -> dict:
    return {"id": r["id"], "term": r["term"], "aliases": json.loads(r["aliases"] or "[]"), "kind": r["kind"],
            "note": r["note"], "auto": bool(r["auto"])}


def load_terms(org_id: str | None) -> list[dict]:
    if not org_id:
        return []
    with conn() as c:
        return [_row(r) for r in c.execute("SELECT * FROM glossary_terms WHERE org_id=? ORDER BY id", (org_id,)).fetchall()]


def _priority(t: dict) -> tuple:
    return (0 if t["aliases"] else 1, KIND_ORDER.get(t["kind"], 9), t["id"])


# ---------------------------------------------------------------- import / export

def parse_import(text: str) -> tuple[list[dict], list[dict]]:
    """Pasted text or CSV content -> (valid rows, invalid rows).

    Format per line: term | alias1, alias2 | kind | note | auto (yes/no). Only the term is required.
    A CSV with the header 'term,aliases,kind,note,auto' (the export format) is recognized too. Lines starting with # are ignored."""
    text = (text or "").lstrip("\ufeff")
    rows: list[list[str]] = []
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    if re.match(r"\s*term\s*,", first, re.I) and "|" not in first:
        for i, rec in enumerate(csv.reader(io.StringIO(text))):
            if i > 0 and any(x.strip() for x in rec):
                rows.append([(i + 1)] + rec)
    else:
        for i, ln in enumerate(text.splitlines(), 1):
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            rows.append([i] + ln.split("|"))
    ok, bad = [], []
    for rec in rows:
        no, f = rec[0], [x.strip() for x in rec[1:]] + [""] * 5
        term = re.sub(r"\s+", " ", f[0])
        aliases = parse_aliases(f[1], term)
        kind = (f[2] or "term").lower()
        note = f[3]
        err = validate_fields(term, aliases, kind, note)
        if err:
            bad.append({"line": no, "text": " | ".join(x for x in rec[1:])[:120], "reason": err})
        else:
            ok.append({"term": term, "aliases": aliases, "kind": kind, "note": note, "auto": f[4].lower() in _TRUE})
    return ok, bad


def import_terms(org_id: str, text: str, apply: bool) -> dict:
    """Import into one organization. Terms that already exist (case-insensitive) are merged: aliases are added, the note is filled in if empty."""
    ok, bad = parse_import(text)
    merged_in: dict[str, dict] = {}  # duplicate terms inside one import are merged first
    for it in ok:
        k = it["term"].lower()
        if k in merged_in:
            merged_in[k]["aliases"] = parse_aliases(merged_in[k]["aliases"] + it["aliases"], it["term"])
            merged_in[k]["note"] = merged_in[k]["note"] or it["note"]
        else:
            merged_in[k] = it
    ok = list(merged_in.values())
    now = time.time()
    new, merged, preview = 0, 0, []
    with conn() as c:
        have = {r["term"].lower(): r for r in c.execute("SELECT * FROM glossary_terms WHERE org_id=?", (org_id,)).fetchall()}
        if apply:
            c.execute("BEGIN IMMEDIATE")
        try:
            for it in ok:
                cur = have.get(it["term"].lower())
                if cur:
                    old = json.loads(cur["aliases"] or "[]")
                    union = parse_aliases(old + it["aliases"], cur["term"])[:MAX_ALIASES]
                    added = len(union) - len(old)
                    merged += 1
                    preview.append({"term": cur["term"], "status": "merged", "aliases_added": added})
                    if apply:
                        c.execute("UPDATE glossary_terms SET aliases=?, note=CASE WHEN note='' THEN ? ELSE note END, updated_at=? WHERE id=?",
                                  (json.dumps(union, ensure_ascii=False), it["note"], now, cur["id"]))
                else:
                    new += 1
                    preview.append({"term": it["term"], "status": "new", "aliases_added": len(it["aliases"])})
                    have[it["term"].lower()] = {"term": it["term"], "id": -1, "aliases": json.dumps(it["aliases"]), "note": it["note"]}
                    if apply:
                        c.execute("INSERT INTO glossary_terms(org_id, term, aliases, kind, note, auto, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                                  (org_id, it["term"], json.dumps(it["aliases"], ensure_ascii=False), it["kind"], it["note"], int(it["auto"]), now, now))
            if apply:
                c.execute("COMMIT")
        except BaseException:
            if apply:
                c.execute("ROLLBACK")
            raise
    return {"new": new, "merged": merged, "invalid": bad, "preview": preview[:30], "applied": apply}


def export_csv(org_id: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["term", "aliases", "kind", "note", "auto"])
    for t in load_terms(org_id):
        w.writerow([t["term"], "; ".join(t["aliases"]), t["kind"], t["note"], "yes" if t["auto"] else "no"])
    return buf.getvalue()


# ---------------------------------------------------------------- prompt block

def org_block(org_name: str, terms: list[dict]) -> list[str]:
    """One line per term, the most useful ones (with aliases, names, abbreviations) first."""
    lines = []
    for t in sorted(terms, key=_priority):
        s = f"- {t['term']}"
        if t["note"]:
            s += f" — {t['note']}"
        if t["aliases"]:
            s += f" (often heard as: {', '.join(t['aliases'])})"
        lines.append(s)
    return lines


def _cut_lines(lines: list[str], limit: int) -> tuple[str, int]:
    out, size = [], 0
    for ln in lines:
        if size + len(ln) + 1 > limit:
            break
        out.append(ln)
        size += len(ln) + 1
    return "\n".join(out), len(lines) - len(out)


def budget(org_name: str, terms: list[dict]) -> dict:
    """How many LLM prompt characters this organization's glossary uses."""
    text = "\n".join(org_block(org_name, terms))
    return {"used": len(text), "limit": cfg().glossary_prompt_chars, "terms": len(terms)}


def whisper_prompt(meeting_text: str, terms: list[dict], limit: int) -> str:
    """Whisper only accepts about 224 tokens: most useful terms first, cut at a term boundary."""
    names = [re.sub(r"\s+", " ", x).strip() for x in re.split(r"[,\n;]", meeting_text or "") if x.strip()]
    names += [t["term"] for t in sorted(terms, key=_priority)]
    out, size, seen = [], 0, set()
    for n in names:
        if n.lower() in seen:
            continue
        seen.add(n.lower())
        if size + len(n) + 2 > limit:
            break
        out.append(n)
        size += len(n) + 2
    return ", ".join(out)


# ---------------------------------------------------------------- alias replacement

def _alias_pattern(alias: str) -> str:
    toks = [re.escape(x) for x in re.split(r"[\s\-]+", alias) if x]
    return r"[\s\-]+".join(toks)


def build_rules(terms: list[dict]):
    """One combined regex for all aliases flagged auto. Whole words, case-insensitive.
    Returns (regex, [term per group]) or None if there are no rules."""
    pairs = [(a, t["term"]) for t in terms if t["auto"] for a in t["aliases"] if _alias_pattern(a)]
    if not pairs:
        return None
    pairs.sort(key=lambda p: -len(p[0]))  # longest alias is tried first
    rx = re.compile(r"(?<![\w])(?:" + "|".join(f"({_alias_pattern(a)})" for a, _ in pairs) + r")(?![\w])", re.I)
    return rx, [term for _, term in pairs]


def apply_rules(utts: list[dict], rules) -> tuple[list[dict], int]:
    """Replace aliases in each utterance. The original (earliest) text is kept in caption_text. Returns (new utterances, number of replacements)."""
    if not rules or not utts:
        return utts, 0
    rx, canon = rules
    total = 0
    out = []
    for u in utts:
        k = 0

        def sub(m):
            nonlocal k
            target = canon[m.lastindex - 1]
            if m.group(0) != target:  # already correct: not a replacement
                k += 1
            return target

        new = rx.sub(sub, u["text"])
        if k and new != u["text"]:
            total += k
            out.append(dict(u, text=new, caption_text=u.get("caption_text") or u["text"]))
        else:
            out.append(u)
    return out, total


def count_matches(org_id: str, alias: str) -> int:
    """How many times the alias appears in this organization's meeting transcripts (impact preview of automatic replacement)."""
    pat = _alias_pattern(alias)
    if not pat or not org_id:
        return 0
    rx = re.compile(r"(?<![\w])" + pat + r"(?![\w])", re.I)
    n = 0
    with conn() as c:
        for r in c.execute("SELECT u.text FROM utterances u JOIN meetings m ON m.id=u.meeting_id WHERE m.org_id=?", (org_id,)):
            n += len(rx.findall(r["text"]))
    return n


# ---------------------------------------------------------------- used by the pipeline

@dataclass
class Resolved:
    """The effective glossary of one meeting: LLM prompt text, Whisper prompt, replacement rules."""
    llm_text: str = ""
    whisper_text: str = ""
    rules: object = None
    n_terms: int = 0
    org_name: str = ""
    dropped: int = 0
    extra: dict = field(default_factory=dict)


def resolve(m) -> Resolved:
    keys = m.keys() if hasattr(m, "keys") else []
    meeting_text = (m["glossary"] or "").strip() if "glossary" in keys else ""
    org_id = m["org_id"] if "org_id" in keys else None
    terms, org_name = [], ""
    if org_id:
        terms = load_terms(org_id)
        with conn() as c:
            r = c.execute("SELECT name FROM orgs WHERE id=?", (org_id,)).fetchone()
        org_name = r["name"] if r else ""
    limit = cfg().glossary_prompt_chars
    lines = org_block(org_name, terms)
    head = meeting_text
    if lines:
        head = (head + "\n\n" if head else "") + f"Glossary of organization {org_name}. The spelling before the dash is the correct one; the explanation after it is context only, do not write it into the transcript:"
    body, dropped = _cut_lines(lines, max(0, limit - len(head) - 1))
    if dropped:
        log.warning("glossary %s: %s terms do not fit in the prompt (limit %s characters)", org_name, dropped, limit)
    return Resolved(llm_text=(head + "\n" + body).strip() if lines else head[:limit],
                    whisper_text=whisper_prompt(meeting_text, terms, cfg().whisper_prompt_chars),
                    rules=build_rules(terms), n_terms=len(terms), org_name=org_name, dropped=dropped)
