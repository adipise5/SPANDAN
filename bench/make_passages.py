"""Turn extracted FIR texts into the private passage files the Phase 1 benchmarks read (authorised machine only).

    python bench/make_passages.py --texts <private folder of .txt from checklist/extract_texts.py> \
        --salt <secret recorded off-repo> --out <private folder outside the repository>

Writes, all into --out (refused inside the repository):
  passages.jsonl    {doc, id, lang, source}: input to run_baselines.py
  pairs_todo.jsonl  the same with an empty "english": a reviewer writes the correct English for each passage,
                    which makes the pairs file for evaluate_gates.py and evaluate_symbolic.py
  doc_ids.txt       one pseudonymous document id per line: input to `python -m spandan_bench.splits`
  doc_map.json      file name -> pseudonymous id; never leaves this machine

Passages are cut with SPANDAN's own segmenter (spandan.intake.segment), so the benchmark sees the passages the app
would see. The document id is a keyed hash of the file name: stable across runs with the same salt, and not
reversible without it. The language is the majority script of the passage (Gujarati, Devanagari, else English).
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from spandan.intake import segment  # noqa: E402
from spandan_bench.runner import private_path  # noqa: E402


def language(text):
    counts = Counter('gu' if '઀' <= ch <= '૿' else 'hi' if 'ऀ' <= ch <= 'ॿ' else
                     'en' if ch.isascii() and ch.isalpha() else None for ch in text)
    counts.pop(None, None)
    return counts.most_common(1)[0][0] if counts else None


def pseudonym(name, salt):
    return 'D' + hashlib.sha256(f'{salt}:{name}'.encode()).hexdigest()[:10]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--texts', required=True)
    parser.add_argument('--salt', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--min-letters', type=int, default=12, help='skip passages shorter than this (form lines)')
    args = parser.parse_args()
    out = private_path(Path(args.out) / 'passages.jsonl').parent
    out.mkdir(parents=True, exist_ok=True)
    mapping, rows = {}, []
    for path in sorted(Path(args.texts).glob('*.txt')):
        doc = mapping.setdefault(path.name, pseudonym(path.name, args.salt))
        text = path.read_text(encoding='utf-8')
        for passage in segment([(1, text)]):
            source = passage['source'].strip()
            lang = language(source)
            if lang and sum(ch.isalpha() for ch in source) >= args.min_letters:
                rows.append({'doc': doc, 'id': passage['id'], 'lang': lang, 'source': source})
    with (out / 'passages.jsonl').open('w', encoding='utf-8') as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
    with (out / 'pairs_todo.jsonl').open('w', encoding='utf-8') as f:
        f.writelines(json.dumps({**r, 'english': ''}, ensure_ascii=False) + '\n' for r in rows)
    (out / 'doc_ids.txt').write_text(''.join(f'{d}\n' for d in sorted(set(mapping.values()))), encoding='utf-8')
    (out / 'doc_map.json').write_text(json.dumps(mapping, indent=1, ensure_ascii=False), encoding='utf-8')
    print(f'{len(mapping)} documents, {len(rows)} passages '
          f'({dict(Counter(r["lang"] for r in rows))}) written to {out}')


if __name__ == '__main__':
    main()
