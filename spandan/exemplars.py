"""v7.8 exemplar memory: officer-corrected, person-de-identified translation examples shown to model A as few-shot
examples for similar passages (design section 7, loop L2).

    python -m spandan.exemplars build --input <curated.jsonl> --out <candidate_set.json> [--frozen <manifest>]
    python -m spandan.exemplars show [--set spandan/exemplars.json]

curated.jsonl: one row per example, written by a person from harvested corrections (spandan/learning.py
`harvest --with-text`, whose rows are marked needs_human_deid):
    {"doc": "...", "lang": "gu", "source": "...", "english": "...", "deidentified_by": "<name or role>"}

Rules. A row without `deidentified_by` is refused (the masker does not remove names or places). Frozen-test documents
are refused. A candidate set is evaluated with `bench/evaluate_gates.py --exemplars <set>` before and after, and
accepted through `bench/learn.py exemplars` only if critical escapes do not rise in total or for any type; nothing
goes live until a maintainer runs `python -m spandan.learning apply` (which writes spandan/exemplars.json). The set
digest is recorded on every passage that used it, so replay and audit know exactly which examples were shown.
No exemplar set is shipped.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

EXEMPLAR_VERSION = 'exemplars-v1'
EXEMPLARS_FILE = Path(__file__).with_name('exemplars.json')
TOP_K = 2
MIN_SIMILARITY = 0.2
MAX_CHARS = 600


def _grams(text, n=3):
    text = ' '.join((text or '').split()).casefold()
    return {text[i:i + n] for i in range(max(1, len(text) - n + 1))}


def similarity(a, b):
    ga, gb = _grams(a), _grams(b)
    return len(ga & gb) / len(ga | gb) if ga and gb else 0.0


def digest(examples):
    body = json.dumps(sorted(examples, key=lambda e: e['id']), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def build(rows, frozen_docs=()):
    examples = []
    for n, row in enumerate(rows, 1):
        if not str(row.get('deidentified_by') or '').strip():
            raise ValueError(f'row {n}: no deidentified_by; a person must de-identify every example first')
        if row.get('doc') in frozen_docs:
            raise ValueError(f'row {n}: frozen-test document {row["doc"]} cannot be an example')
        if row.get('lang') not in ('gu', 'hi', 'mr', 'mul'):
            raise ValueError(f'row {n}: unsupported language {row.get("lang")!r}')
        source, english = row['source'].strip(), row['english'].strip()
        if not source or not english or len(source) > MAX_CHARS or len(english) > 2 * MAX_CHARS:
            raise ValueError(f'row {n}: empty or too long')
        examples.append({'id': hashlib.sha256(f'{row["lang"]}|{source}'.encode()).hexdigest()[:16],
                         'lang': row['lang'], 'source': source, 'english': english})
    unique = list({e['id']: e for e in examples}.values())
    return {'version': EXEMPLAR_VERSION, 'digest': digest(unique), 'examples': unique}


def load(path=None):
    path = Path(path) if path else EXEMPLARS_FILE
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('digest') != digest(data.get('examples', [])):
        raise ValueError(f'{path}: exemplar set digest does not match its content; apply it again.')
    return data


def select(exemplar_set, source, lang, k=TOP_K):
    """The k most similar examples in the same language (character 3-gram Jaccard >= MIN_SIMILARITY)."""
    if not exemplar_set:
        return []
    scored = sorted(((similarity(source, e['source']), e) for e in exemplar_set['examples'] if e['lang'] == lang),
                    key=lambda pair: (-pair[0], pair[1]['id']))
    return [e for score, e in scored[:k] if score >= MIN_SIMILARITY]


_ACTIVE = []


def active():
    """The applied exemplar set (loaded once per process), or None."""
    if not _ACTIVE:
        _ACTIVE.append(load())
    return _ACTIVE[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    b = sub.add_parser('build')
    b.add_argument('--input', required=True)
    b.add_argument('--out', required=True)
    b.add_argument('--frozen')
    s = sub.add_parser('show')
    s.add_argument('--set', default=str(EXEMPLARS_FILE))
    args = parser.parse_args(argv)
    if args.command == 'show':
        data = load(args.set)
        print(json.dumps({'examples': len(data['examples']), 'digest': data['digest']} if data else None))
        return
    frozen = set(json.loads(Path(args.frozen).read_text(encoding='utf-8')).get('test_ids', [])) if args.frozen else ()
    rows = [json.loads(line) for line in Path(args.input).read_text(encoding='utf-8').splitlines() if line.strip()]
    try:
        result = build(rows, frozen)
    except ValueError as error:
        sys.exit(f'Refusing: {error}')
    Path(args.out).write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f"{len(result['examples'])} examples, digest {result['digest'][:12]}")


if __name__ == '__main__':
    main()
