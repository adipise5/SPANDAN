"""Statistics for SPANDAN-Bench: exact binomial bounds, document-level (cluster) bootstrap, risk-coverage, kappa.

Errors cluster within a FIR (one bad translator pass, one hard layout), so sentences are not independent. Every
interval here resamples or counts *documents*, never sentences, unless the function name says otherwise.
Standard library only, so it runs on the authorised machine with no extra install.
"""

import math
import random
from collections import Counter, defaultdict


def _betainc_inv_bisect(f, target, lo=0.0, hi=1.0, iters=200):
    for _ in range(iters):
        mid = (lo + hi) / 2
        if f(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _binom_cdf(k, n, p):
    if p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if k >= n else 0.0
    total, term = 0.0, (1 - p) ** n
    for i in range(0, k + 1):
        if i:
            term *= (n - i + 1) / i * p / (1 - p)
        total += term
    return min(1.0, total)


def clopper_pearson(k, n, confidence=0.95):
    """Two-sided exact interval for k successes in n trials."""
    if n == 0:
        return (0.0, 1.0)
    a = (1 - confidence) / 2
    lower = 0.0 if k == 0 else _betainc_inv_bisect(lambda p: 1 - _binom_cdf(k - 1, n, p), a)
    upper = 1.0 if k == n else _betainc_inv_bisect(lambda p: -_binom_cdf(k, n, p), -a)
    return (lower, upper)


def upper_bound(k, n, delta=0.05):
    """One-sided (1 - delta) Clopper-Pearson upper bound on a rate."""
    if n == 0:
        return 1.0
    if k == n:
        return 1.0
    return _betainc_inv_bisect(lambda p: -_binom_cdf(k, n, p), -delta)


def cluster_bootstrap(per_doc, statistic, rounds=2000, seed=11, confidence=0.95):
    """Percentile interval of statistic(list_of_doc_records) resampling whole documents with replacement."""
    docs = list(per_doc)
    if not docs:
        return (float('nan'), float('nan'))
    rng = random.Random(seed)
    values = sorted(statistic([per_doc[rng.choice(docs)] for _ in docs]) for _ in range(rounds))
    a = (1 - confidence) / 2
    return (values[int(a * (rounds - 1))], values[int((1 - a) * (rounds - 1))])


def escape_rate(records):
    """records: [{doc, released: bool, critical: bool}] -> released-and-critical / released."""
    released = [r for r in records if r['released']]
    return sum(r['critical'] for r in released) / len(released) if released else 0.0


def alpha_check(records, alpha=0.02, delta=0.05, rounds=2000, seed=11):
    """Evidence about the O2 target on one split. Three views, from least to most conservative:

    - sentence: Clopper-Pearson upper bound treating released sentences as independent (optimistic under clustering);
    - cluster_bootstrap: one-sided (1 - delta) percentile bound from resampling documents;
    - design_effect: sentence bound with n divided by the design effect 1 + (m - 1) * ICC, ICC estimated from the data.

    `passes` uses the most conservative of the three. These are provisional planning numbers (Phase 1)."""
    released = [r for r in records if r['released']]
    k, n = sum(r['critical'] for r in released), len(released)
    by_doc = defaultdict(list)
    for r in released:
        by_doc[r['doc']].append(r)
    sentence = upper_bound(k, n, delta)
    boot = cluster_bootstrap(by_doc, lambda docs: escape_rate([r for d in docs for r in d]), rounds, seed,
                             confidence=1 - 2 * delta)[1] if by_doc else 1.0
    icc, deff = design_effect(by_doc)
    effective = n / deff if deff > 0 else n
    k_eff = k / deff if deff > 0 else k
    design = upper_bound(int(math.ceil(k_eff)), max(1, int(effective)), delta)
    worst = max(sentence, boot, design)
    return {'released': n, 'critical': k, 'documents': len(by_doc), 'rate': k / n if n else None,
            'upper_sentence': sentence, 'upper_cluster_bootstrap': boot, 'icc': icc, 'design_effect': deff,
            'upper_design_effect': design, 'alpha': alpha, 'delta': delta, 'passes': worst <= alpha,
            'sentences_needed_if_zero_errors': sentences_needed(alpha, delta)}


def design_effect(by_doc):
    """ANOVA estimate of the intra-document correlation of the error indicator and the design effect."""
    groups = [[float(r['critical']) for r in rows] for rows in by_doc.values() if rows]
    n = sum(len(g) for g in groups)
    if len(groups) < 2 or n <= len(groups):
        return 0.0, 1.0
    grand = sum(sum(g) for g in groups) / n
    msb = sum(len(g) * (sum(g) / len(g) - grand) ** 2 for g in groups) / (len(groups) - 1)
    msw = sum((x - sum(g) / len(g)) ** 2 for g in groups for x in g) / (n - len(groups))
    m0 = (n - sum(len(g) ** 2 for g in groups) / n) / (len(groups) - 1)
    icc = (msb - msw) / (msb + (m0 - 1) * msw) if (msb + (m0 - 1) * msw) > 0 else 0.0
    icc = max(0.0, min(1.0, icc))
    mean_size = n / len(groups)
    return icc, 1 + (mean_size - 1) * icc


def sentences_needed(alpha, delta):
    """Smallest n with zero errors whose one-sided upper bound is <= alpha: n >= ln(delta) / ln(1 - alpha)."""
    return math.ceil(math.log(delta) / math.log(1 - alpha))


def risk_coverage(items):
    """items: [{score: higher = more confident, correct: bool}] -> [(coverage, risk)] releasing the top-k by score."""
    ordered = sorted(items, key=lambda i: -i['score'])
    points, wrong = [], 0
    for k, item in enumerate(ordered, 1):
        wrong += not item['correct']
        points.append((k / len(ordered), wrong / k))
    return points


def aurc(points):
    """Area under the risk-coverage curve (lower is better)."""
    if not points:
        return None
    area, previous = 0.0, 0.0
    for coverage, risk in points:
        area += (coverage - previous) * risk
        previous = coverage
    return area


def cohen_kappa(a, b):
    """Cohen's kappa for two annotators' labels on the same items (lists of equal length)."""
    if len(a) != len(b) or not a:
        raise ValueError('two equal, non-empty label lists are required')
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[label] * cb[label] for label in set(ca) | set(cb)) / (n * n)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def prf(tp, fp, fn):
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {'tp': tp, 'fp': fp, 'fn': fn, 'precision': precision, 'recall': recall, 'f1': f1}
