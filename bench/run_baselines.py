"""Translation baselines on real passages (authorised machine only).

    python bench/run_baselines.py --config B0 --passages <private passages.jsonl> \
        --private <outside-repo/B0_outputs.jsonl> --out bench/results/phase1_B0_<label>.json

Configurations (same model A writes in all of them; temperature 0, fixed seed):
  B0  single pass: model A translates; everything is released.
  B1  self-check: model A translates, then model A reviews its own English (REVIEW_PROMPT); released if faithful.
  B2  two models, no rules or NLI: model A translates, model B reviews; released if faithful.
  B4  full stack: spandan.validation.Validator (L0-L3, rules, frames, second translation, NLI).

Input JSONL: {doc, id, lang, source}. The private output holds the English, the release decision and a confidence
score for each passage, for the two annotators (docs/BENCHMARK_PROTOCOL.md). The committed aggregate holds release
counts and latency only; accuracy comes from bench/score_annotations.py once the annotations exist.
"""

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from spandan_bench.runner import install_egress_guard, load_jsonl, private_path, write_aggregate  # noqa: E402
from spandan_bench.slices import SOURCE_SLICES, apply  # noqa: E402

CONFIGS = ('B0', 'B1', 'B2', 'B4')


def translate(models, inventory, item, trace):
    from spandan.validation import TRANSLATION_PROMPT
    from spandan.models import Translation
    label = {'gu': 'Gujarati', 'hi': 'Hindi'}.get(item['lang'], item['lang'])
    result = models.chat(models.a, 'Translation A', TRANSLATION_PROMPT,
                         {'id': item['id'], 'source': item['source'], 'language': label, 'language_code': item['lang'],
                          'retry_feedback': None}, Translation, trace, inventory, 900)
    return result.english


def review(models, reviewer, inventory, item, english, trace):
    from spandan.validation import REVIEW_PROMPT
    from spandan.models import Review
    label = {'gu': 'Gujarati', 'hi': 'Hindi'}.get(item['lang'], item['lang'])
    result = models.chat(reviewer, 'Independent review', REVIEW_PROMPT,
                         {'language': label, 'source': item['source'], 'english': english, 'glossary': {}},
                         Review, trace, inventory, 500)
    ok = result.faithful and not result.issues
    return ok, (1.0 if ok else 0.0) - 0.1 * len(result.issues)


def run_one(config, models, inventory, validator, item):
    from spandan.models import ModelError
    from spandan.rules import Masker
    trace = []
    start = time.monotonic()
    try:
        if config == 'B4':
            from spandan_bench.runner import check_passage
            result, _, checks = check_passage(validator, item, Masker)
            english = result.get('checked_english') or (result['attempts'][-1]['translations'].get('A')
                                                       if result.get('attempts') else None)
            released = result['verdict'] == 'pass'
            l2 = [c for c in checks if c['name'] == 'Cross-translation consistency' and c.get('scores')]
            score = (1 - max(s['contradiction'] for s in l2[0]['scores'])) if l2 else float(released)
            return english, released, score, time.monotonic() - start, result.get('slot')
        english = translate(models, inventory, item, trace)
        if config == 'B0':
            return english, True, 1.0, time.monotonic() - start, None
        reviewer = models.a if config == 'B1' else models.b
        released, score = review(models, reviewer, inventory, item, english, trace)
        return english, released, score, time.monotonic() - start, None
    except ModelError as error:
        return None, False, 0.0, time.monotonic() - start, f'error: {type(error).__name__}'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', choices=CONFIGS, required=True)
    parser.add_argument('--passages', required=True)
    parser.add_argument('--private', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--slice', choices=SOURCE_SLICES, help='perturb the source (bench/spandan_bench/slices.py)')
    parser.add_argument('--seed', type=int, default=13)
    parser.add_argument('--exemplars', help='v7.8: a candidate exemplar set for B4 (spandan/exemplars.py)')
    args = parser.parse_args()
    private = private_path(args.private)
    install_egress_guard()
    from spandan.models import LocalModels
    from spandan.validation import VALIDATOR_VERSION, Validator
    models = LocalModels()
    inventory = models.inventory()
    from spandan import exemplars
    validator = Validator(models, exemplar_set=exemplars.load(args.exemplars)) if args.exemplars else Validator(models)
    items = [i for i in load_jsonl(args.passages) if i.get('lang') != 'en']
    items = items[:args.limit] if args.limit else items
    if args.slice:
        items = [{k: v for k, v in s.items() if k != 'english'} for s in
                 (apply(args.slice, {**i, 'english': ''}, args.seed) for i in items) if s]
    released = errors = 0
    seconds = []
    with private.open('w', encoding='utf-8') as out:
        for item in items:
            english, ok, score, took, note = run_one(args.config, models, inventory, validator, item)
            released += ok
            errors += bool(note and note.startswith('error'))
            seconds.append(took)
            out.write(json.dumps({'config': args.config, 'doc': item['doc'], 'id': item['id'], 'lang': item['lang'],
                                  'english': english, 'released': ok, 'score': round(score, 4), 'note': note,
                                  'seconds': round(took, 2)}, ensure_ascii=False) + '\n')
    write_aggregate(args.out, {
        'config': args.config, 'slice': args.slice, 'validator_version': VALIDATOR_VERSION, 'models': {'a': models.a, 'b': models.b},
        'digests': {k: v for k, v in inventory.items() if k in (models.a, models.b)},
        'passages': len(items), 'documents': len({i['doc'] for i in items}), 'released': released,
        'coverage': round(released / len(items), 4) if items else None, 'model_errors': errors,
        'seconds_per_passage': {'mean': round(sum(seconds) / max(1, len(seconds)), 2),
                                'p95': round(sorted(seconds)[int(0.95 * (len(seconds) - 1))], 2) if seconds else None},
        'accuracy': '[BENCHMARK_METRIC: critical_escape_rate | script: bench/score_annotations.py]'})
    print(f'{args.config}: released {released}/{len(items)}; private outputs in {private}')


if __name__ == '__main__':
    main()
