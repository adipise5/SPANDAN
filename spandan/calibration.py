"""v7.5 calibrated per-step confidence (p_ok) and Learn-then-Test thresholds.

    python -m spandan.calibration fit --labels <dev labels.jsonl> --step translation --out <thresholds.json> \
        [--alpha 0.02 --delta 0.05 --steps 4] [--frozen bench/spandan_bench/frozen_test.json]
    python -m spandan.calibration show --thresholds <thresholds.json>

Labels: one JSON object per step output from the DEV split, {"doc", "step", "signals": {...}, "critical_error":
true|false}, for example the private rows of `bench/evaluate_gates.py` (which write the decision signals) with
critical_error = injected error that passed or clean text that is wrong.

1. p_ok. A logistic model over the decision signals (spandan/decision.py) estimates the probability that the output
   has no critical error. Fitted with L2 regularisation by gradient descent; no third-party library. Reported with
   Brier score and expected calibration error (10 bins) on the same dev labels (in-sample: optimistic).
2. Threshold. Learn-then-Test (Angelopoulos et al., 2021) with fixed-sequence testing: candidate thresholds from the
   strictest down; for each, the outputs that would be released automatically (p_ok >= threshold) and the critical
   errors among them; the null "risk > alpha_step" is rejected when the exact binomial tail
   P(Bin(n_eff, alpha_step) <= k) <= delta. Testing stops at the first threshold that is not rejected; the loosest
   rejected one is chosen. n_eff divides by the design effect for outputs clustered within FIRs. alpha_step =
   alpha / steps (Bonferroni split of the end-to-end budget across steps). With too few labels no threshold is
   certified and the step keeps its hard rules only (threshold null): automation never grows on thin evidence.
3. Use. Applied only through the same ledger and `apply` as other learned changes (spandan/learning.py). A threshold
   can only add holds to translation (every hard rule must still pass); for steps without hard rules (reader,
   claims) it is what allows `auto`. It applies only to the signal version and model digests it was fitted on.
"""

import argparse
import collections
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

CALIBRATION_VERSION = 'calibration-v1'
FEATURES = ('checks_failed', 'attempts', 'repair_rounds', 'nli_contradiction', 'agree', 'mt_contradiction',
            'xnli_contradiction')
THRESHOLDS_FILE = Path(__file__).with_name('thresholds.json')


def features(signals, repair_rounds=0):
    """Fixed-order feature vector from a decision record's signals. Missing values become neutral defaults."""
    s = signals or {}
    return [1.0,
            float(s.get('checks_failed') or 0),
            float(max(0, (s.get('attempts') or 1) - 1)),
            float(repair_rounds or s.get('repair_rounds') or 0),
            float(s.get('nli_contradiction') or 0.0),
            1.0 if s.get('agree') is None else float(bool(s.get('agree'))),
            float(s.get('mt_contradiction') or 0.0),
            float(s.get('xnli_contradiction') or 0.0)]


def _sigmoid(z):
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))


def fit_logistic(rows, labels, l2=1.0, rounds=3000, rate=0.1):
    """Weights for p(ok) = sigmoid(w . x). labels: 1 = no critical error."""
    w = [0.0] * len(rows[0])
    n = len(rows)
    for _ in range(rounds):
        grad = [l2 * wi / n for wi in w]
        grad[0] = 0.0
        for x, y in zip(rows, labels):
            err = _sigmoid(sum(a * b for a, b in zip(w, x))) - y
            for j, xj in enumerate(x):
                grad[j] += err * xj / n
        w = [wi - rate * g for wi, g in zip(w, grad)]
    return w


def predict(weights, x):
    return _sigmoid(sum(a * b for a, b in zip(weights, x)))


def brier(probs, labels):
    return sum((p - y) ** 2 for p, y in zip(probs, labels)) / len(labels)


def ece(probs, labels, bins=10):
    total, n = 0.0, len(labels)
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, p in enumerate(probs) if lo <= p < hi or (b == bins - 1 and p == 1.0)]
        if idx:
            confidence = sum(probs[i] for i in idx) / len(idx)
            accuracy = sum(labels[i] for i in idx) / len(idx)
            total += len(idx) / n * abs(confidence - accuracy)
    return total


def binomial_cdf(k, n, p):
    """P(Bin(n, p) <= k), exact, in log space (n may be fractional after the design effect: rounded down)."""
    n = int(n)
    if n <= 0:
        return 1.0
    if k >= n:
        return 1.0
    total = 0.0
    for i in range(0, int(k) + 1):
        total += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                          + i * math.log(p) + (n - i) * math.log1p(-p))
    return min(1.0, total)


def design_effect(errors_by_doc):
    """Kish design effect for clustered binary outcomes: 1 + (m_bar - 1) * ICC, ICC by ANOVA estimator, floor 1."""
    groups = [g for g in errors_by_doc.values() if g]
    n = sum(len(g) for g in groups)
    if len(groups) < 2 or n <= len(groups):
        return 1.0
    mean = sum(sum(g) for g in groups) / n
    m_bar = n / len(groups)
    between = sum(len(g) * (sum(g) / len(g) - mean) ** 2 for g in groups) / (len(groups) - 1)
    within = sum(sum((y - sum(g) / len(g)) ** 2 for y in g) for g in groups) / (n - len(groups))
    m0 = (n - sum(len(g) ** 2 for g in groups) / n) / (len(groups) - 1)
    icc = (between - within) / (between + (m0 - 1) * within) if between + (m0 - 1) * within > 0 else 0.0
    return max(1.0, 1 + (m_bar - 1) * max(0.0, icc))


def learn_then_test(items, alpha_step, delta, grid=None):
    """items: [(p_ok, critical_error: bool, doc)]. Returns {threshold or None, tested: [...]}. Fixed-sequence LTT.

    The sequence starts at the strictest threshold that releases enough outputs to be certifiable at all with zero
    errors (n >= log(delta) / log(1 - alpha_step)). That start depends only on the p_ok values, never on the labels,
    so the fixed-sequence guarantee holds; starting stricter would only stop at once on too few outputs."""
    needed = math.ceil(math.log(delta) / math.log(1 - alpha_step))
    values = sorted({p for p, _, _ in items}, reverse=True)
    grid = grid or [t for t in values if sum(p >= t for p, _, _ in items) >= needed]
    tested, chosen = [], None
    for threshold in grid:
        released = [(e, d) for p, e, d in items if p >= threshold]
        by_doc = defaultdict(list)
        for e, d in released:
            by_doc[d].append(int(e))
        n, k = len(released), sum(e for e, _ in released)
        deff = design_effect(by_doc)
        n_eff = n / deff
        k_eff = k / deff
        p_value = binomial_cdf(math.floor(k_eff), n_eff, alpha_step)
        rejected = n > 0 and p_value <= delta
        tested.append({'threshold': round(threshold, 6), 'released': n, 'errors': k, 'design_effect': round(deff, 3),
                       'p_value': round(p_value, 6), 'certified': rejected})
        if not rejected:
            break
        chosen = threshold
    return {'threshold': chosen, 'needed_for_zero_errors': needed, 'tested': tested}


def fit(labels, step, alpha=0.02, delta=0.05, steps=4, frozen=None, language=None):
    # Only outputs that passed every hard rule can be released, so only they are calibrated; rows whose label is
    # unknown (a repaired English nobody has adjudicated) are left out.
    rows = [r for r in labels if r.get('step') == step and r.get('passed_rules', True)
            and r.get('critical_error') is not None and (language is None or r.get('lang') == language)]
    # v7.9: a threshold fitted with --language is stored as '<step>:<language>' and used only for that language;
    # a pooled fit records which languages its labels came from, and decision.translation asks the officer for a
    # language that is not among them (a threshold certified on Gujarati says nothing about Tamil).
    key = f'{step}:{language}' if language else step
    languages = dict(sorted(collections.Counter(r.get('lang') or 'unknown' for r in rows).items()))
    if frozen:
        frozen_docs = set(json.loads(Path(frozen).read_text(encoding='utf-8')).get('test_ids', []))
        if any(r.get('doc') in frozen_docs for r in rows):
            raise SystemExit('Refusing: the labels contain frozen-test documents (tuning never sees them).')
    if len(rows) < 30:
        return {'version': CALIBRATION_VERSION, 'step': key, 'labels': len(rows), 'threshold': None,
                'languages': languages, 'reason': f'{len(rows)} labels; at least 30 are needed to fit anything'}
    x = [features(r.get('signals'), r.get('repair_rounds', 0)) for r in rows]
    y = [0 if r['critical_error'] else 1 for r in rows]
    weights = [round(w, 6) for w in fit_logistic(x, y)]  # thresholds are tested on the weights that are stored
    probs = [round(predict(weights, xi), 4) for xi in x]  # and on p_ok as the app rounds it
    alpha_step = alpha / steps
    result = learn_then_test([(p, bool(r['critical_error']), r.get('doc')) for p, r in zip(probs, rows)],
                             alpha_step, delta)
    return {'version': CALIBRATION_VERSION, 'step': key, 'labels': len(rows), 'languages': languages,
            'documents': len({r.get('doc') for r in rows}), 'features': list(FEATURES),
            'weights': weights, 'alpha': alpha, 'alpha_step': alpha_step, 'delta': delta,
            'steps': steps, 'threshold': result['threshold'], 'needed_for_zero_errors': result['needed_for_zero_errors'],
            'tested': result['tested'][:50],
            'brier_in_sample': round(brier(probs, y), 4), 'ece_in_sample': round(ece(probs, y), 4),
            'note': 'dev split only; in-sample calibration metrics are optimistic; re-check end to end on the '
                    'frozen test before any claim'}


def load(path=None):
    path = Path(path) if path else THRESHOLDS_FILE
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    return data.get('steps', data)


def entry(step, language=None, table=None):
    """The applied calibration for a step: the per-language one ('translation:ta') if there is one, else pooled."""
    table = table if table is not None else load()
    found = table.get(f'{step}:{language}') if language else None
    return found if found and found.get('weights') else table.get(step)


def covers(step, language, table=None):
    """None when the step has no calibration at all (v7.5 behaviour: uncalibrated); True when a calibration applies
    to this language; False when there is one, but it was fitted without any labels in this language."""
    table = table if table is not None else load()
    scoped = table.get(f'{step}:{language}') if language else None
    if scoped and scoped.get('weights'):
        return True
    pooled = table.get(step)
    if not pooled or not pooled.get('weights'):
        return None
    seen = pooled.get('languages')
    return True if seen is None or language is None else bool(seen.get(language))


def p_ok(step, signals, repair_rounds=0, table=None, language=None):
    """(p_ok, threshold) for a step, or (None, None) when that step has no applied calibration."""
    entry_ = entry(step, language, table)
    if not entry_ or not entry_.get('weights'):
        return None, None
    return round(predict(entry_['weights'], features(signals, repair_rounds)), 4), entry_.get('threshold')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    f = sub.add_parser('fit')
    f.add_argument('--labels', required=True)
    f.add_argument('--step', required=True)
    f.add_argument('--out', required=True)
    f.add_argument('--alpha', type=float, default=0.02)
    f.add_argument('--delta', type=float, default=0.05)
    f.add_argument('--steps', type=int, default=4, help='steps sharing the end-to-end alpha (Bonferroni)')
    f.add_argument('--frozen')
    f.add_argument('--language', help='fit on this language only; stored as <step>:<language>')
    s = sub.add_parser('show')
    s.add_argument('--thresholds', default=str(THRESHOLDS_FILE))
    args = parser.parse_args(argv)
    if args.command == 'show':
        print(json.dumps(load(args.thresholds), indent=1))
        return
    labels = [json.loads(line) for line in Path(args.labels).read_text(encoding='utf-8').splitlines() if line.strip()]
    result = fit(labels, args.step, args.alpha, args.delta, args.steps, args.frozen, args.language)
    Path(args.out).write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')
    print(json.dumps({k: result.get(k) for k in ('step', 'labels', 'threshold', 'brier_in_sample', 'ece_in_sample',
                                                  'reason')}, indent=1))
    sys.exit(0)


if __name__ == '__main__':
    main()
