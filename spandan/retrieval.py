"""Find candidate BNS sections for an incident: hybrid retrieval, then element-coverage re-ranking.

1. Index units: each offence's statute text, its element checklist statements, and plain-language retrieval
   aids (example complaints written per offence at KB build time, "doc2query").
2. For each claim quote, rank units with BM25 (exact words) and dense embeddings (meaning, multilingual
   bge-m3), and fuse the rankings with reciprocal rank fusion (RRF).
3. Sum the fused scores over all of the incident's claims, so a section supported by several claims rises.
4. Re-rank the leading sections by element coverage: for each element of the offence, how strongly does the
   best claim entail it (local NLI cross-encoder)? Sections whose elements the claims actually describe win.

Only the top re-ranked sections go on to the slower LLM element verification.
"""

import hashlib
import math
import os
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

from .models import ModelError

RRF_K = 60
DEFAULT_EMBED = 'bge-m3'


def tokens(text):
    return re.findall(r'[^\W_]+', text.casefold())


def build_units(provisions, schedules, elements, chunks, section_targets):
    """(unit id, text, target provision) for every searchable piece of the KB."""
    units = [(key, ' '.join([provisions[key]['title'], provisions[key]['text'], *provisions[key]['illustrations']]), key)
             for key in schedules]
    for row in elements:
        if row['provision'] in provisions:
            for target in section_targets[provisions[row['provision']]['section']]:
                units.append((row['id'] + '@' + target, row['element'], target))
    for chunk in chunks:
        for key in chunk['provisions']:
            if key in provisions:
                for target in section_targets[provisions[key]['section']]:
                    units.append((chunk['chunk_id'] + '@' + target, chunk['text'], target))
    return units


@lru_cache(maxsize=4)
def _bm25(units):
    docs = {key: Counter(tokens(text)) for key, text, _ in units}
    lengths = {key: sum(words.values()) for key, words in docs.items()}
    avg = sum(lengths.values()) / max(1, len(docs))
    postings = defaultdict(list)
    for key, words in docs.items():
        for term, count in words.items():
            postings[term].append((key, count * 2.2 / (count + 1.2 * (.25 + .75 * lengths[key] / (avg or 1)))))
    return {term: [(key, weight * math.log1p((len(docs) - len(entries) + .5) / (len(entries) + .5)))
                   for key, weight in entries] for term, entries in postings.items()}


_DENSE = {}


def _dense_index(units, models, model, inventory):
    """Embed every unit once per KB and model version; cache in memory and on disk."""
    digest = hashlib.sha256((model + inventory[model] + '\n'.join(text for _, text, _ in units)).encode()).hexdigest()
    if digest in _DENSE:
        return _DENSE[digest]
    # Keyed by KB text and model digest, so one cache serves every data folder: a new folder (or a fresh demo)
    # does not embed the whole KB again, which takes minutes on a CPU.
    folder = Path(os.environ.get('SPANDAN_CACHE_DIR', 'models/retrieval-cache'))
    path = folder / f'{digest[:32]}.npy'
    if path.is_file():
        vectors = np.load(path)
    else:
        vectors = np.vstack([models.embed(model, [text[:6000] for _, text, _ in units[i:i + 32]], inventory)
                             for i in range(0, len(units), 32)])
        folder.mkdir(parents=True, exist_ok=True)
        np.save(path, vectors)
    _DENSE[digest] = vectors
    return vectors


def embed_model(models, inventory):
    model = os.environ.get('SPANDAN_EMBED_MODEL', DEFAULT_EMBED)
    if model in ('', 'none'):
        return None
    for name in (model, model + ':latest'):
        if name in inventory:
            return name
    return None


def rank(queries, units, exact=(), models=None, use_bm25=True, use_dense=True, per_query=12):
    """Fuse BM25, dense and exact-mention rankings per query, then sum over the incident's queries."""
    units = tuple(units)
    targets = {key: target for key, _, target in units}
    postings = _bm25(units) if use_bm25 else {}
    explicit = sorted(key for key, target in targets.items() if target in exact and key == target)
    dense, status = {}, {'status': 'off'}
    if use_dense and models is not None and queries:
        inventory = models.inventory()
        model = embed_model(models, inventory)
        if model:
            try:
                vectors = _dense_index(units, models, model, inventory)
                texts = list(dict.fromkeys(text for _, text in queries))
                similarity = models.embed(model, texts, inventory) @ vectors.T
                keys = [key for key, _, _ in units]
                for text, row in zip(texts, similarity):
                    order = np.argsort(-row)[:per_query]
                    dense[text] = [keys[i] for i in order if row[i] > 0]
                status = {'status': 'used', 'model': model, 'digest': inventory[model], 'units': len(units)}
            except (ModelError, ValueError):
                status = {'status': 'unavailable', 'model': model}
        else:
            status = {'status': 'not_installed'}
    incident, traces = defaultdict(float), []
    for claim_id, query in queries:
        scores = defaultdict(float)
        for term in set(tokens(query)):
            for key, weight in postings.get(term, ()):
                scores[key] += weight
        keyword = sorted(scores, key=lambda k: (-scores[k], k))[:per_query]
        meaning = dense.get(query, [])
        fused = defaultdict(float)
        for ranking in (keyword, meaning, explicit):
            seen = set()
            for position, key in enumerate(ranking, 1):
                target = targets[key]
                if target not in seen:  # one vote per section per ranking
                    seen.add(target)
                    fused[target] += 1 / (RRF_K + position)
        for target, score in fused.items():
            incident[target] += score
        traces.append({'claim_id': claim_id, 'query': query, 'keyword': keyword, 'meaning': meaning,
                       'exact': explicit, 'sections': sorted(fused, key=lambda k: (-fused[k], k))[:10]})
    ordered = sorted(incident, key=lambda k: (-incident[k], k))
    return ordered, dict(incident), traces, status


def element_coverage(candidates, elements_by_target, quotes, models):
    """For each candidate: mean over its elements of the best entailment probability from any claim quote."""
    pairs, index = [], []
    quotes = quotes[:24]
    for target in candidates:
        for row in elements_by_target.get(target, []):
            for quote in quotes:
                pairs.append((quote, row['element']))
                index.append((target, row['id']))
    if not pairs:
        return {}
    try:
        scores = models.entailment(pairs)
    except ModelError:
        return {}
    best = defaultdict(float)
    for (target, element), score in zip(index, scores):
        best[target, element] = max(best[target, element], score['entailment'])
    coverage = defaultdict(list)
    for (target, _), value in best.items():
        coverage[target].append(value)
    return {target: sum(values) / len(values) for target, values in coverage.items()}


def rerank(ordered, fused, elements_by_target, quotes, models, top=15, weight=0.1):
    """Blend the normalised fused score with element coverage for the leading candidates."""
    head = ordered[:top]
    coverage = element_coverage(head, elements_by_target, quotes, models)
    if not coverage:
        return ordered, {}
    peak = max(fused[t] for t in head) or 1
    blended = {t: (1 - weight) * fused[t] / peak + weight * coverage.get(t, 0.0) for t in head}
    return sorted(head, key=lambda t: (-blended[t], t)) + ordered[top:], {
        t: {'fused': round(fused[t] / peak, 4), 'coverage': round(coverage.get(t, 0.0), 4),
            'score': round(blended[t], 4)} for t in head}
