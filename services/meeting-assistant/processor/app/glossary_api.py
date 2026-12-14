"""Organization and glossary API. An organization is only a label: meetings and glossaries of different organizations are not related."""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import auth, glossary
from .db import conn

router = APIRouter(dependencies=[Depends(auth.require_auth)])


def _org(c, oid: str):
    o = c.execute("SELECT * FROM orgs WHERE id=?", (oid,)).fetchone()
    if not o:
        raise HTTPException(404, "Organization not found")
    return o


def _org_out(c, o) -> dict:
    return {"id": o["id"], "name": o["name"], "created_at": o["created_at"],
            "terms": c.execute("SELECT COUNT(*) FROM glossary_terms WHERE org_id=?", (o["id"],)).fetchone()[0],
            "meetings": c.execute("SELECT COUNT(*) FROM meetings WHERE org_id=?", (o["id"],)).fetchone()[0]}


class OrgIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.get("/api/orgs")
def list_orgs():
    with conn() as c:
        return [_org_out(c, o) for o in c.execute("SELECT * FROM orgs ORDER BY lower(name)").fetchall()]


@router.post("/api/orgs", status_code=201)
def create_org(body: OrgIn):
    name = " ".join(body.name.split())
    with conn() as c:
        try:
            oid = secrets.token_hex(5)
            c.execute("INSERT INTO orgs(id, name, created_at) VALUES (?,?,?)", (oid, name, time.time()))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "An organization with that name already exists")
        return _org_out(c, _org(c, oid))


@router.patch("/api/orgs/{oid}")
def rename_org(oid: str, body: OrgIn):
    with conn() as c:
        _org(c, oid)
        try:
            c.execute("UPDATE orgs SET name=? WHERE id=?", (" ".join(body.name.split()), oid))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "An organization with that name already exists")
        return _org_out(c, _org(c, oid))


@router.delete("/api/orgs/{oid}")
def delete_org(oid: str):
    """The organization's glossary is deleted with it. Its meetings stay, just without an organization."""
    with conn() as c:
        _org(c, oid)
        c.execute("UPDATE meetings SET org_id=NULL WHERE org_id=?", (oid,))
        c.execute("DELETE FROM orgs WHERE id=?", (oid,))
    return {"ok": True}


# ---------------------------------------------------------------- terms

class TermIn(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    aliases: Union[list[str], str] = []
    kind: str = "term"
    note: str = Field(default="", max_length=1000)
    auto: bool = False


def _clean(body: TermIn) -> dict:
    term = " ".join(body.term.split())
    aliases = glossary.parse_aliases(body.aliases, term)
    err = glossary.validate_fields(term, aliases, body.kind, body.note.strip())
    if err:
        raise HTTPException(422, err[0].upper() + err[1:])
    return {"term": term, "aliases": aliases, "kind": body.kind, "note": body.note.strip(), "auto": body.auto}


def _warnings(oid: str, t: dict) -> list[str]:
    """Impact preview: auto aliases that appear in existing transcripts, and short aliases that are risky."""
    out = []
    if not t["auto"]:
        return out
    for a in t["aliases"]:
        n = glossary.count_matches(oid, a)
        if n:
            out.append(f'Alias "{a}" appears {n} time{"" if n == 1 else "s"} in this organization\'s meeting transcripts; once enabled, that word will be replaced with "{t["term"]}".')
        if " " not in a and len(a) <= 3:
            out.append(f'Alias "{a}" is very short. Make sure it is not an ordinary word, because automatic replacement does not check meaning.')
    return out


def _dup(c, oid: str, term: str, exclude: Optional[int] = None) -> None:
    r = c.execute("SELECT id FROM glossary_terms WHERE org_id=? AND lower(term)=lower(?)", (oid, term)).fetchone()
    if r and r["id"] != exclude:
        raise HTTPException(409, f'Term "{term}" already exists in this glossary')


@router.get("/api/orgs/{oid}/terms")
def list_terms(oid: str, q: str = "", kind: str = Query("", max_length=20)):
    with conn() as c:
        o = _org(c, oid)
        all_terms = glossary.load_terms(oid)
        # "uses": in how many of this organization's meetings the transcript contains the term
        texts: dict[str, str] = {}
        for r in c.execute("SELECT u.meeting_id mid, u.text FROM utterances u JOIN meetings m ON m.id=u.meeting_id WHERE m.org_id=?", (oid,)):
            texts[r["mid"]] = texts.get(r["mid"], "") + " " + r["text"].lower()
    ql = q.strip().lower()
    out = []
    for t in all_terms:
        if kind and t["kind"] != kind:
            continue
        if ql and ql not in t["term"].lower() and ql not in t["note"].lower() and not any(ql in a.lower() for a in t["aliases"]):
            continue
        out.append(dict(t, uses=sum(1 for x in texts.values() if t["term"].lower() in x)))
    counts = {k: sum(1 for t in all_terms if t["kind"] == k) for k in glossary.KINDS}
    counts["total"] = len(all_terms)
    return {"org": {"id": o["id"], "name": o["name"]}, "terms": out, "counts": counts, "budget": glossary.budget(o["name"], all_terms)}


@router.post("/api/orgs/{oid}/terms", status_code=201)
def add_term(oid: str, body: TermIn):
    t = _clean(body)
    now = time.time()
    with conn() as c:
        _org(c, oid)
        _dup(c, oid, t["term"])
        cur = c.execute("INSERT INTO glossary_terms(org_id, term, aliases, kind, note, auto, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                        (oid, t["term"], json.dumps(t["aliases"], ensure_ascii=False), t["kind"], t["note"], int(t["auto"]), now, now))
        out = glossary._row(c.execute("SELECT * FROM glossary_terms WHERE id=?", (cur.lastrowid,)).fetchone())
    return dict(out, warnings=_warnings(oid, out))


@router.put("/api/orgs/{oid}/terms/{tid}")
def update_term(oid: str, tid: int, body: TermIn):
    t = _clean(body)
    with conn() as c:
        _org(c, oid)
        if not c.execute("SELECT 1 FROM glossary_terms WHERE id=? AND org_id=?", (tid, oid)).fetchone():
            raise HTTPException(404, "Term not found")
        _dup(c, oid, t["term"], exclude=tid)
        c.execute("UPDATE glossary_terms SET term=?, aliases=?, kind=?, note=?, auto=?, updated_at=? WHERE id=?",
                  (t["term"], json.dumps(t["aliases"], ensure_ascii=False), t["kind"], t["note"], int(t["auto"]), time.time(), tid))
        out = glossary._row(c.execute("SELECT * FROM glossary_terms WHERE id=?", (tid,)).fetchone())
    return dict(out, warnings=_warnings(oid, out))


@router.delete("/api/orgs/{oid}/terms/{tid}")
def delete_term(oid: str, tid: int):
    with conn() as c:
        _org(c, oid)
        if c.execute("DELETE FROM glossary_terms WHERE id=? AND org_id=?", (tid, oid)).rowcount == 0:
            raise HTTPException(404, "Term not found")
    return {"ok": True}


class ImportIn(BaseModel):
    text: str = Field(max_length=500_000)
    dry_run: bool = False


@router.post("/api/orgs/{oid}/terms/import")
def import_terms(oid: str, body: ImportIn):
    with conn() as c:
        _org(c, oid)
    return glossary.import_terms(oid, body.text, apply=not body.dry_run)


@router.get("/api/orgs/{oid}/terms/export.csv")
def export_terms(oid: str):
    with conn() as c:
        o = _org(c, oid)
    name = "".join(ch if ch.isalnum() else "-" for ch in o["name"].lower()).strip("-") or "glossary"
    return PlainTextResponse(glossary.export_csv(oid), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="glossary-{name}.csv"'})
