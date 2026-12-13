"""Replay a case from its records and report every difference (Phase 2, O1).

    python -m spandan.replay --data <data folder> --case <case id>            # rules only, no model
    python -m spandan.replay --data <data folder> --case <case id> --models   # also re-run the model checks

Rules replay (always, offline): for every passage attempt the stored record is checked against today's code:
  - versions: validator, rules and prompt version, and the prompt registry digest, recorded vs current;
  - L0 and L1: the deterministic checks are recomputed on the recorded masked source and the recorded English and
    compared check by check with the stored outcome. A difference means the rules changed since the record was made
    (or the record was altered); either way the record's verdict is no longer what today's code would give.
Model replay (--models): the passage is run again through the full Validator with the local models. With the app's
response cache attached (data/model_cache.sqlite3) identical requests are answered from the cache, so a replay on
the same model builds reproduces the record exactly; each new call's request hash is compared with the recorded
call of the same role, which locates a prompt or input drift to the step where it happened.

Output: JSON with one entry per passage and a summary; no case text unless --text.
"""

import argparse
import json
import sqlite3
from pathlib import Path

PATH_A = 'Path A · '


def _rule_checks(source, english, context):
    from .rules import check_anchors
    from .validation import _structure, protective_checks
    return {c['name']: bool(c['ok']) for c in (*_structure(source, english, 'P', 'P'), *check_anchors(source, english),
                                               *protective_checks(source, english, context))}


def _recorded_rule_checks(attempt):
    out = {}
    for check in attempt.get('checks', []):
        if check.get('layer') in ('L0', 'L1') and check['name'].startswith(PATH_A):
            out[check['name'][len(PATH_A):]] = bool(check['ok'])
    return out


def _versions(result):
    from .models import PROMPT_VERSION
    from .prompts import registry_digest
    from .rules import RULES_VERSION
    from .validation import VALIDATOR_VERSION
    now = {'validator_version': VALIDATOR_VERSION, 'rules_version': RULES_VERSION, 'prompt_version': PROMPT_VERSION,
           'prompt_digest': registry_digest()}
    return {k: {'recorded': result.get(k), 'current': v, 'same': result.get(k) == v} for k, v in now.items()}


def replay_rules(result):
    """[{attempt, same, differences}] for the deterministic checks of each stored attempt."""
    out = []
    source = result.get('masked_source') or ''
    for attempt in result.get('attempts', []):
        english = (attempt.get('translations') or {}).get('A')
        recorded = _recorded_rule_checks(attempt)
        if english is None or not recorded:
            continue
        current = _rule_checks(source, english, result.get('context'))
        differences = [{'check': name, 'recorded': recorded.get(name), 'current': current.get(name)}
                       for name in sorted(set(recorded) | set(current))
                       if name in recorded and recorded.get(name) != current.get(name)]
        new_checks = sorted(set(current) - set(recorded))
        out.append({'attempt': attempt.get('number'), 'same': not differences, 'differences': differences,
                    'checks_added_since': new_checks})
    return out


def replay_models(row, result, models):
    """Re-run the passage through the Validator; compare verdict, English and per-role request hashes."""
    from .rules import Masker
    from .validation import Validator
    passage = {'id': row['id'], 'effective_source': row['effective_source'], 'start': row['start'],
               'end': row['end'], 'page': row['page'], 'ocr': bool(row['ocr']), 'ordinal': row['ordinal'],
               'officer_language': row['officer_language'], 'document_hash': row['document_hash'],
               'language_override': row['language_override']}
    fresh = Validator(models).check(passage, Masker([row['effective_source']]), result.get('context') or [],
                                    row['officer_language'])
    recorded_calls = [c for a in result.get('attempts', []) for c in a.get('calls', [])]
    fresh_calls = [c for a in fresh.get('attempts', []) for c in a.get('calls', [])]
    drift = []
    for i, (old, new) in enumerate(zip(recorded_calls, fresh_calls)):
        if old.get('role') != new.get('role') or (old.get('request_hash') and old.get('request_hash') != new.get('request_hash')):
            drift.append({'call': i, 'role': old.get('role'), 'new_role': new.get('role'),
                          'request_changed': old.get('request_hash') != new.get('request_hash')})
    return {'verdict': {'recorded': result.get('verdict'), 'replayed': fresh.get('verdict')},
            'same_verdict': result.get('verdict') == fresh.get('verdict'),
            'same_english': result.get('checked_english') == fresh.get('checked_english'),
            'calls': {'recorded': len(recorded_calls), 'replayed': len(fresh_calls)},
            'cached_calls': sum(bool(c.get('cached')) for c in fresh_calls), 'drift': drift[:20]}


def replay_case(conn, case_id, models=None):
    conn.row_factory = sqlite3.Row
    doc_ids = [case_id] + [r[0] for r in conn.execute('SELECT document_id FROM witness_statements WHERE case_id=?',
                                                      (case_id,))]
    passages = []
    for doc_id in doc_ids:
        doc = conn.execute('SELECT sha256, officer_language FROM documents WHERE id=?', (doc_id,)).fetchone()
        for row in conn.execute('SELECT * FROM passages WHERE document_id=? AND result IS NOT NULL ORDER BY ordinal',
                                (doc_id,)):
            result = json.loads(row['result'])
            if not result.get('attempts'):
                continue
            entry = {'document_id': doc_id, 'passage_id': row['id'], 'status': row['status'],
                     'versions': _versions(result), 'rules': replay_rules(result)}
            if models is not None:
                full = {**dict(row), 'officer_language': doc['officer_language'], 'document_hash': doc['sha256']}
                try:
                    entry['models'] = replay_models(full, result, models)
                except Exception as error:  # a replay failure is reported, never hidden
                    entry['models'] = {'error': type(error).__name__}
            passages.append(entry)
    summary = {
        'passages': len(passages),
        'rule_differences': sum(not a['same'] for p in passages for a in p['rules']),
        'version_changes': sorted({k for p in passages for k, v in p['versions'].items() if not v['same']}),
    }
    if models is not None:
        summary.update(verdict_changes=sum(not p['models'].get('same_verdict', False) for p in passages),
                       english_changes=sum(not p['models'].get('same_english', False) for p in passages))
    return {'case_id': case_id, 'summary': summary, 'passages': passages}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', default='data')
    parser.add_argument('--case', required=True)
    parser.add_argument('--models', action='store_true', help='also re-run the model checks (local Ollama)')
    args = parser.parse_args(argv)
    conn = sqlite3.connect(Path(args.data) / 'complaints.sqlite3')
    models = None
    if args.models:
        from .models import LocalModels, ResponseCache
        models = LocalModels()
        cache = Path(args.data) / 'model_cache.sqlite3'
        if cache.exists():
            models.cache = ResponseCache(cache)
    report = replay_case(conn, args.case, models)
    print(json.dumps(report, indent=1))
    raise SystemExit(0 if not report['summary']['rule_differences'] and
                     not report['summary'].get('verdict_changes') else 1)


if __name__ == '__main__':
    main()
