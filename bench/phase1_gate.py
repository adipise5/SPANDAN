"""Build the Phase 1 gate table (baselines with confidence intervals on the dev split) from aggregate files only.

    python bench/phase1_gate.py --label <machine label> [--results bench/results] \
        --out bench/results/phase1_gate_<label>.md

Reads the aggregates the authorised-machine runs write (docs/PHASE1.md section 3), never case-level output:
  phase1_scores_dev_<label>.json     bench/score_annotations.py  (escape rate, exact CI, clustered alpha check, kappa)
  phase1_B0|B1|B2|B4_<label>.json    bench/run_baselines.py      (coverage, latency)
  phase1_gates_<label>.json          bench/evaluate_gates.py     (false alarms, escapes by type, injected errors)
  phase1_symbolic_real_<label>.json  bench/evaluate_symbolic.py  (rule gates only)
  phase1_profile_<label>.json        bench/profile_stages.py     (latency per stage, peak memory)
Writes a Markdown table and a JSON twin. The gate is MET only when every baseline B0, B1, B2, B4 has a scored
escape rate with an interval and the annotators' kappa on the critical label is at least 0.6; otherwise the
table says which input is missing. Nothing is estimated or filled in.
"""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIGS = ('B0', 'B1', 'B2', 'B4')
KAPPA_MIN = 0.6


def load(folder, name):
    path = Path(folder) / name
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None


def pct(x, digits=1):
    return '–' if x is None else f'{100 * x:.{digits}f}%'


def interval(pair):
    return '–' if not pair else f'[{pct(pair[0])}, {pct(pair[1])}]'


def build(folder, label):
    scores = load(folder, f'phase1_scores_dev_{label}.json')
    runs = {c: load(folder, f'phase1_{c}_{label}.json') for c in CONFIGS}
    gates = load(folder, f'phase1_gates_{label}.json')
    profile = load(folder, f'phase1_profile_{label}.json')
    missing = [f'phase1_scores_dev_{label}.json'] if scores is None else []
    missing += [f'phase1_{c}_{label}.json' for c, r in runs.items() if r is None]
    kappa = (scores or {}).get('agreement', {}).get('kappa_critical')
    rows = []
    for c in CONFIGS:
        s = (scores or {}).get('configs', {}).get(c, {})
        r = runs.get(c) or {}
        a = s.get('alpha_check') or {}
        rows.append({'config': c, 'passages': s.get('passages', r.get('passages')),
                     'coverage': s.get('coverage', r.get('coverage')), 'released': s.get('released'),
                     'escape_rate': s.get('escape_rate'), 'escape_ci95_exact': s.get('escape_ci95_exact'),
                     'upper_cluster_bootstrap': a.get('upper_cluster_bootstrap'),
                     'upper_design_effect': a.get('upper_design_effect'), 'alpha_passes': a.get('passes'),
                     'aurc': s.get('aurc'), 'seconds_mean': (r.get('seconds_per_passage') or {}).get('mean')})
        if scores is not None and not s:
            missing.append(f'{c} in phase1_scores_dev_{label}.json')
    if kappa is not None and kappa < KAPPA_MIN:
        missing.append(f'kappa {kappa} < {KAPPA_MIN}: revise the guide and relabel before scoring')
    met = not missing and kappa is not None
    return {'label': label, 'split': 'dev', 'gate_met': met, 'missing': missing, 'kappa_critical': kappa,
            'alpha': (scores or {}).get('alpha'), 'delta': (scores or {}).get('delta'), 'baselines': rows,
            'gates': gates and {k: gates.get(k) for k in ('false_alarm_clean', 'escape_all_critical', 'escape_by_type',
                                                          'service_holds', 'models')},
            'profile_present': profile is not None}


def markdown(t):
    lines = [f"# Phase 1 gate: baselines with CIs (dev split, {t['label']})", '',
             f"Gate: **{'MET' if t['gate_met'] else 'NOT MET'}**. Annotator kappa (critical): {t['kappa_critical']}. "
             f"alpha = {t['alpha']}, delta = {t['delta']}.", '',
             '| Config | Passages | Coverage | Escape rate | 95% CI (exact) | Upper bound, doc bootstrap | '
             'Upper bound, design effect | alpha met | AURC | s / passage |',
             '|---|---|---|---|---|---|---|---|---|---|']
    for r in t['baselines']:
        lines.append(f"| {r['config']} | {r['passages'] if r['passages'] is not None else '–'} | {pct(r['coverage'])} | "
                     f"{pct(r['escape_rate'], 2)} | {interval(r['escape_ci95_exact'])} | "
                     f"{pct(r['upper_cluster_bootstrap'], 2)} | {pct(r['upper_design_effect'], 2)} | "
                     f"{'–' if r['alpha_passes'] is None else ('yes' if r['alpha_passes'] else 'no')} | "
                     f"{'–' if r['aurc'] is None else r['aurc']} | "
                     f"{'–' if r['seconds_mean'] is None else r['seconds_mean']} |")
    if t['gates']:
        g = t['gates']
        lines += ['', 'Full gate stack on reference English with injected errors (evaluate_gates.py):',
                  f"clean false alarms {g['false_alarm_clean']['k']}/{g['false_alarm_clean']['n']} "
                  f"{interval(g['false_alarm_clean'].get('ci95_exact'))}; critical escapes "
                  f"{g['escape_all_critical']['k']}/{g['escape_all_critical']['n']} "
                  f"{interval(g['escape_all_critical'].get('ci95_exact'))}."]
    if t['missing']:
        lines += ['', 'Missing for the gate:'] + [f'- {m}' for m in t['missing']]
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--label', required=True)
    parser.add_argument('--results', default=str(HERE / 'results'))
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    table = build(args.results, args.label)
    out = Path(args.out)
    out.write_text(markdown(table), encoding='utf-8')
    out.with_suffix('.json').write_text(json.dumps(table, indent=1), encoding='utf-8')
    print(markdown(table))


if __name__ == '__main__':
    main()
