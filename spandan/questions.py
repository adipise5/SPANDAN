"""v7.3 question composer: one batched, pre-filled card per case instead of one generic question per held passage.

    GET  /api/cases/{case_id}/questions            the card
    POST /api/cases/{case_id}/questions/answers    several answers in one submission

The card lists every passage of the case (complaint and witness statements) that is waiting for the officer, grouped
by what is being asked (slot), in document order. Each item carries:

- the exact source span (document offsets) with a little text either side, so the UI can highlight it;
- the question in the officer's language and the checker's reason;
- the typed defects that the v7.2 repair loop could not fix;
- the best candidate English pre-filled (model A's latest, after any repair) plus the alternative (model B), so most
  items are a click ("confirm this English") rather than typed text;
- `answer` = `click` or `typed`, the kind of answer the item needs.

Composition is deterministic (no model call). A confirm is not a release: it records an officer choice, and the
checker verifies the chosen English against the original exactly as the existing "choose" review does (v3). Nothing is
pre-selected; each item needs its own action, and the card says how the item was checked, so the officer is not led
to rubber-stamp (design section 5.4). Answers are applied one by one; each reports its own result.
"""

import json

from .rules import digest
from .validation import QUESTIONS

QUESTIONS_VERSION = 'questions-v1'
CONTEXT_CHARS = 120
CLICK_SLOTS_EXCLUDED = {'language', 'length', 'transcription'}
CONFIRM_NOTE = 'Confirmed on the case question card: the pre-filled English matches the highlighted original.'


def _documents(conn, case_id):
    return conn.execute('''
        SELECT d.id, d.filename, d.source_text, d.officer_language, w.reporter FROM documents d
        LEFT JOIN witness_statements w ON w.document_id = d.id
        WHERE d.id = ? OR d.id IN (SELECT document_id FROM witness_statements WHERE case_id = ?)
        ORDER BY d.id = ? DESC, d.received_at, d.id
    ''', (case_id, case_id, case_id)).fetchall()


def _item(document, passage, language):
    result = json.loads(passage['result']) if passage['result'] else {}
    attempts = result.get('attempts') or []
    last = attempts[-1] if attempts else {}
    translations = last.get('translations') or {}
    slot = result.get('slot') or 'statement'
    text = document['source_text'] or ''
    start, end = passage['start'], passage['end']
    failed = [c for c in last.get('checks') or [] if not c.get('ok')]
    defects = ((result.get('repair') or {}).get('defects') or
               [{'check': c['name'], 'slot': c.get('slot', 'statement'), 'detail': str(c.get('detail', ''))[:300]}
                for c in failed])
    candidates = [{'version': version, 'english': translations[version]}
                  for version in ('A', 'B') if translations.get(version)]
    if slot == 'service':
        answer, action = 'click', 'retry'
    elif candidates and slot not in CLICK_SLOTS_EXCLUDED and passage['status'] == 'clarify':
        answer, action = 'click', 'confirm'
    else:
        answer, action = 'typed', 'clarify'
    return {
        'document_id': document['id'], 'document': document['filename'], 'reporter': document['reporter'],
        'passage_id': passage['id'], 'revision': passage['revision'], 'status': passage['status'],
        'slot': slot, 'question': result.get('question') or QUESTIONS.get(language, QUESTIONS['en']).get(
            slot, QUESTIONS['en']['statement']),
        'reason': result.get('reason'),
        'span': {'start': start, 'end': end, 'page': passage['page'],
                 'before': text[max(0, start - CONTEXT_CHARS):start], 'text': passage['effective_source'],
                 'after': text[end:end + CONTEXT_CHARS],
                 'corrected': passage['effective_source'] != passage['source']},
        'defects': defects[:6],
        'repair_rounds': (result.get('repair') or {}).get('rounds', 0),
        'candidates': candidates, 'best': candidates[0]['version'] if candidates else None,
        # v7.7: the dedicated translation model's English, shown for comparison only (it cannot be confirmed)
        'reference_english': (last.get('mt') or {}).get('english'),
        'answer': answer, 'suggested_action': action,
        'checked_by': sorted({c.get('layer') for c in last.get('checks') or [] if c.get('layer')}),
    }


def compose(conn, case_id):
    """The case's question card, or None if the case does not exist."""
    documents = _documents(conn, case_id)
    if not documents:
        return None
    items = []
    for document in documents:
        language = document['officer_language'] or 'en'
        for passage in conn.execute('''
                SELECT id, ordinal, page, start, end, source, effective_source, revision, status, result
                FROM passages WHERE document_id = ? AND status IN ('clarify', 'unresolved') ORDER BY ordinal
                ''', (document['id'],)):
            items.append(_item(document, passage, language))
    groups = {}
    for item in items:
        groups.setdefault(item['slot'], []).append(item)
    order = sorted(groups, key=lambda slot: (slot == 'service', -len(groups[slot]), slot))
    version = digest(json.dumps([[i['document_id'], i['passage_id'], i['revision']] for i in items]))
    return {'version_tag': QUESTIONS_VERSION, 'case_id': case_id, 'version': version, 'total': len(items),
            'clicks': sum(i['answer'] == 'click' for i in items), 'typed': sum(i['answer'] == 'typed' for i in items),
            'groups': [{'slot': slot, 'items': groups[slot]} for slot in order]}


def review_from_answer(answer, officer):
    """Translate one card answer into the existing passage review (validated by the caller's Review model)."""
    action = answer['action']
    if action == 'confirm':
        if not answer.get('version'):
            raise ValueError('Choose which English to confirm.')
        return {'revision': answer['revision'], 'officer': officer, 'action': 'choose',
                'answer': answer.get('answer') or CONFIRM_NOTE, 'version': answer['version'],
                'corrected_source': '', 'language': ''}
    return {'revision': answer['revision'], 'officer': officer, 'action': action,
            'answer': answer.get('answer') or '', 'version': answer.get('version'),
            'corrected_source': answer.get('corrected_source') or '', 'language': answer.get('language') or ''}
