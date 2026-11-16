"""Generate plain-language retrieval aids ("doc2query") for in-scope offences and add them to the KB corpus.

Statutes say "whoever, intending to take dishonestly any movable property..."; complainants say "someone
took my phone". For each offence, model A writes short example complaints from the section text and its
element checklist only. They are retrieval aids, not law: authority tier 5, kind 'commentary'.

    python kb/authoring/retrieval_aids.py kb
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pydantic import Field  # noqa: E402

from spandan.models import LocalModels, Response  # noqa: E402

SOURCE_ID = 'SRC-SPANDAN-AIDS'
PROMPT = ('You write example complaints for a search index used by police in India. Given a BNS offence, its '
          'section text and its elements, write 8 short, varied sentences (8 to 25 words) in plain English, the '
          'way a complainant, victim or witness in Gujarat would describe such an incident to police. Use '
          'everyday words, not legal terms. Vary the setting (home, road, market, village, phone, office), the '
          'people and the property. Every sentence must describe facts that fit this offence. Do not name the '
          'section or the offence.')


class Examples(Response):
    examples: list[str] = Field(min_length=4, max_length=10)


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
            result = models.chat(models.a, 'Retrieval aids', PROMPT, data, Examples, [], inventory, 900)
            aids[key] = [' '.join(text.split()) for text in result.examples if 8 <= len(text.split()) <= 40]
            print(key, len(aids[key]), flush=True)
    finally:
        models.close()
    path = Path(__file__).with_name('retrieval_aids.json')
    path.write_text(json.dumps({'model': models.a, 'prompt': PROMPT, 'aids': aids}, ensure_ascii=False, indent=1),
                    encoding='utf-8')
    print('wrote', path)


if __name__ == '__main__':
    main(sys.argv[1])
