"""v3: suggested values for the FIR fields an officer fills, read by rules from the case brief and the cleared claims.

Every suggestion names its source. Nothing here is saved: the FIR form shows the suggestions pre-filled and the officer
edits them before saving the review. No model is called.
"""

import re

from .component3 import cleared
from .component3_api import get_record

STATION = re.compile(r'\b([A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)?) Police Station(?:,\s*([A-Z][A-Za-z]+))?')
ACCUSED_WORDS = re.compile(r'\b(?:man|men|accused|youth|youths|rider|riders|thief|thieves|stranger|unknown person)\b', re.I)
PROPERTY_WORDS = re.compile(r'\b(?:phone|mobile|IMEI|Rs\.?|rupees|₹|cash|gold|chain|scooter|motorcycle|bike|car|vehicle|'
                            r'wallet|purse|laptop|jewell?ery|bag)\b', re.I)
SELF_INTRO = re.compile(r'^\s*(?:I,|My name is\b|I am\b)', re.I)


def _person(person):
    if not isinstance(person, dict) or not person.get('name'):
        return None
    parts = [person.get('rank'), person.get('name_latin') or person['name'],
             f"age {person['age']}" if person.get('age') else None, person.get('address'),
             f"mobile {person['mobile']}" if person.get('mobile') else None]
    return ', '.join(str(p) for p in parts if p)


def suggestions(conn, case_id, graph, incident=None, *, pilot=False):
    """{FIR field id: {'value': str, 'source': str}} for the officer-filled FIR fields."""
    brief = get_record(conn, case_id, 'case_brief') or {}
    fields = brief.get('fields', {})
    allowed = set((incident or {}).get('claim_ids', []))
    claims = [claim for key, claim in cleared(graph).items() if not pilot or key in allowed]
    root = [c for c in claims if c.get('document_id') == case_id]
    text = conn.execute('SELECT source_text FROM documents WHERE id=?', (case_id,)).fetchone()
    text = text[0] if text else ''
    out = {}

    def put(key, value, source):
        if value and str(value).strip() and key not in out:
            out[key] = {'value': str(value).strip()[:2000], 'source': source}

    station = fields.get('police_station') or {}
    if station.get('value'):
        put('FIR:FIELD:1', f"{station.get('latin') or ''} ({station['value']})".strip(), 'case brief · police station')
    elif m := STATION.search(text):
        put('FIR:FIELD:1', f"{m[1]} Police Station" + (f", {m[2]}" if m[2] else ''), 'complaint text · "' + m[0] + '"')

    if pilot:
        # Document-wide extracted facts cannot be assigned to a selected incident.
        fields = {}
    occurred = (fields.get('occurred') or {}).get('value') or {}
    if occurred.get('place_english') or occurred.get('place'):
        put('FIR:FIELD:6', occurred.get('place_english') or occurred['place'], 'case brief · place of offence')
    elif (labelled_location := fields.get('occurrence_location')) and labelled_location.get('value'):
        put('FIR:FIELD:6', labelled_location['value'], 'case brief · place of occurrence')
    places = [c for c in root if c.get('place') and c['polarity'] == 'affirmed' and c['kind'] == 'event']
    if places:
        put('FIR:FIELD:6', places[0]['place'], f"claim {places[0]['passage_id']} · {places[0]['reporter']}")

    complainant = _person((fields.get('complainant') or {}).get('value'))
    if complainant:
        put('FIR:FIELD:7', complainant, 'case brief · complainant')
    intro = next((c for c in root if SELF_INTRO.search(c['quote'])), None)
    if intro:
        put('FIR:FIELD:7', intro['quote'], f"claim {intro['passage_id']} · {intro['reporter']}")

    accused = (fields.get('accused') or {}).get('value') or {}
    people = [_person(p) for p in (accused.get('people') or [])] if isinstance(accused, dict) else []
    if people:
        put('FIR:FIELD:8', '; '.join(p for p in people if p), 'case brief · accused')
    elif isinstance(accused, dict) and accused.get('unknown') and accused.get('unknown_label'):
        # Only the wording printed on the form is suggested. A bare "Unknown accused" would be unsourced filler.
        put('FIR:FIELD:8', accused['unknown_label'], 'case brief · accused (wording on the form)')
    # The person described must be the claim's actor (not just a man mentioned in the sentence), and the claim must
    # come from the complaint itself, so a helpful passer-by is not listed as an accused.
    described = [c for c in root if ACCUSED_WORDS.search(c.get('actor') or '')
                 and c['polarity'] == 'affirmed' and c['kind'] in ('event', 'state', 'identity')][:4]
    if described:
        put('FIR:FIELD:8', 'Unknown accused, as described: ' + ' '.join(f'"{c["quote"]}" ({c["reporter"]})' for c in described),
            'claims ' + ', '.join(c['passage_id'] for c in described))

    items = []
    for vehicle in fields.get('vehicles', []):
        items.append(f"Vehicle {vehicle['value']}")
    for amount in (fields.get('amounts') or [])[:3]:
        items.append(f"₹{amount['rupees']:,}")
    owned = [c for c in root if PROPERTY_WORDS.search(c['quote']) and c['polarity'] == 'affirmed'
             and not ACCUSED_WORDS.search(c.get('actor') or '')]
    owned = sorted(owned, key=lambda c: not re.search(r'\d', c['quote']))[:3]  # numbers (IMEI, amounts) first
    if items:
        put('FIR:FIELD:9', '; '.join(items), 'case brief · identifiers')
    if owned:
        put('FIR:FIELD:9', ' '.join(f'"{c["quote"]}"' for c in owned), 'claims ' + ', '.join(c['passage_id'] for c in owned))

    # Action taken is recorded by the officer after registration; it is not suggested before anything was done.
    return out
