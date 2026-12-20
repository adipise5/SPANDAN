"""Decide, from the dev split only, where the reader's model may act alone (see docs/v6).

    python bench/checklist/calibrate_trust.py --readings <private readings file> --out spandan/reader_trust.json

For each fact and each answer (yes / no): the model's precision on the dev FIRs. An answer direction is 'auto'
when the one-sided 95% lower bound on that precision is at least MIN_PRECISION (Phase 1; v6 used the point estimate
over at least MIN_ANSWERS answers); otherwise 'suggest' (it becomes
a question to the officer when it disagrees with the phrase lists). For steps done: the precision of the model's
'yes' on the dev FIRs and dev chargesheets; below the bar its 'done' readings are not used. The output holds counts
and precisions only.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_benchmark import EXCLUDED, GOLD, GOLD_CS, GOLD_DONE  # noqa: E402

MIN_PRECISION = 0.9
MIN_ANSWERS = 3
# Phase 1: 'auto' needs the one-sided 95% Clopper-Pearson LOWER bound on dev precision to reach MIN_PRECISION, not the
# point estimate (3 of 3 right is not evidence of 90%). With no errors this takes at least 29 dev answers.
CONFIDENCE = 0.95


def lower_bound(right, n):
    from spandan_bench.stats import clopper_pearson
    return clopper_pearson(right, n, 2 * CONFIDENCE - 1)[0] if n else 0.0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--readings', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--frozen', help='frozen test manifest (bench/spandan_bench/splits.py); refuses its documents')
    args = parser.parse_args()
    data = json.loads(Path(args.readings).read_text(encoding='utf-8'))
    # Phase 1 (rule 4): a tuning step never sees a frozen test document.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from spandan_bench.splits import tuning_ids
    tuning_ids([k for k in data['firs'] if GOLD['split'].get(k) == 'dev'], args.frozen)
    counts = {}
    for key, reading in data['firs'].items():
        if GOLD['split'].get(key) != 'dev':
            continue
        gold = GOLD['documents'][key]
        for fact, r in reading['facts'].items():
            g, a = gold.get(fact), r.get('answer')
            if g is None or a not in ('yes', 'no'):
                continue
            c = counts.setdefault(fact, Counter())
            c[a] += 1
            c[a + '_right'] += (a == 'yes') == bool(g)
            if r.get('agree'):  # v7.5: readings taken with a second reader (read_cases.py --second-model)
                c[a + '_agree'] += 1
                c[a + '_agree_right'] += (a == 'yes') == bool(g)
    facts = {}
    for fact, c in sorted(counts.items()):
        entry = {}
        for a in ('yes', 'no'):
            n, right = c[a], c[a + '_right']
            low = lower_bound(right, n)
            entry[a] = 'auto' if n >= MIN_ANSWERS and low >= MIN_PRECISION else 'suggest'
            entry[f'{a}_precision'] = round(right / n, 3) if n else None
            entry[f'{a}_precision_lower95'] = round(low, 3) if n else None
            entry[f'n_{a}'] = n
            if c[a + '_agree']:
                n2, right2 = c[a + '_agree'], c[a + '_agree_right']
                low2 = lower_bound(right2, n2)
                entry[f'{a}_agree'] = 'auto' if n2 >= MIN_ANSWERS and low2 >= MIN_PRECISION else 'suggest'
                entry[f'{a}_agree_precision_lower95'] = round(low2, 3)
                entry[f'n_{a}_agree'] = n2
        facts[fact] = entry
    done = Counter()
    dev_done = [(GOLD_DONE['firs'].get(k, []), r['done']) for k, r in data['firs'].items() if GOLD['split'].get(k) == 'dev']
    dev_done += [(e['actions'], data['chargesheets'].get(e['id'], {}).get('done', {}))
                 for e in GOLD_CS['chargesheets'] if e.get('split') == 'dev']
    for gold_ids, readings in dev_done:
        for step, r in readings.items():
            if step in EXCLUDED or r.get('answer') != 'yes':
                continue
            done['yes'] += 1
            done['right'] += step in gold_ids
    precision = done['right'] / done['yes'] if done['yes'] else None
    done_low = lower_bound(done['right'], done['yes'])
    if not data.get('model_digest'):
        print('Warning: the readings carry no model digest (legacy decoding?); the app will not trust this table.')
    out = {'model': data['model'], 'model_digest': data.get('model_digest'), 'decoding': data.get('decoding', 'legacy-v6'),
           'reader': data['reader'], 'calibrated_on': 'dev split only',
           'rule': f'auto when the one-sided {CONFIDENCE:.0%} lower bound on dev precision >= {MIN_PRECISION} '
                   f'(and >= {MIN_ANSWERS} answers); else suggest. Applies only to the model build with model_digest.',
           'facts': facts,
           'done': {'yes': 'auto' if done['yes'] >= MIN_ANSWERS and done_low >= MIN_PRECISION else 'ignore',
                    'yes_precision': round(precision, 3) if precision is not None else None,
                    'yes_precision_lower95': round(done_low, 3) if done['yes'] else None, 'n_yes': done['yes']}}
    Path(args.out).write_text(json.dumps(out, indent=1), encoding='utf-8')
    auto = {a: sum(1 for e in facts.values() if e[a] == 'auto') for a in ('yes', 'no')}
    print('facts auto on yes', auto['yes'], 'auto on no', auto['no'], 'of', len(facts), '| done', out['done'])


if __name__ == '__main__':
    main()
