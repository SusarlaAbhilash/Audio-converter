#!/usr/bin/env python3
"""Import English/Telugu Wiktextract JSONL into the local pronunciation lexicon.

Input is a Wiktextract JSON Lines dump made from a lawfully obtained Wiktionary
dump. Inspect source licensing before import and preserve attribution/share-alike
obligations when redistributing imported data. See DATA_SOURCES.md.
"""
from __future__ import annotations
import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.lexicon import connect  # noqa: E402

LANG_CODES = {"English": "en", "Telugu": "te"}


def extract_ipa(item: dict) -> str:
    values = []
    for sound in item.get("sounds", []) or []:
        ipa = sound.get("ipa") if isinstance(sound, dict) else None
        if ipa and ipa not in values:
            values.append(ipa)
    return "; ".join(values)


def import_file(path: Path, limit: int | None = None) -> tuple[int, int]:
    db = connect()
    inserted = skipped = 0
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if limit is not None and inserted >= limit:
                break
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            lang = LANG_CODES.get(item.get("lang", ""))
            word = item.get("word", "").strip()
            if not lang or not word:
                continue
            ipa = extract_ipa(item)
            try:
                cursor = db.execute("""INSERT OR IGNORE INTO pronunciations
                    (term, language, spoken_form, ipa, notes, source, license)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (word, lang, word, ipa,
                     "Imported lexicon entry; spoken form remains unchanged until reviewed.",
                     "Wiktionary via Wiktextract", "CC-BY-SA-4.0"))
                if cursor.rowcount:
                    inserted += 1
                else:
                    skipped += 1
            except sqlite3.Error:
                skipped += 1
            if line_number % 50000 == 0:
                db.commit()
                print(f"Read {line_number:,} lines; inserted {inserted:,}; skipped {skipped:,}")
    db.commit()
    db.close()
    return inserted, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path, help="Wiktextract JSONL from a licensed Wiktionary dump")
    parser.add_argument("--limit", type=int, help="Optional maximum number of imported English/Telugu entries")
    args = parser.parse_args()
    inserted, skipped = import_file(args.jsonl, args.limit)
    print(f"Import complete. Inserted: {inserted:,}; skipped/duplicate: {skipped:,}")


if __name__ == "__main__":
    main()
