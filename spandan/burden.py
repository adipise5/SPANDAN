"""Investigating-officer (IO) burden, measured from the case database and its Phase 2 event log (v7.1).

    python -m spandan.burden --data <data folder> --out <burden_summary.json> [--per-case <private.jsonl>]
    python -m spandan.burden compare <before_summary.json> <after_summary.json>

What is counted, per FIR case (a registered document and its witness statements):

    holds          passages the pipeline handed to the officer (verdict clarify/unresolved), per revision,
                   from the `runs` table; `holds_open` are still waiting now; by slot (statement, quantity, ...)
    decisions      the v7 per-step decision records (auto / repair / ask / pending), where present
    touches        every officer action: passage reviews, feedback, claim-graph decisions, case commands,
                   confirmed document classifications, evidence revisions with an actor
    typed          actions that needed the officer to type text (an answer, a reason, a corrected passage),
                   with the number of characters typed; `clicks` are the rest
    wait_minutes   elapsed time from a hold to the officer's review of it. This is waiting time, not effort:
                   nothing here measures how long the officer actually worked

Cross-check: officer-action counts from the tables are compared with the INSERT events the Phase 2 triggers wrote
for the same tables; a mismatch (a write that skipped the log, or a log from before Phase 2) is reported.

The shared summary holds counts only: no case text, no officer names, no case ids. `--per-case` writes the
per-case rows (with case ids) for private use on the authorised machine; do not share it.
"""

import argparse
import json
import sqlite3
import statistics
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

BURDEN_VERSION = 'burden-v1'

# Officer actions that need typed text, by table and action (everything else is a click).
_TYPED_REVIEW = {'clarify', 'unresolved', 'choose'}
_TYPED_CLAIM = {'confirm', 'correct', 'unresolved', 'prefer', 'merge', 'retry', 'add'}  # all need a typed reason
# Tables where every row is an officer action, so their INSERT events must equal their row counts.
_CHECKED_TABLES = ('reviews', 'feedback', 'claim_decisions')
_EVENT_TABLES = ('reviews', 'feedback', 'claim_decisions', 'case_commands', 'document_classifications',
                 'evidence_revisions')


def _tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _json(text):
    try:
        return json.loads(text) if text else {}
    except (TypeError, ValueError):
        return {}


def _time(text):
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    except (AttributeError, ValueError):
        return None


def _cases(conn, tables):
    """{case_id: [document ids]}: every document that is not a witness statement is a case root."""
    statements = {}
    if 'witness_statements' in tables:
        for doc, case in conn.execute('SELECT document_id, case_id FROM witness_statements'):
            statements[doc] = case
    cases = {}
    for (doc,) in conn.execute('SELECT id FROM documents ORDER BY received_at, id'):
        cases.setdefault(statements.get(doc, doc), []).append(doc)
    return cases


def _empty():
    return {'passages': 0, 'holds': 0, 'holds_open': 0, 'holds_by_slot': Counter(), 'decisions': Counter(), 'repairs': Counter(),
            'runs_by_language': Counter(), 'holds_by_language': Counter(),
            'touches': 0, 'typed': 0, 'clicks': 0, 'typed_chars': 0, 'touches_by_kind': Counter(),
            'wait_minutes': [], 'table_counts': Counter(), 'event_counts': Counter()}


def _touch(row, kind, typed_text=None):
    row['touches'] += 1
    row['touches_by_kind'][kind] += 1
    if typed_text is None:
        row['clicks'] += 1
    else:
        row['typed'] += 1
        row['typed_chars'] += len(typed_text)


def measure_case(conn, tables, case_id, docs):
    row = _empty()
    marks = ','.join('?' * len(docs))
    holds_at = {}
    for doc, passage, revision, created, result in conn.execute(
            f'SELECT document_id, passage_id, revision, created_at, result FROM runs WHERE document_id IN ({marks})',
            docs):
        result = _json(result)
        decision = (result.get('decision') or {}).get('decision')
        language = (result.get('language') or {}).get('language') or 'unknown'  # v7.9: burden per language
        row['runs_by_language'][language] += 1
        if result.get('verdict') in ('clarify', 'unresolved'):
            row['holds_by_language'][language] += 1
        if decision:
            row['decisions'][decision] += 1
        if (result.get('repair') or {}).get('rounds'):  # v7.2: the writer repaired typed defects before asking
            row['repairs']['repaired'] += 1
            row['repairs']['repaired_then_' + ('auto' if result.get('verdict') == 'pass' else
                                               'ask' if result.get('verdict') in ('clarify', 'unresolved') else
                                               'pending')] += 1
        if result.get('verdict') in ('clarify', 'unresolved'):
            row['holds'] += 1
            row['holds_by_slot'][result.get('slot') or 'unknown'] += 1
            holds_at[(doc, passage, revision)] = _time(created)
    for status, count in conn.execute(
            f'SELECT status, COUNT(*) FROM passages WHERE document_id IN ({marks}) GROUP BY status', docs):
        row['passages'] += count
        if status in ('clarify', 'unresolved'):
            row['holds_open'] += count
    for doc, passage, revision, created, action, detail in conn.execute(
            f'SELECT document_id, passage_id, revision, created_at, action, detail FROM reviews '
            f'WHERE document_id IN ({marks})', docs):
        detail = _json(detail)
        typed = (detail.get('answer') or '') + (detail.get('corrected_source') or '')
        # v7.3: confirming the pre-filled English on the case question card is a click, not typing.
        clicked = detail.get('via') == 'question_card' and detail.get('prefilled')
        _touch(row, f'review:{action}' + (':card' if detail.get('via') == 'question_card' else ''),
               typed if action in _TYPED_REVIEW and not clicked else None)
        row['table_counts']['reviews'] += 1
        start, end = holds_at.get((doc, passage, revision - 1)), _time(created)
        if start and end and end >= start:
            row['wait_minutes'].append((end - start).total_seconds() / 60)
    for kind, detail in conn.execute(f'SELECT kind, detail FROM feedback WHERE document_id IN ({marks})', docs):
        _touch(row, f'feedback:{kind}', detail or '')
        row['table_counts']['feedback'] += 1
    if 'claim_decisions' in tables:
        for (detail,) in conn.execute('SELECT detail FROM claim_decisions WHERE case_id=?', (case_id,)):
            detail = _json(detail)
            action = detail.get('action') or 'unknown'
            typed = (detail.get('reason') or '') + (detail.get('value') or '')
            _touch(row, f'claim:{action}', typed if action in _TYPED_CLAIM else None)
            row['table_counts']['claim_decisions'] += 1
    if 'case_commands' in tables:
        for (action,) in conn.execute('SELECT action FROM case_commands WHERE case_id=? AND actor IS NOT NULL',
                                      (case_id,)):
            _touch(row, f'command:{action}')
            row['table_counts']['case_commands'] += 1
    if 'document_classifications' in tables:
        for (reason,) in conn.execute(
                f'SELECT reason FROM document_classifications WHERE document_id IN ({marks}) '
                f'AND confirmed=1 AND officer IS NOT NULL', docs):
            _touch(row, 'classification', reason or None)
            row['table_counts']['document_classifications'] += 1
    if 'evidence_revisions' in tables:
        for (cause,) in conn.execute('SELECT cause FROM evidence_revisions WHERE case_id=? AND actor IS NOT NULL',
                                     (case_id,)):
            _touch(row, f'evidence:{cause}')
            row['table_counts']['evidence_revisions'] += 1
    if 'events' in tables:
        keys = list(dict.fromkeys([case_id, *docs]))
        for tbl, count in conn.execute(
                f"SELECT tbl, COUNT(*) FROM events WHERE op='INSERT' AND doc IN ({','.join('?' * len(keys))}) "
                f"AND tbl IN ({','.join('?' * len(_EVENT_TABLES))}) GROUP BY tbl", (*keys, *_EVENT_TABLES)):
            row['event_counts'][tbl] = count
    return row


def _stats(values):
    values = list(values)
    if not values:
        return {'n': 0, 'total': 0, 'mean': None, 'median': None, 'max': None}
    return {'n': len(values), 'total': round(sum(values), 2), 'mean': round(statistics.mean(values), 2),
            'median': round(statistics.median(values), 2), 'max': round(max(values), 2)}


def measure(conn):
    """Returns (summary, per_case rows). The summary holds counts only."""
    tables = _tables(conn)
    if 'documents' not in tables:
        raise SystemExit('No SPANDAN case database here (no documents table).')
    rows, mismatches = [], 0
    for case_id, docs in _cases(conn, tables).items():
        row = measure_case(conn, tables, case_id, docs)
        row['event_log_consistent'] = (None if 'events' not in tables else
                                       all(row['table_counts'][t] == row['event_counts'][t] for t in _CHECKED_TABLES))
        mismatches += row['event_log_consistent'] is False
        rows.append({'case_id': case_id, 'documents': len(docs), **row})
    per_fir = {key: _stats(r[key] for r in rows)
               for key in ('passages', 'holds', 'holds_open', 'touches', 'typed', 'clicks', 'typed_chars')}
    waits = [w for r in rows for w in r['wait_minutes']]
    total = lambda key: sum((r[key] for r in rows), Counter())  # noqa: E731
    summary = {
        'version': BURDEN_VERSION, 'cases': len(rows), 'documents': sum(r['documents'] for r in rows),
        'per_fir': per_fir,
        'holds_per_100_passages': (round(100 * per_fir['holds']['total'] / per_fir['passages']['total'], 2)
                                   if per_fir['passages']['total'] else None),
        'holds_by_slot': dict(sorted(total('holds_by_slot').items())),
        'decisions': dict(sorted(total('decisions').items())),
        'repairs': dict(sorted(total('repairs').items())),
        'runs_by_language': dict(sorted(total('runs_by_language').items())),
        'holds_by_language': dict(sorted(total('holds_by_language').items())),
        'touches_by_kind': dict(sorted(total('touches_by_kind').items())),
        'wait_minutes': {**_stats(waits), 'note': 'elapsed time from hold to review, not officer effort'},
        'event_log': {'checked_tables': list(_CHECKED_TABLES),
                      'cases_inconsistent': mismatches if 'events' in tables else None},
    }
    for r in rows:
        for key in ('holds_by_slot', 'decisions', 'repairs', 'touches_by_kind', 'table_counts', 'event_counts',
                    'runs_by_language', 'holds_by_language'):
            r[key] = dict(r[key])
        r['wait_minutes'] = [round(w, 2) for w in r['wait_minutes']]
    return summary, rows


def compare(before, after):
    """Per-FIR mean change for each burden count (after - before), and the relative change where defined."""
    out = {}
    for key in ('holds', 'touches', 'typed', 'clicks', 'typed_chars'):
        b, a = before['per_fir'][key]['mean'], after['per_fir'][key]['mean']
        out[key] = {'before': b, 'after': a,
                    'change': None if a is None or b is None else round(a - b, 2),
                    'relative': None if not b or a is None else round((a - b) / b, 4)}
    out['cases'] = {'before': before['cases'], 'after': after['cases']}
    if before['cases'] != after['cases']:
        out['warning'] = 'different case counts: compare runs over the same cases'
    return out


def _connect(folder):
    path = Path(folder) / 'complaints.sqlite3'
    if not path.exists():
        raise SystemExit(f'No case database at {path}')
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)  # read only: measuring never writes
    return conn


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == 'compare':
        parser = argparse.ArgumentParser(prog='spandan.burden compare')
        parser.add_argument('before')
        parser.add_argument('after')
        args = parser.parse_args(argv[1:])
        before, after = (json.loads(Path(p).read_text(encoding='utf-8')) for p in (args.before, args.after))
        print(json.dumps(compare(before, after), indent=1))
        return
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', default='data')
    parser.add_argument('--out', help='write the shareable summary (counts only) here')
    parser.add_argument('--per-case', help='write private per-case rows (with case ids) here; do not share')
    args = parser.parse_args(argv)
    conn = _connect(args.data)
    try:
        summary, rows = measure(conn)
    finally:
        conn.close()
    text = json.dumps(summary, indent=1, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + '\n', encoding='utf-8')
    if args.per_case:
        with open(args.per_case, 'w', encoding='utf-8') as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + '\n')
    print(text)


if __name__ == '__main__':
    main()
