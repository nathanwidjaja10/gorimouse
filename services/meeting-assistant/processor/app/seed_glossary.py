"""Load a glossary file into an organization (created if it does not exist yet).

    python -m app.seed_glossary glossary/example.txt "Acme Corp"

Safe to run repeatedly: terms that already exist are merged, not duplicated. The database location follows DATA_DIR."""
from __future__ import annotations

import secrets
import sys
import time
from pathlib import Path

from . import db, glossary
from .db import conn


def seed(path: Path, org_name: str) -> dict:
    db.init()
    with conn() as c:
        o = c.execute("SELECT id FROM orgs WHERE lower(name)=lower(?)", (org_name,)).fetchone()
        if o:
            oid = o["id"]
        else:
            oid = secrets.token_hex(5)
            c.execute("INSERT INTO orgs(id, name, created_at) VALUES (?,?,?)", (oid, org_name, time.time()))
    return glossary.import_terms(oid, path.read_text(encoding="utf-8"), apply=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    r = seed(Path(sys.argv[1]), sys.argv[2])
    print(f"{r['new']} new terms, {r['merged']} merged, {len(r['invalid'])} invalid lines")
    for bad in r["invalid"]:
        print(f"  line {bad['line']}: {bad['reason']}")
