# English and Telugu vocabulary: data sources and licensing

StudioVoice does **not** scrape or republish the entire internet. There is no finite, authoritative list of every English or Telugu word; internet sources contain duplicates, names, spelling variants, new coinages and material with different copyrights. The app uses a layered approach:

1. A small CC0 starter lexicon for sample character and place names (`data/lexicon/seed_en_te.csv`).
2. A private editable SQLite pronunciation dictionary for film-specific character names, places, technical terms and preferred pronunciations.
3. An optional importer for Wiktextract JSONL generated from Wiktionary dumps. Wiktionary content is generally available under CC BY-SA 4.0 and/or GFDL; inspect and retain source attribution and applicable share-alike notices for imported derivatives. See https://www.wiktionary.org/ and https://creativecommons.org/licenses/by-sa/4.0/.

## Import a Wiktionary-derived English/Telugu file

Prepare a JSON Lines (`.jsonl`) dataset with Wiktextract from a lawfully obtained Wiktionary dump. See https://github.com/tatuylonen/wiktextract.

```bash
python tools/import_wiktextract.py /path/to/wiktextract.jsonl
# optional small test:
python tools/import_wiktextract.py /path/to/wiktextract.jsonl --limit 10000
```

The importer accepts records with `word`, `lang` (`English` or `Telugu`) and optional `sounds[].ipa`. It records a CC-BY-SA-4.0 source label. Review the dump's actual notices and any GFDL conditions before bulk importing or redistributing. The importer deliberately leaves `spoken_form` equal to the source spelling. IPA is dictionary metadata only; it is not silently sent to the TTS model as a pronunciation control. Human-reviewed spoken-form overrides can be added in the app.

## Model vocabulary versus dictionary vocabulary

The speech model already has learned language patterns from its training corpus. The local lexicon is an override layer for uncommon names and words, not a replacement for the model tokenizer or a complete phonetic dictionary. Prefer reviewed project-specific entries for screenplay names. Avoid importing scraped websites or datasets with unclear licensing.