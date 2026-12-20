"""Measure the full gate stack (L0-L3 with the real local models) on clean and injected-error English.

Run on the authorised machine, with Ollama and the NLI model installed:

    python bench/evaluate_gates.py --pairs <private pairs.jsonl> --private <outside-repo/gates_cases.jsonl> \
        --out bench/results/phase1_gates_<label>.json [--split-file <split.json> --split dev] [--limit 200]

Input JSONL: {doc, id, lang, source, english} with a reviewed correct English. For each pair the script feeds the
clean English and one injected error per type (bench/spandan_bench/inject.py) to the real Validator as if model A had
written it; model B, the frames, the second translation and NLI then decide. A clean hold is a false alarm; an
injected pass is an escape. Without --pairs it runs on the fictional dev set (a smoke test, not a result).

v7.2 --repair: repair rounds go to the real model A instead of returning the injected English again. A pass whose
final English is still the injected English is an escape. A pass after a repair changed the English
("repaired_pass") is counted as an escape in `escape_all_critical` (conservative) and reported separately; its English
goes to --private next to the reference so a person can adjudicate whether the repair really fixed the error.

The aggregate holds counts, rates, intervals, latencies and model digests only. Case-level verdicts go to --private.
"""

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from spandan_bench.inject import INJECTORS, inject_all  # noqa: E402
from spandan_bench.runner import (FixedTranslationA, check_passage, install_egress_guard, load_jsonl,  # noqa: E402
                                  mask_reference, private_path, write_aggregate)
from spandan_bench.slices import ENGLISH_SLICES, SLICES, apply, apply_all  # noqa: E402
from spandan_bench.stats import clopper_pearson, cluster_bootstrap  # noqa: E402

FICTIONAL = HERE / 'spandan_bench' / 'data' / 'fictional_dev.jsonl'


def block(flags, docs):
    per_doc = defaultdict(list)
    for f, d in zip(flags, docs):
        per_doc[d].append(f)
    k, n = sum(flags), len(flags)
    return {'k': k, 'n': n, 'rate': round(k / n, 4) if n else None,
            'ci95_exact': [round(x, 4) for x in clopper_pearson(k, n)],
            'ci95_doc_bootstrap': [round(x, 4) for x in cluster_bootstrap(
                per_doc, lambda g: sum(map(sum, g)) / max(1, sum(map(len, g))))]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pairs', default=str(FICTIONAL))
    parser.add_argument('--private', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--split-file')
    parser.add_argument('--split', default='dev', choices=['train', 'dev', 'test'])
    parser.add_argument('--limit', type=int)
    parser.add_argument('--seed', type=int, default=13)
    parser.add_argument('--slice', choices=SLICES, help='adversarial slice (bench/spandan_bench/slices.py)')
    parser.add_argument('--repair', action='store_true', help='v7.2: let model A repair typed defects (see above)')
    parser.add_argument('--exemplars', help='v7.8: candidate exemplar set used by model A in repair rounds')
    args = parser.parse_args()
    private = private_path(args.private)
    install_egress_guard()

    from spandan.models import NLI_REVISION, PROMPT_VERSION, LocalModels
    from spandan.rules import RULES_VERSION, Masker
    from spandan.validation import VALIDATOR_VERSION, Validator

    pairs = load_jsonl(args.pairs)
    if args.split_file:
        split = json.loads(Path(args.split_file).read_text(encoding='utf-8'))
        pairs = [p for p in pairs if split.get(p['doc']) == args.split]
    pairs = pairs[:args.limit] if args.limit else pairs
    # English sources are carried through verbatim (no translation), so errors are injected into translated pairs only.
    translated = [p for p in pairs if p['lang'] != 'en']
    if args.slice and args.slice not in ENGLISH_SLICES:
        translated = apply_all(args.slice, translated, args.seed)
    cases = [{**p, 'error_type': None, 'clean_english': p['english']} for p in translated] + list(
        inject_all(translated, args.seed))
    if args.slice in ENGLISH_SLICES:
        cases = [c for c in (apply(args.slice, case, args.seed) for case in cases) if c]

    real = LocalModels()
    inventory = real.inventory()
    fixed = FixedTranslationA(real, repair_with_model=args.repair)
    from spandan import exemplars
    validator = Validator(fixed, exemplar_set=exemplars.load(args.exemplars)) if args.exemplars else Validator(fixed)
    rows = []
    with private.open('w', encoding='utf-8') as out:
        for case in cases:
            _, fixed.english = mask_reference(case['source'], case['english'])
            result, seconds, checks = check_passage(validator, case, Masker)
            row = {'doc': case['doc'], 'id': case['id'], 'lang': case['lang'], 'error_type': case['error_type'],
                   'verdict': result['verdict'], 'slot': result.get('slot'), 'seconds': round(seconds, 2),
                   'failed_checks': sorted({c['name'] for c in checks if not c.get('ok')}),
                   'repair_rounds': (result.get('repair') or {}).get('rounds', 0)}
            final = (result.get('attempts') or [{}])[-1].get('translations', {}).get('A')
            row['repaired'] = bool(row['repair_rounds']) and final is not None and final != fixed.english
            rows.append(row)
            # v7.5: the private rows double as calibration labels (python bench/learn.py calibrate --labels ...)
            label = {'step': 'translation', 'signals': (result.get('decision') or {}).get('signals'),
                     'coverage': (result.get('decision') or {}).get('coverage'),
                     'passed_rules': row['verdict'] == 'pass',
                     'critical_error': None if row['repaired'] else bool(case['error_type'])}
            out.write(json.dumps({**row, **label, 'english': case['english'], 'clean_english': case.get('clean_english'),
                                  **({'repaired_english': final} if row['repaired'] else {})},
                                 ensure_ascii=False) + '\n')
    clean = [r for r in rows if r['error_type'] is None]
    service = [r for r in rows if r['slot'] == 'service']
    report = {
        'label': Path(args.out).stem, 'when': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'validator_version': VALIDATOR_VERSION, 'rules_version': RULES_VERSION, 'prompt_version': PROMPT_VERSION,
        'models': {'a': real.a, 'b': real.b, 'digests': {k: v for k, v in inventory.items() if k in (real.a, real.b)},
                   'nli_revision': NLI_REVISION},
        'pairs': len(pairs), 'documents': len({p['doc'] for p in pairs}), 'seed': args.seed,
        'split': args.split if args.split_file else 'unsplit', 'slice': args.slice, 'repair': args.repair,
        'repairs': {'attempted': sum(1 for r in rows if r['repair_rounds']),
                    'repaired_pass_clean': sum(1 for r in rows if r['repaired'] and r['verdict'] == 'pass'
                                               and r['error_type'] is None),
                    'repaired_pass_injected': sum(1 for r in rows if r['repaired'] and r['verdict'] == 'pass'
                                                  and r['error_type']),
                    'note': 'repaired passes need human adjudication; injected ones count as escapes here'},
        'service_holds': len(service),
        'false_alarm_clean': block([int(r['verdict'] != 'pass') for r in clean], [r['doc'] for r in clean]),
        'escape_by_type': {}, 'held_by_check': dict(Counter(c for r in rows for c in r['failed_checks'])),
        'seconds_per_passage': {'mean': round(sum(r['seconds'] for r in rows) / max(1, len(rows)), 2),
                                'max': max((r['seconds'] for r in rows), default=0)},
    }
    for error_type in INJECTORS:
        sub = [r for r in rows if r['error_type'] == error_type]
        report['escape_by_type'][error_type] = block([int(r['verdict'] == 'pass') for r in sub], [r['doc'] for r in sub])
    injected = [r for r in rows if r['error_type']]
    report['escape_all_critical'] = block([int(r['verdict'] == 'pass') for r in injected], [r['doc'] for r in injected])
    by_lang = defaultdict(list)
    for r in injected:
        by_lang[r['lang']].append(r)
    report['escape_by_language'] = {lang: block([int(r['verdict'] == 'pass') for r in rs], [r['doc'] for r in rs])
                                    for lang, rs in sorted(by_lang.items())}
    write_aggregate(args.out, report)
    print(json.dumps({k: report[k] for k in ('false_alarm_clean', 'escape_all_critical')}, indent=1))


if __name__ == '__main__':
    main()
