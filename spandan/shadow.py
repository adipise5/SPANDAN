"""v7.8 shadow mode: run an accepted-but-not-applied change next to production on new cases, log what it would have
decided, show nothing, and report the difference before anyone runs `learning apply`.

    python -m spandan.shadow report --data <data folder>

Candidates live in spandan/shadow/ (a maintainer copies them there from an accepted ledger entry):
    shadow/thresholds.json   a calibration table (spandan/calibration.py)
    shadow/learned.json      a marker-term overlay (spandan/learning.py)

For every translated passage the checker finishes, the pipeline re-decides the stored result with the candidate:
model-free, from the stored masked source and English, so it costs milliseconds and no model call. Production keeps
its own decision; the candidate's decision is appended to the hash-chained event log as an app event 'shadow' with
counts and decision names only (no text). Exemplar sets change model A's input, so they are shadowed offline with the
benchmark instead (bench/evaluate_gates.py --exemplars), not here.
"""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

SHADOW_DIR = Path(__file__).with_name('shadow')
SHADOW_VERSION = 'shadow-v1'


def candidates(folder=None):
    folder = Path(folder) if folder else SHADOW_DIR
    out = {}
    if (folder / 'thresholds.json').exists():
        from . import calibration
        out['thresholds'] = calibration.load(folder / 'thresholds.json')
    if (folder / 'learned.json').exists():
        from . import learning
        out['overlay'] = learning.overlay(folder / 'learned.json')
    return out


@contextmanager
def _markers(extra):
    from . import learning, rules
    original = rules.MARKERS
    rules.MARKERS = learning.extend_markers(original, extra)
    try:
        yield
    finally:
        rules.MARKERS = original


def decide(result, shadow):
    """{production, shadow, changed, reason} for one finished passage result, or None if nothing applies."""
    from . import decision, rules
    if not shadow or not result or not result.get('attempts'):
        return None
    production = (result.get('decision') or {}).get('decision')
    outcome = production
    reasons = []
    if shadow.get('overlay') and result.get('verdict') == 'pass':
        english = result['attempts'][-1].get('translations', {}).get('A')
        with _markers(shadow['overlay']['markers']):
            failed = [c['name'] for c in rules.check_anchors(result.get('masked_source', ''), english or '')
                      if not c['ok']]
        if failed:
            outcome = 'ask'
            reasons.append('candidate marker terms: ' + ', '.join(failed))
    if shadow.get('thresholds') and outcome == 'auto':
        record = decision.translation(result, shadow['thresholds'])
        if record['decision'] != 'auto':
            outcome = record['decision']
            reasons.append(f"candidate threshold: p_ok {record['p_ok']} < {record['threshold']}")
    return {'version': SHADOW_VERSION, 'production': production, 'shadow': outcome,
            'changed': outcome != production, 'reasons': reasons}


_ACTIVE = []


def active():
    """The candidates in spandan/shadow/, loaded once per process ({} when there are none)."""
    if not _ACTIVE:
        _ACTIVE.append(candidates())
    return _ACTIVE[0]


def record(conn, case_id, passage_id, result, shadow):
    from . import events
    outcome = decide(result, shadow)
    if outcome:
        events.append(conn, 'shadow', case_id, {'passage': passage_id, **outcome})
    return outcome


def report(conn):
    rows = [json.loads(r[0]) for r in conn.execute("SELECT data FROM events WHERE tbl='app' AND op='shadow'")]
    pairs = Counter(f"{r['production']}->{r['shadow']}" for r in rows)
    return {'version': SHADOW_VERSION, 'passages': len(rows), 'changed': sum(r['changed'] for r in rows),
            'transitions': dict(sorted(pairs.items())),
            'would_hold_more': sum(1 for r in rows if r['production'] == 'auto' and r['shadow'] != 'auto'),
            'would_release_more': sum(1 for r in rows if r['production'] != 'auto' and r['shadow'] == 'auto')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['report'])
    parser.add_argument('--data', default='data')
    args = parser.parse_args(argv)
    path = Path(args.data) / 'complaints.sqlite3'
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        print(json.dumps(report(conn), indent=1))
    finally:
        conn.close()


if __name__ == '__main__':
    main()
