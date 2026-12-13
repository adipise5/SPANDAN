"""Score released English against two annotators' critical-error labels (authorised machine only).

    python bench/score_annotations.py --outputs <private B4_outputs.jsonl> [<private B0_outputs.jsonl> ...] \
        --labels-a <private annot_A.jsonl> --labels-b <private annot_B.jsonl> \
        [--adjudicated <private adjudicated.jsonl>] [--frozen bench/spandan_bench/frozen_test.json --split test] \
        --alpha 0.02 --delta 0.05 --out bench/results/phase1_scores_<label>.json

Label files: JSONL {doc, id, config, critical: true|false, types: [polarity|speaker|evidentiality|quantity|entity]}
(docs/BENCHMARK_PROTOCOL.md). Agreement (Cohen's kappa) is computed on the critical yes/no label and per type. The
escape rate uses the adjudicated label when given, else the items where both annotators agree (disagreements are
reported, not dropped silently). Per configuration it reports coverage, escape rate with exact and document-bootstrap
intervals, the clustered alpha check, the risk-coverage curve (AURC) and a per-language breakdown.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from spandan_bench.runner import load_jsonl, write_aggregate  # noqa: E402
from spandan_bench.splits import frozen_test_ids  # noqa: E402
from spandan_bench.stats import alpha_check, aurc, clopper_pearson, cohen_kappa, risk_coverage  # noqa: E402
from spandan_bench.taxonomy import CRITICAL  # noqa: E402


def key(row):
    return (row.get('config'), row['doc'], row['id'])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--outputs', nargs='+', required=True)
    parser.add_argument('--labels-a', required=True)
    parser.add_argument('--labels-b', required=True)
    parser.add_argument('--adjudicated')
    parser.add_argument('--frozen')
    parser.add_argument('--split', choices=['dev', 'test'], default='dev')
    parser.add_argument('--alpha', type=float, default=0.02)
    parser.add_argument('--delta', type=float, default=0.05)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()

    a = {key(r): r for r in load_jsonl(args.labels_a)}
    b = {key(r): r for r in load_jsonl(args.labels_b)}
    adjudicated = {key(r): r for r in load_jsonl(args.adjudicated)} if args.adjudicated else {}
    frozen = set(frozen_test_ids(args.frozen)) if args.frozen else None
    both = sorted(set(a) & set(b))
    report = {'split': args.split, 'alpha': args.alpha, 'delta': args.delta,
              'agreement': {'items': len(both),
                            'kappa_critical': round(cohen_kappa([a[k]['critical'] for k in both],
                                                                [b[k]['critical'] for k in both]), 4) if both else None,
                            'kappa_by_type': {t: round(cohen_kappa([t in a[k].get('types', []) for k in both],
                                                                   [t in b[k].get('types', []) for k in both]), 4)
                                              for t in CRITICAL} if both else {}},
              'configs': {}}

    for path in args.outputs:
        rows = load_jsonl(path)
        if frozen is not None:
            rows = [r for r in rows if (r['doc'] in frozen) == (args.split == 'test')]
        config = rows[0]['config'] if rows else Path(path).stem
        records, disputed = [], 0
        for r in rows:
            k = key(r)
            if k in adjudicated:
                critical = bool(adjudicated[k]['critical'])
            elif k in a and k in b and a[k]['critical'] == b[k]['critical']:
                critical = bool(a[k]['critical'])
            elif r['released']:
                disputed += 1
                continue
            else:
                critical = False
            records.append({'doc': r['doc'], 'lang': r['lang'], 'released': r['released'], 'critical': critical,
                            'score': r.get('score', 0.0)})
        released = [x for x in records if x['released']]
        k = sum(x['critical'] for x in released)
        per_lang = defaultdict(list)
        for x in released:
            per_lang[x['lang']].append(x)
        curve = risk_coverage([{'score': x['score'], 'correct': not x['critical']} for x in records])
        report['configs'][config] = {
            'passages': len(records), 'released': len(released), 'disputed_released_unscored': disputed,
            'coverage': round(len(released) / len(records), 4) if records else None,
            'escape_rate': round(k / len(released), 4) if released else None,
            'escape_ci95_exact': [round(v, 4) for v in clopper_pearson(k, len(released))],
            'alpha_check': alpha_check(records, args.alpha, args.delta),
            'aurc': round(aurc(curve), 4) if curve else None,
            'risk_coverage': [[round(c, 3), round(r, 4)] for c, r in curve[::max(1, len(curve) // 50)]],
            'escape_by_language': {lang: {'released': len(xs), 'critical': sum(x['critical'] for x in xs)}
                                   for lang, xs in sorted(per_lang.items())},
        }
    write_aggregate(args.out, report)
    print(json.dumps({c: {k: v[k] for k in ('coverage', 'escape_rate', 'escape_ci95_exact')}
                      for c, v in report['configs'].items()}, indent=1))


if __name__ == '__main__':
    main()
