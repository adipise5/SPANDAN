"""Correction harvester, proposal ledger and learned-rule overlay (Phase 2, O3: self-improvement under a gate).

    python -m spandan.learning harvest --data <data folder> --out <private.jsonl> --salt <secret> [--frozen <manifest>]
                                       [--with-text] [--summary <aggregate.json>]
    python -m spandan.learning ledger verify --ledger <ledger.jsonl>
    python -m spandan.learning apply --ledger <ledger.jsonl> --seq N      # a human makes an accepted proposal live
    python -m spandan.learning curve --ledger <ledger.jsonl>

The loop has four steps, and only the last one changes what SPANDAN does:

1. harvest   Officer corrections already in the case database become labelled records: a `false_alarm` feedback on a
             held passage is a clean label, a `possible_escape` (or read-back / downstream conflict) on a released
             passage is an escape label, reviews give transcription corrections and language overrides. By default a
             record holds features only (check names, layers, verdict, language, the recorded L2 contradiction score,
             salted hashes); no case text, no officer name. `--with-text` adds identifier-masked text, still private:
             masking removes phone, ID, account, vehicle, e-mail and date-of-birth patterns but not names or places,
             so every such record is marked `needs_human_deid` and must be reviewed by a person before it becomes a
             fixture. The private file is refused inside the repository; `--summary` writes counts only.
2. propose   bench/learn.py turns records into proposals: a new CONTRADICTION_LIMIT from labelled L2 scores, or new
             marker terms that a person wrote down from the corrections.
3. accept    bench/learn.py evaluates each proposal on development data only (`tuning_ids` refuses frozen-test
             documents). A proposal is accepted only if critical escapes do not rise in total or for any error type,
             and something strictly improves. Every proposal, accepted or rejected, is appended to a hash-chained
             ledger with its evaluation.
4. apply     A person runs `apply` for one accepted ledger entry. That writes spandan/learned.json; the rules read it
             at import and RULES_VERSION gains '+learned-<digest>', so every run record names the overlay it used.
             Removing the file restores the shipped rules.
"""

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OVERLAY = HERE / 'learned.json'
GENESIS = 'genesis'
LANGUAGES = ('hi', 'gu', 'en')  # the order of the three alternations in rules.MARKERS
ESCAPE_KINDS = ('possible_escape', 'readback_conflict', 'downstream_conflict')
L2_CHECK = 'Cross-translation consistency'


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


# ---------------------------------------------------------------- overlay (read by rules.py and validation.py at import)

def overlay(path=None):
    """The applied overlay as {'markers': {category: {lang: [terms]}}, 'contradiction_limit': float|None, 'digest'},
    or None when no overlay is applied. A malformed file raises: a half-read overlay must not run silently."""
    path = Path(path or OVERLAY)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    body = {'markers': data.get('markers', {}), 'contradiction_limit': data.get('contradiction_limit')}
    if data.get('digest') != _sha(_canonical(body)):
        raise ValueError(f'{path}: overlay digest does not match its content; re-run `python -m spandan.learning apply`.')
    for category, by_lang in body['markers'].items():
        if not set(by_lang) <= set(LANGUAGES):
            raise ValueError(f'{path}: marker languages must be among {LANGUAGES}')
    limit = body['contradiction_limit']
    if limit is not None and not 0.5 <= float(limit) <= 0.99:
        raise ValueError(f'{path}: contradiction_limit {limit} is outside 0.5-0.99')
    return {**body, 'digest': data['digest']}


def extend_markers(markers, extra):
    """rules.MARKERS with extra terms appended to the matching language alternation (new dict; inputs unchanged)."""
    out = dict(markers)
    for category, by_lang in (extra or {}).items():
        current = list(out.get(category, ('', '', '')))
        for lang, terms in by_lang.items():
            index = LANGUAGES.index(lang)
            known = set(current[index].split('|')) if current[index] else set()
            added = [t for t in terms if t not in known]
            current[index] = '|'.join(filter(None, [current[index], *added]))
        out[category] = tuple(current)
    return out


def write_overlay(body, path=None):
    body = {'markers': body.get('markers', {}), 'contradiction_limit': body.get('contradiction_limit')}
    path = Path(path or OVERLAY)
    path.write_text(json.dumps({**body, 'digest': _sha(_canonical(body))}, indent=1, ensure_ascii=False) + '\n',
                    encoding='utf-8')
    overlay(path)  # validates what was written
    return path


# ------------------------------------------------------------------------------------------------ ledger (hash chain)

class Ledger:
    """Append-only JSONL of proposals and their evaluations; each line's hash covers the previous line's hash."""

    def __init__(self, path):
        self.path = Path(path)

    def entries(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines() if line.strip()]

    def verify(self):
        prev = GENESIS
        for number, entry in enumerate(self.entries(), 1):
            body = {k: v for k, v in entry.items() if k != 'hash'}
            if entry.get('seq') != number or entry.get('prev') != prev or entry.get('hash') != _sha(_canonical(body)):
                return {'ok': False, 'entries': number - 1, 'first_break': number}
            prev = entry['hash']
        return {'ok': True, 'entries': len(self.entries()), 'head': prev}

    def append(self, kind, proposal, evaluation, decision, reason):
        check = self.verify()
        if not check['ok']:
            raise ValueError(f'{self.path}: ledger chain broken at entry {check["first_break"]}; not appending.')
        entries = self.entries()
        body = {'seq': len(entries) + 1, 'at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'kind': kind, 'proposal': proposal, 'evaluation': evaluation, 'decision': decision, 'reason': reason,
                'prev': entries[-1]['hash'] if entries else GENESIS}
        body['hash'] = _sha(_canonical(body))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a', encoding='utf-8') as handle:
            handle.write(_canonical(body) + '\n')
        return body


def apply_entry(ledger, seq, path=None):
    """Merge one accepted ledger entry into the overlay file. Refuses rejected entries and broken ledgers."""
    check = ledger.verify()
    if not check['ok']:
        raise ValueError(f'ledger chain broken at entry {check["first_break"]}')
    entry = next((e for e in ledger.entries() if e['seq'] == seq), None)
    if entry is None or entry['decision'] != 'accept':
        raise ValueError(f'entry {seq} is not an accepted proposal')
    if entry['kind'] == 'exemplar_set':  # v7.8: an accepted exemplar set becomes the live one
        from . import exemplars
        target = Path(path).with_name('exemplars.json') if path else exemplars.EXEMPLARS_FILE
        target.write_text(json.dumps(entry['proposal'], indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
        exemplars.load(target)  # validates the digest
        return target
    if entry['kind'] == 'language_review':  # v7.9: a native speaker reviewed one language's word pack
        from . import languages
        lang = languages.get(entry['proposal']['language'])
        if not lang or lang.digest() != entry['proposal']['digest']:
            raise ValueError('the language pack changed after this review; review the current pack again')
        target = Path(path).with_name('language_reviews.json') if path else languages.REVIEWS_FILE
        table = languages.reviews(target)
        table[lang.code] = {k: entry['proposal'][k] for k in ('digest', 'reviewer', 'notes')} | {'seq': entry['seq']}
        target.write_text(json.dumps({'version': languages.REGISTRY_VERSION, 'languages': table}, indent=1,
                                     ensure_ascii=False) + '\n', encoding='utf-8')
        return target
    if entry['kind'] == 'step_threshold':  # v7.5: a certified Learn-then-Test threshold for one step
        from . import calibration
        target = Path(path).with_name('thresholds.json') if path else calibration.THRESHOLDS_FILE
        table = calibration.load(target) if target.exists() else {}
        table[entry['proposal']['step']] = entry['proposal']
        target.write_text(json.dumps({'version': calibration.CALIBRATION_VERSION, 'steps': table}, indent=1) + '\n',
                          encoding='utf-8')
        return target
    current = overlay(path) or {'markers': {}, 'contradiction_limit': None}
    body = {'markers': current['markers'], 'contradiction_limit': current['contradiction_limit']}
    if entry['kind'] == 'marker_terms':
        for category, by_lang in entry['proposal']['markers'].items():
            for lang, terms in by_lang.items():
                known = body['markers'].setdefault(category, {}).setdefault(lang, [])
                known.extend(t for t in terms if t not in known)
    elif entry['kind'] == 'contradiction_limit':
        body['contradiction_limit'] = entry['proposal']['limit']
    else:
        raise ValueError(f'unknown proposal kind {entry["kind"]}')
    return write_overlay(body, path)


# --------------------------------------------------------------------------------------------------------- harvest

def _l2_score(check):
    """The contradiction value the L2 check compared with its limit (see validation.cross_translation_check)."""
    scores = check.get('scores') or []
    if len(scores) < 2:
        return None
    values = [s['contradiction'] for s in scores]
    return round(max(min(values[i], values[i + 1]) for i in range(0, len(values) - 1, 2)), 4)


def _features(result):
    """Gate features of a stored passage result; no text."""
    if not result:
        return {'verdict': None}
    last = (result.get('attempts') or [{}])[-1]
    checks = last.get('checks', [])
    failed = sorted({c['name'] for c in checks if not c.get('ok')})
    l2 = next((c for c in checks if c.get('name') == L2_CHECK), None)
    return {'verdict': result.get('verdict'), 'slot': result.get('slot'), 'attempts': len(result.get('attempts') or []),
            'failed_checks': failed, 'failed_layers': sorted({c.get('layer') for c in checks if not c.get('ok')} - {None}),
            'l2_contradiction': _l2_score(l2) if l2 else None, 'l2_ok': l2.get('ok') if l2 else None,
            'language': result.get('language'),
            'rules_version': result.get('rules_version'), 'prompt_digest': result.get('prompt_digest')}


def scrub(text):
    """Identifier masking for --with-text. Names and places are NOT removed: a person must review the output."""
    from .rules import Masker
    return Masker([]).mask(text or '')


def _result_at(conn, doc, passage, revision):
    row = conn.execute('SELECT result FROM runs WHERE document_id=? AND passage_id=? AND revision=?',
                       (doc, passage, revision)).fetchone()
    if row is None:
        row = conn.execute('SELECT result FROM passages WHERE document_id=? AND id=?', (doc, passage)).fetchone()
    return json.loads(row['result']) if row and row['result'] else None


def _frozen_docs(conn, frozen_path):
    if not frozen_path:
        return set()
    sys.path.insert(0, str(REPO / 'bench'))
    from spandan_bench.splits import load_frozen
    frozen = set(load_frozen(frozen_path)['test_ids'])
    return {row['id'] for row in conn.execute('SELECT id, case_ref, filename FROM documents')
            if {row['id'], row['case_ref'], Path(row['filename']).stem} & frozen}


def harvest(conn, salt, with_text=False, frozen_path=None):
    """Labelled correction records from one case database. Returns (records, excluded_frozen_count)."""
    if not salt or len(salt) < 8:
        raise ValueError('a private salt of at least 8 characters is required (it keeps the hashes unlinkable)')
    conn.row_factory = sqlite3.Row
    frozen = _frozen_docs(conn, frozen_path)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    key = lambda value: hashlib.sha256(f'{salt}:{value}'.encode()).hexdigest()[:16]  # noqa: E731
    records, excluded = [], 0

    def add(doc, record, text=None):
        nonlocal excluded
        if doc in frozen:
            excluded += 1
            return
        record['doc'] = key(doc)
        if with_text:
            record['text'] = {k: scrub(v) for k, v in (text or {}).items() if v}
            record['needs_human_deid'] = True
        records.append(record)

    for row in conn.execute('SELECT * FROM feedback ORDER BY created_at'):
        result = _result_at(conn, row['document_id'], row['passage_id'], row['revision'])
        features = _features(result)
        label = ('clean' if row['kind'] == 'false_alarm' and features['verdict'] not in (None, 'pass') else
                 'escape' if row['kind'] in ESCAPE_KINDS and features['verdict'] == 'pass' else None)
        text = None
        if with_text and result:
            text = {'source': result.get('masked_source'), 'detail': row['detail'],
                    'english': ((result.get('attempts') or [{}])[-1].get('translations') or {}).get('A')}
        add(row['document_id'], {'signal': 'feedback', 'kind': row['kind'], 'label': label,
                                 'label_source': 'officer', 'passage': key(f"{row['document_id']}/{row['passage_id']}"),
                                 'officer': key(row['officer']), **features}, text)

    for row in conn.execute('SELECT * FROM reviews ORDER BY created_at'):
        detail = json.loads(row['detail'])
        corrected = bool(detail.get('corrected_source'))
        features = _features(_result_at(conn, row['document_id'], row['passage_id'], row['revision']))
        # A passage held by L2 alone that the officer resolved by choosing one version or correcting the source was a
        # real disagreement: the hold caught something. Raising the limit past its score would release it.
        caught = features.get('failed_checks') == [L2_CHECK] and (row['action'] == 'choose' or corrected)
        add(row['document_id'], {'signal': 'review', 'kind': row['action'], 'label': 'caught' if caught else None,
                                 'label_source': 'officer', **features,
                                 'transcription_corrected': corrected, 'language_override': detail.get('language'),
                                 'passage': key(f"{row['document_id']}/{row['passage_id']}"),
                                 'officer': key(row['officer'])},
            {'corrected_source': detail.get('corrected_source')} if corrected else None)

    if 'claim_decisions' in tables:
        for row in conn.execute('SELECT case_id, detail FROM claim_decisions ORDER BY created_at'):
            detail = json.loads(row['detail'])
            changed = sorted(k for k in ('polarity', 'evidentiality', 'quantity', 'speaker', 'actor')
                             if detail.get(k) not in (None, ''))
            add(row['case_id'], {'signal': 'claim_decision', 'kind': detail.get('action'), 'label': None,
                                 'fields_set': changed})

    if 'evidence_revisions' in tables:
        for row in conn.execute('SELECT case_id, cause FROM evidence_revisions ORDER BY created_at'):
            add(row['case_id'], {'signal': 'evidence_revision', 'kind': row['cause'], 'label': None})
    return records, excluded


def summary(records, excluded=0):
    """Counts only; safe to share."""
    return {'records': len(records), 'excluded_frozen': excluded,
            'by_signal': dict(Counter(r['signal'] for r in records)),
            'by_kind': dict(Counter(f"{r['signal']}:{r['kind']}" for r in records)),
            'labels': dict(Counter(r['label'] for r in records if r['label'])),
            'labelled_with_l2_score': sum(1 for r in records if r['label'] and r.get('l2_contradiction') is not None),
            'documents': len({r['doc'] for r in records}),
            'with_text': sum('text' in r for r in records)}


def private_path(path):
    """Refuse to write harvested records inside the repository (they are case-derived)."""
    path = Path(path).resolve()
    if path == REPO or REPO in path.parents:
        raise ValueError(f'{path} is inside the repository; write harvested records to a private folder.')
    return path


# ------------------------------------------------------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    h = sub.add_parser('harvest')
    h.add_argument('--data', required=True)
    h.add_argument('--out', required=True)
    h.add_argument('--salt', required=True)
    h.add_argument('--frozen')
    h.add_argument('--with-text', action='store_true')
    h.add_argument('--summary')
    lg = sub.add_parser('ledger')
    lg.add_argument('action', choices=['verify', 'show'])
    lg.add_argument('--ledger', required=True)
    ap = sub.add_parser('apply')
    ap.add_argument('--ledger', required=True)
    ap.add_argument('--seq', type=int, required=True)
    cv = sub.add_parser('curve')
    cv.add_argument('--ledger', required=True)
    args = parser.parse_args(argv)

    if args.command == 'harvest':
        out = private_path(args.out)
        database = Path(args.data) / 'complaints.sqlite3'
        conn = sqlite3.connect(f'file:{database}?mode=ro', uri=True)
        records, excluded = harvest(conn, args.salt, args.with_text, args.frozen)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records), encoding='utf-8')
        report = summary(records, excluded)
        if args.summary:
            Path(args.summary).write_text(json.dumps(report, indent=1), encoding='utf-8')
        print(json.dumps(report, indent=1))
        return 0
    ledger = Ledger(args.ledger)
    if args.command == 'ledger':
        print(json.dumps(ledger.verify() if args.action == 'verify' else ledger.entries(), indent=1, ensure_ascii=False))
        return 0 if ledger.verify()['ok'] else 1
    if args.command == 'apply':
        path = apply_entry(ledger, args.seq)
        print(f'applied ledger entry {args.seq} -> {path} (digest {overlay(path)["digest"][:12]})')
        return 0
    if args.command == 'curve':
        for entry in ledger.entries():
            ev = entry['evaluation']
            print(f"{entry['seq']:3d} {entry['kind']:20s} {entry['decision']:7s} escapes {ev['before']['escapes']}"
                  f"->{ev['after']['escapes']}  false alarms {ev['before']['false_alarms']}->{ev['after']['false_alarms']}"
                  f"  (n={ev.get('n')})")
        return 0


if __name__ == '__main__':
    sys.exit(main())
