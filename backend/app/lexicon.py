"""Small user-editable pronunciation lexicon plus Wiktionary dump import support."""
from __future__ import annotations
import csv
import re
import sqlite3
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.environ.get("STUDIOVOICE_DB", str(ROOT / "data" / "studiovoice.sqlite3")))
SEED_PATH = ROOT / "data" / "lexicon" / "seed_en_te.csv"


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS pronunciations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        term TEXT NOT NULL,
        language TEXT NOT NULL CHECK(language IN ('en','te')),
        spoken_form TEXT NOT NULL,
        ipa TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'user',
        license TEXT NOT NULL DEFAULT 'user-provided',
        UNIQUE(term, language)
    )""")
    db.commit()
    return db


def seed_lexicon() -> None:
    db = connect()
    count = db.execute("SELECT COUNT(*) FROM pronunciations").fetchone()[0]
    if count == 0 and SEED_PATH.exists():
        with SEED_PATH.open(encoding="utf-8", newline="") as f:
            rows = csv.DictReader(f)
            db.executemany("INSERT OR IGNORE INTO pronunciations(term,language,spoken_form,ipa,notes,source,license) VALUES(?,?,?,?,?,?,?)", [
                (r["term"], r["language"], r["spoken_form"], r.get("ipa", ""), r.get("notes", ""), r.get("source", "StudioVoice seed"), r.get("license", "CC0-1.0")) for r in rows
            ])
        db.commit()
    db.close()


def entries(language: str | None = None) -> list[dict]:
    seed_lexicon()
    db = connect()
    if language:
        rows = db.execute("SELECT * FROM pronunciations WHERE language=? ORDER BY term COLLATE NOCASE", (language,)).fetchall()
    else:
        rows = db.execute("SELECT * FROM pronunciations ORDER BY language, term COLLATE NOCASE").fetchall()
    db.close()
    return [dict(r) for r in rows]


def upsert(term: str, language: str, spoken_form: str, ipa: str = "", notes: str = "", source: str = "user", license: str = "user-provided") -> dict:
    if language not in {"en", "te"}:
        raise ValueError("language must be 'en' or 'te'")
    term, spoken_form = term.strip(), spoken_form.strip()
    if not term or not spoken_form:
        raise ValueError("term and spoken_form are required")
    db = connect()
    db.execute("""INSERT INTO pronunciations(term,language,spoken_form,ipa,notes,source,license)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(term,language) DO UPDATE SET
        spoken_form=excluded.spoken_form, ipa=excluded.ipa, notes=excluded.notes,
        source=excluded.source, license=excluded.license""", (term, language, spoken_form, ipa, notes, source, license))
    db.commit()
    row = db.execute("SELECT * FROM pronunciations WHERE term=? AND language=?", (term, language)).fetchone()
    db.close()
    return dict(row)


def delete(term: str, language: str) -> bool:
    db = connect()
    cur = db.execute("DELETE FROM pronunciations WHERE term=? AND language=?", (term, language))
    db.commit(); db.close()
    return cur.rowcount > 0


def apply_lexicon(text: str, language: str) -> str:
    selected = [e for e in entries(language) if e["spoken_form"]]
    for item in sorted(selected, key=lambda x: len(x["term"]), reverse=True):
        term = item["term"]
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _'-]*", term):
            pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
            text = pattern.sub(lambda m: item["spoken_form"], text)
        else:
            text = text.replace(term, item["spoken_form"])
    return text
