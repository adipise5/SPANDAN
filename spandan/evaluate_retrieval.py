"""Compare retrieval configurations on a labelled set of incidents.

    python -m spandan.evaluate_retrieval KB_DIR [fixtures/retrieval_benchmark.jsonl]

Each fixture has claim sentences and the BNS sections that apply. Reports hit@1 (the first suggestion is
correct), recall@3 and recall@5 (share of correct sections in the top k) and mean reciprocal rank.
"""

import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from .component3 import active, load_release
from .models import LocalModels
from .retrieval import build_units, rank, rerank

CONFIGS = {
    'BM25 (keywords)': dict(bm25=True, dense=False, aids=False, rerank=False),
    'Dense (bge-m3)': dict(bm25=False, dense=True, aids=False, rerank=False),
    'Hybrid RRF': dict(bm25=True, dense=True, aids=False, rerank=False),
    'Hybrid + retrieval aids': dict(bm25=True, dense=True, aids=True, rerank=False),
    'Hybrid + aids + NLI re-rank (w=0.1)': dict(bm25=True, dense=True, aids=True, rerank=True, weight=0.1),
}


def kb_index(tables, day, aids):
    rows = lambda path: [r for r in tables[path] if active(r, day)]  # noqa: E731
    provisions = {r['id']: r for r in rows('law/provisions.jsonl') if r['act'] == 'BNS'}
    schedules = defaultdict(list)
    for r in rows('law/schedule.jsonl'):
        if r['provision'] in provisions:
            schedules[r['provision']].append(r)
    section_targets = defaultdict(list)
    for key in schedules:
        section_targets[provisions[key]['section']].append(key)
    elements = rows('law/elements.jsonl')
    chunks = [c for c in rows('corpus/chunks.jsonl') if aids or c['kind'] != 'commentary']
    units = build_units(provisions, schedules, elements, chunks, section_targets)
    by_target = defaultdict(list)
    for r in elements:
        by_target[r['provision']].append(r)
    return units, by_target


def evaluate(kb_dir, fixtures_path, configs=CONFIGS):
    _, _, tables = load_release(kb_dir)
    fixtures = [json.loads(line) for line in Path(fixtures_path).read_text(encoding='utf-8').splitlines() if line]
    day = date(2025, 1, 15)
    models = LocalModels()
    report = {}
    try:
        for name, config in configs.items():
            units, by_target = kb_index(tables, day, config['aids'])
            hits = recall3 = recall5 = rr = 0.0
            for fixture in fixtures:
                queries = [(f'{fixture["id"]}:{i}', text) for i, text in enumerate(fixture['claims'])]
                ordered, fused, _, status = rank(queries, units, models=models, use_bm25=config['bm25'],
                                                 use_dense=config['dense'])
                if config['rerank']:
                    ordered, _ = rerank(ordered, fused, by_target, fixture['claims'], models,
                                        weight=config.get('weight', 0.1))
                sections = [key.split(':')[1] for key in ordered]
                gold = set(fixture['gold'])
                hits += sections[:1] and sections[0] in gold
                recall3 += len(gold & set(sections[:3])) / len(gold)
                recall5 += len(gold & set(sections[:5])) / len(gold)
                first = next((i for i, s in enumerate(sections, 1) if s in gold), None)
                rr += 1 / first if first else 0
            n = len(fixtures)
            report[name] = {'hit@1': round(hits / n, 3), 'recall@3': round(recall3 / n, 3),
                            'recall@5': round(recall5 / n, 3), 'MRR': round(rr / n, 3), 'dense': status['status']}
            print(f'{name:32} ' + '  '.join(f'{k} {v}' for k, v in report[name].items()), flush=True)
    finally:
        models.close()
    return report


if __name__ == '__main__':
    evaluate(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'fixtures/retrieval_benchmark.jsonl')
