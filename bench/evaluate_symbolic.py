"""Model-free evaluation of the deterministic translation gates (L0 structure + L1 rules), with ablations.

    python bench/evaluate_symbolic.py --out bench/results/phase1_symbolic_fictional.json
    python bench/evaluate_symbolic.py --pairs <private pairs.jsonl> --out <aggregate.json> --ablate each

Input: JSONL of {doc, id, lang, source, english} where `english` is a correct translation (default: the fictional dev
set in bench/spandan_bench/data). For every pair the script runs the rule checks on the clean English (any hold is a
false alarm) and on one injected critical error per type (bench/spandan_bench/inject.py; a pass is an escape).
No model is called. Output holds counts, rates and intervals only, never text, so it is safe to commit when the
pairs are private.

--ablate NAME removes one check by name (repeatable); --ablate each reports the leave-one-out table for every check.
--slice NAME|all adds adversarial slices (bench/spandan_bench/slices.py): the same clean/injected measurement on
perturbed pairs. For source slices the source is perturbed; for 'homoglyph' the errors are injected first and the
English (clean and injected) is then written with Cyrillic look-alikes.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
# --repo <checkout> measures another version's rules with this script (for example a worktree of v6.0).
_repo = sys.argv[sys.argv.index('--repo') + 1] if '--repo' in sys.argv else str(HERE.parent)
sys.path.insert(0, str(HERE))
sys.path.insert(0, _repo)

from spandan.rules import RULES_VERSION, check_anchors  # noqa: E402
import inspect  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import spandan.validation as _validation  # noqa: E402

# Older versions (v1.0-v3.0) have no protective checks and no normaliser, and _structure took a Translation object;
# these shims let the same script measure every tagged version's L0+L1 exactly as that version applied them.
VALIDATOR_VERSION = getattr(_validation, 'VALIDATOR_VERSION', 'unknown')
_tidy = getattr(_validation, '_tidy', lambda text: text)
protective_checks = getattr(_validation, 'protective_checks', lambda source, english, glossary: [])
if len(inspect.signature(_validation._structure).parameters) == 3:
    def _structure(source, english, candidate_id, passage_id):
        return _validation._structure(source, SimpleNamespace(id=candidate_id, english=english), passage_id)
else:
    _structure = _validation._structure
from spandan_bench.inject import INJECTORS, inject_all  # noqa: E402
from spandan_bench.runner import mask_reference  # noqa: E402
from spandan_bench.slices import ENGLISH_SLICES, SLICES, apply, apply_all  # noqa: E402
from spandan_bench.stats import clopper_pearson, cluster_bootstrap  # noqa: E402

DEFAULT_PAIRS = HERE / 'spandan_bench' / 'data' / 'fictional_dev.jsonl'


def rule_checks(source, english, lang=None):
    """The same deterministic checks Validator._write applies, on masked text, as [(name, ok)]. v8.6: the pair's
    language selects its word pack (Gujarati, Hindi and English use the same lists with or without it)."""
    masked_source, masked_english = mask_reference(source, english)
    try:
        anchors = check_anchors(masked_source, masked_english, lang)
    except TypeError:  # --repo: a version before v7.9 has no language parameter
        anchors = check_anchors(masked_source, masked_english)
    checks = [*_structure(masked_source, masked_english, 'P', 'P'), *anchors,
              *protective_checks(masked_source, masked_english, [])]
    return [(check['name'], bool(check['ok'])) for check in checks]


def held(checks, ablated=()):
    return any(not ok for name, ok in checks if name not in ablated)


def rate_block(flags, docs):
    """flags: list of 0/1 with parallel doc ids -> rate, exact CI and document-bootstrap CI."""
    k, n = sum(flags), len(flags)
    per_doc = defaultdict(list)
    for flag, doc in zip(flags, docs):
        per_doc[doc].append(flag)
    boot = cluster_bootstrap(per_doc, lambda groups: sum(map(sum, groups)) / max(1, sum(map(len, groups))))
    return {'k': k, 'n': n, 'rate': round(k / n, 4) if n else None,
            'ci95_exact': [round(x, 4) for x in clopper_pearson(k, n)],
            'ci95_doc_bootstrap': [round(x, 4) for x in boot]}


INJECT = inject_all  # v8.4: --injectors heldout swaps in spandan_bench.inject_heldout


def slice_cases(pairs, slice_name, seed=13):
    """(clean pairs, injected cases) for one slice, or for no slice when slice_name is None."""
    inject_all = INJECT
    if slice_name is None:
        return pairs, list(inject_all(pairs, seed=seed))
    if slice_name in ENGLISH_SLICES:
        clean = apply_all(slice_name, pairs, seed)
        injected = [c for c in (apply(slice_name, case, seed) for case in inject_all(pairs, seed=seed)) if c]
        return clean, injected
    clean = apply_all(slice_name, pairs, seed)
    return clean, list(inject_all(clean, seed=seed))


def evaluate(pairs, ablated=(), seed=13, slice_name=None):
    pairs, cases = slice_cases(pairs, slice_name, seed)
    clean = [(p, rule_checks(p['source'], p['english'], p.get('lang'))) for p in pairs]
    injected = [(c, rule_checks(c['source'], c['english'], c.get('lang'))) for c in cases]
    result = {
        'false_alarm_clean': rate_block([int(held(ch, ablated)) for _, ch in clean], [p['doc'] for p, _ in clean]),
        'escape_by_type': {}, 'escape_by_language': {},
        'held_by_check_clean': dict(Counter(n for _, ch in clean for n, ok in ch if not ok and n not in ablated)),
    }
    for error_type in sorted({c['error_type'] for c in cases}, key=list(INJECTORS).index):
        rows = [(c, ch) for c, ch in injected if c['error_type'] == error_type]
        result['escape_by_type'][error_type] = rate_block([int(not held(ch, ablated)) for _, ch in rows],
                                                          [c['doc'] for c, _ in rows])
    for language in sorted({p['lang'] for p in pairs}):
        rows = [(c, ch) for c, ch in injected if c['lang'] == language]
        result['escape_by_language'][language] = rate_block([int(not held(ch, ablated)) for _, ch in rows],
                                                            [c['doc'] for c, _ in rows])
    all_rows = injected
    result['escape_all_critical'] = rate_block([int(not held(ch, ablated)) for _, ch in all_rows],
                                               [c['doc'] for c, _ in all_rows])
    result['caught_by_check'] = dict(Counter(n for _, ch in injected for n, ok in ch if not ok and n not in ablated))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pairs', default=str(DEFAULT_PAIRS))
    parser.add_argument('--out', required=True)
    parser.add_argument('--ablate', action='append', default=[])
    parser.add_argument('--injectors', choices=['dev', 'heldout'], default='dev',
                        help='heldout: v8.4 speaker/entity variants written after the v8 rules were frozen')
    parser.add_argument('--seed', type=int, default=13)
    parser.add_argument('--repo', default=str(HERE.parent), help='checkout whose spandan package is measured')
    parser.add_argument('--slice', action='append', default=[], choices=[*SLICES, 'all'])
    args = parser.parse_args()
    if args.injectors == 'heldout':
        global INJECT
        from spandan_bench import inject_heldout
        INJECT = inject_heldout.inject_all
    pairs = [json.loads(line) for line in Path(args.pairs).read_text(encoding='utf-8').splitlines() if line.strip()]
    each = 'each' in args.ablate
    fixed = tuple(a for a in args.ablate if a != 'each')
    report = {'repo': Path(args.repo).name, 'rules_version': RULES_VERSION, 'validator_version': VALIDATOR_VERSION, 'seed': args.seed,
              'injectors': args.injectors, 'pairs': len(pairs), 'documents': len({p['doc'] for p in pairs}),
              'languages': dict(Counter(p['lang'] for p in pairs)), 'ablated': list(fixed),
              'note': 'Model-free: L0 and L1 only. Model gates (L2, L3) are measured by bench/evaluate_gates.py.',
              'tidy_repairs_on_clean': sum(_tidy(p['english']) != p['english'] for p in pairs),
              'full': evaluate(pairs, fixed, args.seed)}
    slices = SLICES if 'all' in args.slice else tuple(args.slice)
    if slices:
        report['slices'] = {}
        for name in slices:
            r = evaluate(pairs, fixed, args.seed, name)
            report['slices'][name] = {'pairs': r['false_alarm_clean']['n'], 'false_alarm_clean': r['false_alarm_clean'],
                                      'escape_all_critical': r['escape_all_critical'],
                                      'escape_by_type': {t: {'k': v['k'], 'n': v['n']} for t, v in r['escape_by_type'].items()}}
    if each:
        names = sorted({n for p in pairs for n, _ in rule_checks(p['source'], p['english'])})
        report['leave_one_out'] = {}
        for name in names:
            r = evaluate(pairs, (*fixed, name), args.seed)
            report['leave_one_out'][name] = {
                'escape_all_critical': r['escape_all_critical']['rate'],
                'false_alarm_clean': r['false_alarm_clean']['rate'],
                'escape_by_type': {t: v['rate'] for t, v in r['escape_by_type'].items()}}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
    full = report['full']
    print(f"pairs {report['pairs']} in {report['documents']} documents; clean false alarms "
          f"{full['false_alarm_clean']['k']}/{full['false_alarm_clean']['n']}; critical escapes "
          f"{full['escape_all_critical']['k']}/{full['escape_all_critical']['n']}")
    for t, v in full['escape_by_type'].items():
        print(f'  {t:14s} escape {v["k"]}/{v["n"]}  CI95 {v["ci95_exact"]}')
    for name, v in report.get('slices', {}).items():
        print(f'  slice {name:16s} pairs {v["pairs"]:3d}  clean false alarms {v["false_alarm_clean"]["k"]}/'
              f'{v["false_alarm_clean"]["n"]}  critical escapes {v["escape_all_critical"]["k"]}/{v["escape_all_critical"]["n"]}')


if __name__ == '__main__':
    main()
