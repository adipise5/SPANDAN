"""Generate plain-language retrieval aids ("doc2query") for in-scope offences and add them to the KB corpus.

Statutes say "whoever, intending to take dishonestly any movable property..."; complainants say "someone
took my phone". For each offence, model A writes short example complaints from the section text and its
element checklist only. They are retrieval aids, not law: authority tier 5, kind 'commentary'.

    python kb/authoring/retrieval_aids.py kb            # generate
    python kb/authoring/retrieval_aids.py kb install    # filter with NLI and add to the corpus
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pydantic import Field  # noqa: E402

from spandan.models import LocalModels, ModelError, Response  # noqa: E402

SOURCE_ID = 'SRC-SPANDAN-AIDS'
PROMPT = ('You write example complaints for a search index used by police in India. Given a BNS offence, its '
          'section text and its elements, write 8 short, varied sentences (8 to 25 words) in plain English, the '
          'way a complainant, victim or witness in Gujarat would describe such an incident to police. Use '
          'everyday words, not legal terms. Vary the setting (home, road, market, village, phone, office), the '
          'people and the property. Every sentence must describe facts that fit this offence. Do not name the '
          'section or the offence.')


class Examples(Response):
    examples: list[str] = Field(min_length=3, max_length=12)


def main(root):
    root = Path(root)
    load = lambda p: [json.loads(l) for l in (root / p).read_text(encoding='utf-8').splitlines() if l]  # noqa: E731
    scope = json.loads((root / 'scope.json').read_text(encoding='utf-8'))['offences']
    provisions = {r['id']: r for r in load('law/provisions.jsonl')}
    elements = load('law/elements.jsonl')
    models = LocalModels()
    inventory = models.inventory()
    aids = {}
    try:
        for key in scope:
            row = provisions[key]
            data = {'title': row['title'], 'section_text': ' '.join(row['text'].split())[:1500],
                    'elements': [e['element'] for e in elements if e['provision'] == key]}
            for attempt in range(3):  # local models occasionally return malformed JSON
                try:
                    result = models.chat(models.a, 'Retrieval aids', PROMPT, data, Examples, [], inventory, 1200)
                    break
                except ModelError:
                    result = None
            if result is None:
                print(key, 'skipped after 3 attempts', flush=True)
                continue
            aids[key] = [' '.join(text.split()) for text in result.examples if 6 <= len(text.split()) <= 40]
            print(key, len(aids[key]), flush=True)
            save(aids, models.a)
    finally:
        models.close()
    print('wrote', save(aids, models.a))


def save(aids, model):
    path = Path(__file__).with_name('retrieval_aids.json')
    path.write_text(json.dumps({'model': model, 'prompt': PROMPT, 'aids': aids}, ensure_ascii=False, indent=1),
                    encoding='utf-8')
    return path


if __name__ == '__main__' and len(sys.argv) == 2:
    main(sys.argv[1])


def install(root, threshold=0.5):
    """Keep aids whose text entails at least one of the offence's elements (local NLI), then add them to the KB
    corpus as tier-5 'commentary' chunks that cite the section they were derived from."""
    root = Path(root)
    data = json.loads(Path(__file__).with_name('retrieval_aids.json').read_text(encoding='utf-8'))
    elements = [json.loads(l) for l in (root / 'law/elements.jsonl').read_text(encoding='utf-8').splitlines() if l]
    models = LocalModels()
    rows, kept, dropped = [], 0, 0
    try:
        for key, texts in data['aids'].items():
            checks = [e['element'] for e in elements if e['provision'] == key]
            scores = models.entailment([(text, element) for text in texts for element in checks])
            for i, text in enumerate(texts):
                best = max(s['entailment'] for s in scores[i * len(checks):(i + 1) * len(checks)])
                if best < threshold:
                    dropped += 1
                    continue
                kept += 1
                rows.append({'chunk_id': f'AID:{key}:{i + 1}', 'text': text, 'source_id': 'SRC-BNS-2023',
                             'locator': f'Retrieval aid derived from Section {key.split(":")[1]} by {data["model"]}; '
                                        f'not law (NLI support {best:.2f})',
                             'act': 'BNS', 'provisions': [key], 'kind': 'commentary', 'authority_tier': 5,
                             'effective_from': '2024-07-01', 'effective_to': None, 'language': 'en'})
    finally:
        models.close()
    path = root / 'corpus/chunks.jsonl'
    existing = [json.loads(l) for l in path.read_text(encoding='utf-8').splitlines() if l]
    rows = [r for r in existing if not r['chunk_id'].startswith('AID:')] + rows
    rows.sort(key=lambda r: r['chunk_id'])
    path.write_text(''.join(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n' for r in rows), encoding='utf-8')
    print(f'kept {kept}, dropped {dropped} aids')


if __name__ == '__main__' and len(sys.argv) > 2 and sys.argv[2] == 'install':
    install(sys.argv[1])
