"""v8.4: run several SPANDAN versions on the same passages with the same local models (authorised machine only).

    git worktree add ../wt-v6 v6.0 ; git worktree add ../wt-v7 v7
    python bench/compare_versions.py --version v6=../wt-v6 --version v7=../wt-v7 --version v8=. \
        --passages <private>/frozen_passages.jsonl --private-dir <private>/compare --out bench/results/v8_compare.json

Each version runs in its own process with only its own `spandan` package on the path (this checkout supplies the
driver, the egress guard and the privacy checks), through the same Validator.check entry point every version since
v1 has. The private folder gets one JSONL per version ({config, doc, id, lang, english, released, verdict, slot,
seconds, decision}) for bench/blind_sheet.py and bench/score_annotations.py; the aggregate holds counts only.

Escape rates need the two annotators (blind_sheet.py make -> label -> expand -> score_annotations.py). The aggregate
says how many released passages a certificate needs: with alpha split over the steps, zero critical errors in at
least `needed` released passages (stats.sentences_needed).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from spandan_bench.runner import load_jsonl, private_path, write_aggregate  # noqa: E402
from spandan_bench.stats import sentences_needed  # noqa: E402


def drive(repo, label, passages, private, limit=None):
    """Child process: import the version under test from `repo` and check every passage."""
    sys.path.insert(0, str(Path(repo).resolve()))
    from spandan_bench.runner import check_passage, install_egress_guard
    install_egress_guard()
    from spandan.models import LocalModels, ModelError
    from spandan.rules import Masker
    from spandan.validation import VALIDATOR_VERSION, Validator
    models = LocalModels()
    validator = Validator(models)
    items = [i for i in load_jsonl(passages) if i.get('lang') != 'en'][:limit]
    with Path(private).open('w', encoding='utf-8') as out:
        for item in items:
            start = time.monotonic()
            try:
                result, seconds, _ = check_passage(validator, item, Masker)
            except ModelError as error:
                result, seconds = {'verdict': 'error', 'slot': type(error).__name__}, time.monotonic() - start
            english = result.get('checked_english') or (
                (result.get('attempts') or [{}])[-1].get('translations', {}).get('A'))
            out.write(json.dumps({
                'config': label, 'doc': item['doc'], 'id': item['id'], 'lang': item.get('lang'), 'english': english,
                'released': result.get('verdict') == 'pass', 'verdict': result.get('verdict'),
                'slot': result.get('slot'), 'seconds': round(seconds, 2),
                'repair_rounds': (result.get('repair') or {}).get('rounds', 0),
                'decision': (result.get('decision') or {}).get('decision'),
                'validator_version': VALIDATOR_VERSION}, ensure_ascii=False) + '\n')


def summarise(label, rows):
    released = [r for r in rows if r['released']]
    held = [r for r in rows if r['verdict'] in ('clarify', 'unresolved')]
    seconds = sorted(r['seconds'] for r in rows)
    slots = {}
    for r in held:
        slots[r['slot'] or 'unknown'] = slots.get(r['slot'] or 'unknown', 0) + 1
    return {'passages': len(rows), 'documents': len({r['doc'] for r in rows}), 'released': len(released),
            'held_for_officer': len(held), 'held_by_slot': dict(sorted(slots.items())),
            'model_errors': sum(r['verdict'] == 'error' for r in rows),
            'repaired': sum(1 for r in rows if r.get('repair_rounds')),
            'coverage': round(len(released) / len(rows), 4) if rows else None,
            'seconds_per_passage': {'mean': round(sum(seconds) / len(seconds), 2) if seconds else None,
                                    'p95': seconds[int(0.95 * (len(seconds) - 1))] if seconds else None},
            'validator_version': rows[0].get('validator_version') if rows else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--version', action='append', default=[], metavar='LABEL=CHECKOUT')
    parser.add_argument('--passages', required=True)
    parser.add_argument('--private-dir', required=True)
    parser.add_argument('--out')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--alpha', type=float, default=0.02)
    parser.add_argument('--delta', type=float, default=0.05)
    parser.add_argument('--steps', type=int, default=4)
    parser.add_argument('--drive', nargs=2, metavar=('LABEL', 'CHECKOUT'), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    folder = private_path(Path(args.private_dir) / 'placeholder').parent
    if args.drive:
        label, repo = args.drive
        return drive(repo, label, args.passages, folder / f'{label}.jsonl', args.limit)
    if not args.version or not args.out:
        parser.error('--version (at least one) and --out are required')
    report = {'what': 'same passages, same local models, one process per version', 'versions': {}}
    for spec in args.version:
        label, _, repo = spec.partition('=')
        if not label or not Path(repo, 'spandan', 'validation.py').is_file():
            raise SystemExit(f'--version {spec}: expected LABEL=<checkout containing spandan/validation.py>')
        command = [sys.executable, str(Path(__file__).resolve()), '--passages', args.passages,
                   '--private-dir', str(folder), '--drive', label, repo,
                   *(['--limit', str(args.limit)] if args.limit else [])]
        subprocess.run(command, check=True, env={**os.environ, 'PYTHONPATH': str(Path(repo).resolve())})
        report['versions'][label] = summarise(label, load_jsonl(folder / f'{label}.jsonl'))
    needed = sentences_needed(args.alpha / args.steps, args.delta)
    report['certificate'] = {
        'alpha': args.alpha, 'steps': args.steps, 'delta': args.delta, 'released_needed_with_zero_errors': needed,
        'note': 'escape rates come from score_annotations.py after two blind annotators label the released English'}
    write_aggregate(args.out, report)
    print(json.dumps(report, indent=1))
    return report


if __name__ == '__main__':
    main()
