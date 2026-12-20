"""Proposal generator and acceptance test for the Phase 2 learning loop (see spandan/learning.py for the whole loop).

    # marker terms a person wrote down from harvested corrections; evaluated model-free on development pairs
    python bench/learn.py markers --proposals <terms.json> --ledger <ledger.jsonl> [--pairs <dev pairs.jsonl>]
                                  [--frozen bench/spandan_bench/frozen_test.json]
    # a new L2 contradiction limit proposed from officer-labelled, recorded L2 scores
    python bench/learn.py threshold --harvest <private harvest.jsonl> --ledger <ledger.jsonl> [--min-labels 30]
    # v7.5: calibrated p_ok and a Learn-then-Test threshold for one step (spandan/calibration.py)
    python bench/learn.py calibrate --labels <dev labels.jsonl> --step translation --ledger <ledger.jsonl>
    # v7.8: an exemplar set, from two gate runs over the same dev pairs (without and with the set)
    python bench/learn.py exemplars --set <candidate.json> --before <run.json> --after <run.json> --ledger <ledger>

terms.json: [{"category": "polarity", "lang": "gu", "terms": ["નહોતાં"], "why": "harvest: 3 polarity escapes"}, ...]

Acceptance rule (the same for every proposal): accept only if critical escapes do not rise, in total or for any
error type, and either escapes fall while false alarms do not rise, or false alarms fall while escapes stay equal.
A proposal that lowers escapes but raises false alarms is rejected and recorded as a trade for a person to decide.
Everything is appended to the hash-chained ledger, accepted or rejected, with counts only. Nothing goes live until a
person runs `python -m spandan.learning apply --ledger ... --seq N`.
"""

import argparse
import json
import sys
from contextlib import contextmanager
from pathlib import Path

import regex

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import evaluate_symbolic as symbolic  # noqa: E402
from spandan import learning, rules  # noqa: E402
from spandan_bench.splits import tuning_ids  # noqa: E402


def counts(result):
    return {'escapes': result['escape_all_critical']['k'], 'injected': result['escape_all_critical']['n'],
            'false_alarms': result['false_alarm_clean']['k'], 'clean': result['false_alarm_clean']['n'],
            'escape_by_type': {t: v['k'] for t, v in result['escape_by_type'].items()}}


def decide(before, after):
    """(decision, reason) under the acceptance rule above."""
    rises = [t for t, k in after.get('escape_by_type', {}).items() if k > before.get('escape_by_type', {}).get(t, 0)]
    if after['escapes'] > before['escapes']:
        return 'reject', f"critical escapes rise {before['escapes']} -> {after['escapes']}"
    if rises:
        return 'reject', f'critical escapes rise for {", ".join(rises)}'
    if after['escapes'] < before['escapes'] and after['false_alarms'] <= before['false_alarms']:
        return 'accept', f"critical escapes fall {before['escapes']} -> {after['escapes']}, false alarms do not rise"
    if after['escapes'] == before['escapes'] and after['false_alarms'] < before['false_alarms']:
        return 'accept', f"false alarms fall {before['false_alarms']} -> {after['false_alarms']}, escapes unchanged"
    if after['escapes'] < before['escapes']:
        return 'reject', (f"escapes fall {before['escapes']} -> {after['escapes']} but false alarms rise "
                          f"{before['false_alarms']} -> {after['false_alarms']}: a trade a person must decide")
    return 'reject', 'no measured improvement'


@contextmanager
def markers_with(extra):
    original = rules.MARKERS
    rules.MARKERS = learning.extend_markers(original, extra)
    try:
        yield
    finally:
        rules.MARKERS = original


def validate_term(term):
    if not term or not term.strip():
        raise ValueError('empty term')
    pattern = regex.compile(term, regex.I)
    if pattern.fullmatch(''):
        raise ValueError(f'term {term!r} matches the empty string')
    return term


def run_markers(args):
    pairs = [json.loads(line) for line in Path(args.pairs).read_text(encoding='utf-8').splitlines() if line.strip()]
    tuning_ids(sorted({p['doc'] for p in pairs}), args.frozen)  # raises on any frozen-test document
    proposals = json.loads(Path(args.proposals).read_text(encoding='utf-8'))
    ledger = learning.Ledger(args.ledger)
    before = counts(symbolic.evaluate(pairs, seed=args.seed))
    decisions = []
    for item in proposals:
        if item['category'] not in rules.MARKERS or item['lang'] not in learning.LANGUAGES:
            raise ValueError(f'unknown category or language in {item}')
        terms = [validate_term(t) for t in item['terms']]
        extra = {item['category']: {item['lang']: terms}}
        with markers_with(extra):
            after = counts(symbolic.evaluate(pairs, seed=args.seed))
        decision, reason = decide(before, after)
        evaluation = {'data': Path(args.pairs).name, 'n': len(pairs), 'documents': len({p['doc'] for p in pairs}),
                      'seed': args.seed, 'rules_version': rules.RULES_VERSION, 'before': before, 'after': after}
        entry = ledger.append('marker_terms', {'markers': extra, 'why': item.get('why', '')}, evaluation, decision, reason)
        decisions.append(entry)
        print(f"#{entry['seq']} {item['category']}/{item['lang']} {terms}: {decision} ({reason})")
    return decisions


def threshold_outcome(records, limit):
    """Counts at a candidate limit over officer-labelled passages whose recorded L2 score is known.

    escape: released passage an officer flagged -> still escapes if score < limit.
    caught: L2-only hold the officer resolved as a real disagreement -> becomes an escape if score < limit.
    clean:  L2-only hold an officer marked as a false alarm -> stays a false alarm if score >= limit."""
    escapes = sum(1 for r in records if r['label'] in ('escape', 'caught') and r['l2_contradiction'] < limit)
    false_alarms = sum(1 for r in records if r['label'] == 'clean' and r['l2_contradiction'] >= limit)
    return {'escapes': escapes, 'false_alarms': false_alarms, 'escape_by_type': {}}


def run_threshold(args):
    records = [json.loads(line) for line in Path(args.harvest).read_text(encoding='utf-8').splitlines() if line.strip()]
    labelled = [r for r in records if r.get('label') in ('escape', 'caught', 'clean')
                and r.get('l2_contradiction') is not None
                and (r['label'] == 'escape' or r.get('failed_checks') == [learning.L2_CHECK])]
    from spandan.validation import CONTRADICTION_LIMIT
    ledger = learning.Ledger(args.ledger)
    before = threshold_outcome(labelled, CONTRADICTION_LIMIT)
    n = {'n': len(labelled), 'documents': len({r['doc'] for r in labelled}),
         'labels': {k: sum(r['label'] == k for r in labelled) for k in ('escape', 'caught', 'clean')}}
    if len(labelled) < args.min_labels:
        entry = ledger.append('contradiction_limit', {'limit': CONTRADICTION_LIMIT}, {**n, 'before': before,
                              'after': before}, 'reject', f'insufficient labels ({len(labelled)} < {args.min_labels})')
        print(f"#{entry['seq']} {entry['reason']}")
        return entry
    scores = sorted({r['l2_contradiction'] for r in labelled})
    candidates = sorted({round((a + b) / 2, 4) for a, b in zip(scores, scores[1:])} | {CONTRADICTION_LIMIT})
    candidates = [c for c in candidates if 0.5 <= c <= 0.99]
    best = min(candidates, key=lambda c: (threshold_outcome(labelled, c)['escapes'] > before['escapes'],
                                          threshold_outcome(labelled, c)['false_alarms'],
                                          threshold_outcome(labelled, c)['escapes'], abs(c - CONTRADICTION_LIMIT)))
    after = threshold_outcome(labelled, best)
    decision, reason = decide(before, after) if best != CONTRADICTION_LIMIT else ('reject', 'current limit is best')
    entry = ledger.append('contradiction_limit', {'limit': best, 'from': CONTRADICTION_LIMIT},
                          {**n, 'before': before, 'after': after,
                           'note': 'officer labels, not adjudicated; recorded L2 scores, model not re-run'},
                          decision, reason)
    print(f"#{entry['seq']} limit {CONTRADICTION_LIMIT} -> {best}: {decision} ({reason})")
    return entry


def run_calibrate(args):
    """v7.5: fit p_ok and a Learn-then-Test threshold for one step on dev labels; accepted only if certified."""
    from spandan import calibration
    labels = [json.loads(line) for line in Path(args.labels).read_text(encoding='utf-8').splitlines() if line.strip()]
    tuning_ids(sorted({r['doc'] for r in labels if r.get('doc')}), args.frozen)  # raises on frozen-test documents
    result = calibration.fit(labels, args.step, args.alpha, args.delta, args.steps, language=args.language)
    certified = result.get('threshold') is not None
    reason = (f"threshold {result['threshold']} certified: P(risk > {result.get('alpha_step')}) <= {args.delta}"
              if certified else result.get('reason') or 'no threshold could be certified at this alpha and delta')
    ledger = learning.Ledger(args.ledger)
    entry = ledger.append('step_threshold', result, {'labels': result['labels'], 'data': Path(args.labels).name},
                          'accept' if certified else 'reject', reason)
    print(f"#{entry['seq']} {result['step']}: {entry['decision']} ({reason})")
    return entry


def run_review_language(args):
    """v7.9: record that a native speaker reviewed one language's word pack (numbers, months, markers, police
    terms; print it with `python -m spandan.languages show <code>`). The entry names the pack digest it covers, so a
    later edit to the pack needs a new review. Apply it with `python -m spandan.learning apply --seq N`."""
    from spandan import languages
    lang = languages.get(args.language)
    if not lang or not lang.has_words:
        raise SystemExit(f'{args.language}: no word pack to review (registry only); write one first')
    if not args.reviewer.strip():
        raise SystemExit('--reviewer is required (the native speaker who checked every word)')
    proposal = {'language': lang.code, 'digest': lang.digest(), 'reviewer': args.reviewer.strip(),
                'notes': args.notes or ''}
    entry = learning.Ledger(args.ledger).append(
        'language_review', proposal, {'pack': {k: len(v) for k, v in lang.pack().items()}}, 'accept',
        f'native-speaker review of the {lang.name} pack {proposal["digest"][:12]} by {proposal["reviewer"]}')
    print(f"#{entry['seq']} {lang.name} pack {proposal['digest'][:12]}: review recorded")
    return entry


def run_exemplars(args):
    """v7.8: accept a candidate exemplar set only if two benchmark aggregates over the same dev pairs (without and
    with the set, e.g. evaluate_gates.py --repair [--exemplars SET]) show critical escapes do not rise in total or for
    any type (the same rule as every other proposal)."""
    from spandan import exemplars
    candidate = exemplars.load(args.set)
    before, after = (counts(json.loads(Path(p).read_text(encoding='utf-8'))) for p in (args.before, args.after))
    if before['injected'] != after['injected'] or before['clean'] != after['clean']:
        decision, reason = 'reject', 'the two runs are not over the same pairs'
    else:
        decision, reason = decide(before, after)
    entry = learning.Ledger(args.ledger).append(
        'exemplar_set', candidate, {'before': before, 'after': after, 'examples': len(candidate['examples']),
                                    'data': [Path(args.before).name, Path(args.after).name]}, decision, reason)
    print(f"#{entry['seq']} exemplar set {candidate['digest'][:12]}: {decision} ({reason})")
    return entry


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    m = sub.add_parser('markers')
    m.add_argument('--proposals', required=True)
    m.add_argument('--ledger', required=True)
    m.add_argument('--pairs', default=str(symbolic.DEFAULT_PAIRS))
    m.add_argument('--frozen')
    m.add_argument('--seed', type=int, default=13)
    t = sub.add_parser('threshold')
    t.add_argument('--harvest', required=True)
    t.add_argument('--ledger', required=True)
    t.add_argument('--min-labels', type=int, default=30)
    c = sub.add_parser('calibrate')
    c.add_argument('--labels', required=True)
    c.add_argument('--step', required=True)
    c.add_argument('--ledger', required=True)
    c.add_argument('--alpha', type=float, default=0.02)
    c.add_argument('--delta', type=float, default=0.05)
    c.add_argument('--steps', type=int, default=4)
    c.add_argument('--frozen')
    c.add_argument('--language', help='v7.9: fit on this language only (stored as <step>:<language>)')
    r = sub.add_parser('review-language')
    r.add_argument('--language', required=True)
    r.add_argument('--reviewer', required=True)
    r.add_argument('--notes')
    r.add_argument('--ledger', required=True)
    e = sub.add_parser('exemplars')
    e.add_argument('--set', required=True)
    e.add_argument('--before', required=True)
    e.add_argument('--after', required=True)
    e.add_argument('--ledger', required=True)
    args = parser.parse_args(argv)
    return {'markers': run_markers, 'threshold': run_threshold, 'calibrate': run_calibrate,
            'exemplars': run_exemplars, 'review-language': run_review_language}[args.command](args)


if __name__ == '__main__':
    main()
