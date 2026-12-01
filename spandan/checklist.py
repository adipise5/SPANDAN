"""v5: the investigation checklist as a situation model plus cited rules.

v4 built the checklist from a few fixed triggers (named accused -> "arrest procedure", vehicle -> "seizure") and
printed it as a flat list. v5 separates three things so each can be checked on its own:

1. The situation (`situation`): about 25 facts about the case that decide which steps apply (is the accused
   named, caught, unknown? was anyone injured or killed? is a child missing? was a vehicle stolen?). Each fact is
   True, False or unknown, and keeps the words it was read from. Rules read the form fields, the cited sections
   (their punishment comes from the Gazette text in the KB) and cue words in every document of the case. An
   officer's answer or an accepted evidence fact overrides a rule reading.
2. The rules (`checklist_rules.json`): every step says when it applies, what it rests on (a section of law, a
   binding court direction, or practice), how urgent it is, and which words in a case document show it was done.
3. The evaluation (`evaluate`): applies the rules to the situation in three-valued logic. A step whose condition
   is unknown is shown as "may apply" with the question that would decide it. Questions are ranked by how many
   steps their answer would decide (decision value, not curiosity). Steps already done in a case document are
   marked done, with the quote. Because the checklist is recomputed from the case record, it changes as statements,
   attachments and officer answers arrive.

Everything here is rules: no model runs, so the checklist is ready with the brief. `model_situation` (optional)
lets a small model propose answers for unknown facts; an answer counts only if its quote is found verbatim in the
documents.
"""

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

import regex

from .brief import ACTS, IPC_TO_BNS, _sections, ascii_digits

VERSION = 'checklist-v6.0'  # v6: generic reader (spandan.reader) for facts and completion
RULES_PATH = Path(__file__).with_name('checklist_rules.json')
GU = r'\p{Gujarati}'
NOT_GU = r'(?<![\p{Gujarati}])'
LEVEL_WEIGHT = {'law': 3, 'proof': 2, 'lead': 1}
URGENCY_ORDER = {'immediate': 0, 'early': 1, 'before_report': 2}
LEVEL_ORDER = {'law': 0, 'proof': 1, 'lead': 2}

# ---------------------------------------------------------------- offence categories from the cited sections


def _ranges(*spans):
    out = set()
    for span in spans:
        a, b = (span, span) if isinstance(span, int) else span
        out.update(range(a, b + 1))
    return out


BNS_CATEGORIES = {
    'theft': _ranges((303, 307)), 'robbery': _ranges((309, 313)), 'extortion': {308},
    'cheating': _ranges((316, 320)), 'hurt': _ranges((114, 125), 109, 121, 131, 132), 'death': _ranges((100, 106)),
    'sexual': _ranges((63, 79)), 'rape': _ranges((64, 71)), 'kidnapping': _ranges((137, 141), 87),
    'public_order': _ranges((189, 197)), 'disobedience': {223}, 'intimidation': {351, 352},
    'trespass': _ranges((329, 334)), 'mischief': _ranges((324, 328)), 'traffic': {281, 106, 125},
    'public_servant': {121, 132},
}
# Special laws in the data. Their offences are punishable with less than seven years; bail as noted. Draft, needs
# legal review (the KB has no punishment schedule for these Acts yet).
SPECIAL_ACTS = {'MVA': {'bailable': True}, 'GPA': {'bailable': True}, 'GAMBLING': {'bailable': True},
                'GP': {'bailable': True}, 'COPYRIGHT': {'bailable': None}, 'ARMS': {'bailable': False},
                'MONEYLENDERS': {'bailable': None}}
WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9,
         'ten': 10, 'fourteen': 14, 'twenty': 20}


def _punishment_from_text(text, sub):
    """Maximum years for one subsection of a BNS section, read from its Gazette text. None when unclear."""
    text = text.replace('\n', ' ')
    if sub:
        m = regex.search(r'\(' + regex.escape(sub) + r'\)\s*(.+?)(?=\(\d+\)\s*(?:Whoever|If|When|Where)|$)', text)
        text = m[1] if m else text
    # Only the punishment clauses count. The offence description can name other punishments: BNS 351(3) is a threat
    # "to cause an offence punishable with death or imprisonment for life", but is itself punishable with 7 years.
    clauses = regex.findall(r'punished with (.+?)(?:[;:]|\.(?:\s|$)|, and |$)', text)
    floor = regex.search(r'shall be punished shall not be less than (\w+) years?', text)  # BNS 311
    if floor:
        clauses.append(f'not be less than {floor[1]} years')
    if not clauses:
        return None
    text = ' | '.join(clauses)
    if regex.search(r'(?:^|\| )\s*(?:death|imprisonment for life)|(?:with|or|extend to) imprisonment for life', text):
        return 99.0
    years = [WORDS.get(w, 0) for w in regex.findall(r'(?:extend to|not exceeding) (\w+) years?', text)]
    years += [WORDS.get(w, 0) + 0.01 for w in regex.findall(r'not be less than (\w+) years?(?! but)', text)]
    months = [WORDS.get(w, 0) / 12 for w in regex.findall(r'(?:extend to|not exceeding) (\w+) months?', text)]
    values = [v for v in years + months if v]
    return max(values) if values else None


def offence_profile(sections, tables):
    """Categories, the highest punishment and bail for the cited sections, each traced to its section."""
    schedule = {row['provision']: row for row in (tables or {}).get('law/schedule.jsonl', [])}
    provisions = {row['id']: row for row in (tables or {}).get('law/provisions.jsonl', [])}
    categories, max_years, below_7, bailable, notes = {}, None, [], [], []
    numbers = []
    for item in sections:
        act, number, label = item['act'], item['section'], item['label']
        sub = regex.search(r'\((\d+)\)', label)
        if act == 'IPC':
            mapped = IPC_TO_BNS.get(label.split()[-1].split('(')[0].upper())
            if not mapped:
                continue
            act, number = 'BNS', mapped.split('(')[0]
            sub = regex.search(r'\((\d+)\)', mapped)
        if act == 'BNS':
            n = int(number)
            numbers.append((act, n, label))
            for name, members in BNS_CATEGORIES.items():
                if n in members:
                    categories.setdefault(name, label)
            years = None
            if prov := provisions.get(f'BNS:{n}'):
                years = _punishment_from_text(prov['text'], sub[1] if sub else None)
            if years is None and (row := schedule.get(f'BNS:{n}')):
                years = row.get('max_years')
            if years is not None:
                if max_years is None or years > max_years[0]:
                    max_years = (years, label)
            row = schedule.get(f'BNS:{n}')
            bailable.append(row.get('bailable') if row else None)
        elif act in SPECIAL_ACTS:
            below_7.append(label)
            bailable.append(SPECIAL_ACTS[act]['bailable'])
            numbers.append((act, int(number), label))
    known_below = bool(below_7) and max_years is None
    return {'categories': categories, 'max_years': max_years[0] if max_years else None,
            'max_years_section': max_years[1] if max_years else None, 'special_below_7': below_7,
            'all_below_7': (max_years is None and known_below) or (max_years is not None and max_years[0] <= 7),
            'bailable': (None if None in bailable else all(bailable)) if bailable else None,
            'cited': numbers, 'notes': notes}


def has_section(profile, act, *numbers):
    return next((label for a, n, label in profile['cited'] if a == act and (not numbers or n in numbers)), None)


# ---------------------------------------------------------------- the situation: facts that decide the checklist

FEATURES = {
    'accused_named': ('Is any accused known by name?', 'An accused is named', 'No accused is named'),
    'accused_unknown': ('Is any offender still unidentified?', 'An offender is not yet identified', 'Every offender is identified'),
    'accused_caught': ('Was an accused caught or arrested at the time?', 'An accused was caught on the spot', 'No accused was caught'),
    'accused_absconding': ('Did a named accused run away or is wanted?', 'A named accused ran away or is wanted', 'No named accused ran away'),
    'multiple_accused': ('Is more than one person accused?', 'More than one accused', 'One accused'),
    'victim_injured': ('Was anyone injured?', 'Someone was injured', 'No one was injured'),
    'victim_died': ('Did anyone die?', 'A person died', 'No death'),
    'victim_female': ('Is the victim a woman or girl (offence against her body or modesty, or a missing girl)?', 'The victim is a woman or girl', 'Not an offence against a woman'),
    'victim_minor': ('Is the victim under 18?', 'The victim is a child (under 18)', 'The victim is an adult'),
    'missing_person': ('Is a person missing or kidnapped?', 'A person is missing or kidnapped', 'No one is missing'),
    'vehicle_involved': ('Is a vehicle part of the offence?', 'A vehicle is part of the offence', 'No vehicle involved'),
    'vehicle_stolen': ('Was a vehicle stolen?', 'A vehicle was stolen', 'No vehicle stolen'),
    'property_lost': ('Was property or money taken?', 'Property or money was taken', 'No property was taken'),
    'property_seized': ('Was property seized at the scene?', 'Property was seized at the scene', 'Nothing was seized'),
    'weapon_used': ('Was a weapon used?', 'A weapon was used', 'No weapon'),
    'digital_evidence': ('Is there phone, app or online evidence (messages, calls by the accused, apps, a phone taken)?', 'There is phone, app or online evidence', 'No digital evidence'),
    'financial_trail': ('Did money move through banks, cheques or online transfers?', 'Money moved through banks, cheques or transfers', 'No money trail'),
    'alcohol': ('Was the accused drunk?', 'Drink is involved', 'No drink involved'),
    'public_place': ('Did it happen on a road or in a public place (where cameras are likely)?', 'It happened in a public place', 'Not in a public place'),
    'police_complainant': ('Is the complainant a police officer (State case)?', 'The complainant is a police officer', 'The complainant is a member of the public'),
    'group_offence': ('Was a crowd or unlawful assembly involved?', 'A crowd or unlawful assembly was involved', 'No crowd'),
    'road_accident': ('Was there a road accident?', 'There was a road accident', 'No road accident'),
    'hit_and_run': ('Did the driver leave the scene?', 'The driver left the scene', 'The driver did not leave'),
    'threat': ('Was anyone threatened?', 'A threat was made', 'No threat'),
}
GOLD_FEATURES = list(FEATURES)

C = regex.compile
CUES = {
    'unknown': C(r'અજાણ્ય[ાોીે]\s*(?:ચોર\s*)?(?:ઇસમ|ઈસમ|માણસ|આરોપી|શખ્સ|કાર|વાહન|ઇસમો|ચાર|બે|ત્રણ)|unknown (?:person|accused|thief|driver)', regex.I),
    'mob': C(r'ટોળ[ાુંુ]|એકસંપ|મળતીયા|\bcrowd\b|\bmob\b', regex.I),
    'caught': C(r'પકડા(?:ઇ|ઈ|ય|યેલ)|પકડી\s*પાડ|અટક\s*કર(?:ેલ|ી)|ઝડપી\s*પાડ|\bcaught\b|\barrested\b', regex.I),
    'fled': C(r'ના[સશ]ી\s*(?:ગયેલ|જઇ|જઈ|છૂટ|છુટ)|ભાગી\s*(?:ગયેલ|જઇ|જઈ)|વોન્ટેડ|હાજર\s*(?:મળી\s*આવેલ|મળેલ)\s*ન|absconding|\bwanted\b', regex.I),
    'many': C(r'આરોપીઓ|accused persons', regex.I),
    'injury': C(NOT_GU + r'(?:ઇજા|ઈજા)|લોહી(?:ની)?\s*(?:ફુટ|નીકળ|નિકળ)|ફ્રેક્ચર|ફેક્ચર|ટાંકા|injur|bleed|wound', regex.I),
    'no_injury': C(r'(?:ઇજા|ઈજા)\s*(?:થયેલ|થઇ|થઈ)?\s*(?:નથી|ન\s*હોય)|no injur', regex.I),
    'death': C(r'મરણ\s*(?:ગયેલ|જનાર|પામેલ|થયેલ)|મરણ\s*ગયેલાનુ|મૃત્યુ|મોત\s*(?:નીપજ|થયેલ|થયું)|લાશ|મૃતદેહ|\bdied\b|\bdeath\b|dead body', regex.I),
    'sexual': C(r'છેડતી|છેડછાડ|બળાત્કાર|દુષ્કર્મ|શારીરિક\s*અડપલા|બથ\s*ભર|molest|\brape|\bsexual', regex.I),
    'girl': C(r'દ[િી]કરી|ડો/ઓ|પુત્રી|બહેન|\bgirl\b|daughter', regex.I),
    'minor_word': C(r'સગીર|નાબાલિગ|\bminor\b|\bchild\b', regex.I),
    'age': C(r'ઉ\.?\s*વ\.?\s*[-.:]*\s*(\d{1,2})(?!\d)'),
    'missing': C(r'ગુમ\s*(?:થયેલ|થઇ|થઈ|થયા)|અપહરણ|ભાળ\s*મળ|ભગાડી|લલચાવી|ફોસલાવી|kidnap|\bmissing\b', regex.I),
    'guardianship': C(r'વાલીપણા'),
    'vehicle': C(r'મો\.?\s*સા\b|મો\.\s*સા|મોટર\s*સાય[કક]લ|એ[ક]?ટ[ીિ]વા|એક્ટ[ીિ]વા|સ્પ્લે[ન]?[ડન]ર|સ્પેન્ડર|ટુ\s*વ્હ[ીિ]લર|આઇસર|આયશર|ડમ્પર|ટ્રક|રીક્ષા|રિક્ષા|બાઇક|બોલેરો|કાર\s*ચાલક|વાહન\s*(?:નં|નંબર|ચાલક)|ગાડી\s*(?:નં|નંબર)|મોટરસાયકલ|motor\s*cycle|vehicle no|\bcar\b|\btruck\b', regex.I),
    'vehicle_act': C(r'ચલાવ|ચોરી|ટ[ક]્?કર|ટકકર|અકસ્માત|એ[ક]્?સીડન્ટ|એકસીડન્ટ|drove|driving|stole|accident', regex.I),
    'theft': C(r'ચોરી|લ[ુૂ]ંટ|ઉઘરાણી|પડાવી|છેતર|ઠગાઇ|ઠગાઈ|\btheft\b|stole|robb', regex.I),
    'seized': C(r'(?:મુદ્દામાલ|મુદામાલ)\s*(?:સાથે|કબ્જે|કબજે|જપ્ત)|(?:કબ્જે|કબજે|જપ્ત)\s*કર|ડીટેન|ડિટેન|\bseized\b', regex.I),
    'weapon': C(r'હથિયાર|છરી|છરો|તલવાર|પ[િી]સ્તોલ|ર[ીિ]વોલ્વર|તમંચો|ધારીય|ચપ્પુ|પાઇપ|ધોકા|ધોકો|સળીયા|લાકડી|પ[થત]્થર|knife|pistol|sword|\brod\b|weapon', regex.I),
    'digital': C(r'વો[ટ]?[્]?સ[્]?એપ|વોટ્સએપ|whats\s*app|મેસેજ|એપ્લ[ીિ]કેશન|ઓનલાઇન|ઓનલાઈન|સોશ[્ય]?[િી]?યલ|ઇન્સ્ટાગ્રામ|ફેસબુક|યુ\.?પી\.?આઇ|\bUPI\b|મોબાઇલ\s*ફોન\s*નંગ|(?:મોબાઇલ|મોબાઈલ)(?:ની|નો)?\s*(?:ચોરી|લ[ુૂ]ંટ)|(?:મોબાઇલ|મોબાઈલ)\s*કિ\.?\s*રૂ|\bonline\b|\bmessage', regex.I),
    'money': C(r'એકાઉન્ટ|બેં[ક]|બેન્ક|ચેકો|ચેક\s*(?:લખ|આપ|નં)|ઓનલાઇન|ઓનલાઈન|ટ્રાન્સફર|યુ\.?પી\.?આઇ|\bUPI\b|ગીરો\s*ખત|\baccount\b|\bbank\b|cheque', regex.I),
    'alcohol': C(r'પ[ીિ]ધેલ|કેફ[ીિ]|નશા|નશો|દારૂ|liquor|alcohol|drunk', regex.I),
    'public': C(r'રોડ|રસ્તા|હાઇવે|હાઈવે|સર્કલ|ચોકડી|મોલ|બજાર|સ્ટેન્ડ|પેટ્રોલ\s*પંપ|શો\s*-?\s*રૂમ|જાહેરમા|જાહેર\s*(?:જગ્યા|રસ્તા|સ્થળ)|ખુલ્લી\s*જગ્યા|ગેટ\s*પાસે|પાર્ક[િી]ં?ગ|\broad\b|highway|market|public place', regex.I),
    'address': C(r'(?:રહે|રહેવાસી|સરનામ[ુું]|મુળ\s*રહે|હાલ\s*રહે)[\s.:\-]*[^\n]{0,90}'),
    'police_style': C(r'શ્ર[ીિ]\s*સ\.?\s*ત|સ\.\s*ત\.?\s*(?:ફર|આ\.?\s*પો|અ\.?\s*પો|અ\.?\s*હે|પો)|સરકાર\s*તરફે|(?:પેટ્રોલ[ીિ]ંગ|પેટ્રોલીગ|વાહન\s*ચેક[ીિ]ંગ|ડ્રાઇવ\s*રાખેલ|ટ્રાફ[ીિ]ક\s*કામગીરી|ખાનગી\s*રાહે\s*બાતમી|ખાનગીરાહેબાતમી)'),
    'accident': C(r'અકસ્માત|એ[ક]્?સીડન્ટ|એકસીડન્ટ|ટ[ક]્?કર|ટકકર|અથડા|accident|collision', regex.I),
    'left_scene': C(r'(?:ના[સશ]ી|ભાગી)\s*(?:જઈ|જઇ|ગયેલ)|(?:લઈ|લઇ)\s*જતો\s*રહેલ|ફરાર|\bfled\b|ran away', regex.I),
    'threat': C(r'ધમકી|threat', regex.I),
    'accused_name': C(r'આરોપી(?:ઓ)?\s+(\p{Gujarati}{2,}(?:ભાઇ|ભાઈ|સિંહ|સિંગ|જી|કુમાર|બેન|લાલ))(?:\s+\p{Gujarati}+){0,3}(?:\s*(?:તથા|અને|,)\s*(\p{Gujarati}{2,}(?:ભાઇ|ભાઈ|સિંહ|જી|કુમાર|બેન|લાલ)))?'),
    'accused_header': C(r'આરોપી(?:ઓ)?\s*[:\-–;]+\s*([^\n]{0,80})'),
}


def _norm(text):
    return regex.sub(r'\s+', ' ', text or '')


class Docs:
    """The case documents as one searchable corpus. A match keeps its document and offsets."""

    def __init__(self, documents):
        self.docs = [d for d in documents if d.get('text')]
        self.norm = [(d, _norm(ascii_digits(d['text']))) for d in self.docs]

    def find(self, pattern, *, kinds=None, strip_addresses=False, scope=None):
        for doc, text in self.norm:
            if kinds and doc.get('kind') not in kinds:
                continue
            if scope is not None:
                text = scope
            if strip_addresses:
                text = CUES['address'].sub(lambda m: ' ' * len(m[0]), text)
            m = pattern.search(text)
            if m:
                return {'doc': doc.get('id'), 'doc_name': doc.get('name'), 'quote': _quote(text, m), 'start': m.start()}
            if scope is not None:
                return None
        return None

    def findall(self, pattern, kinds=None):
        for doc, text in self.norm:
            if kinds and doc.get('kind') not in kinds:
                continue
            for m in pattern.finditer(text):
                yield doc, text, m


def _near(docs, pattern, anchor, window):
    """The first match of `pattern` with `anchor` within `window` characters (a vehicle word next to 'drove')."""
    for doc, text, m in docs.findall(pattern):
        around = text[max(0, m.start() - window):m.end() + window]
        if anchor.search(around):
            return {'doc': doc.get('id'), 'doc_name': doc.get('name'), 'quote': _quote(text, m), 'start': m.start()}
    return None


def _quote(text, m, pad=40):
    a, b = max(0, m.start() - pad), min(len(text), m.end() + pad)
    return ('…' if a else '') + text[a:b].strip() + ('…' if b < len(text) else '')


def _fact(value, source, why, hit=None):
    out = {'value': value, 'source': source, 'why': why}
    if hit:
        out.update(quote=hit['quote'], doc=hit['doc'])
    return out


def situation(documents, fields, profile, *, facts=None, answers=None, readings=None, cues=True, reader_mode='fill'):
    """Read the situation features. Returns {feature: {value, source, why, quote?}}; value is True, False or None.

    v6: `readings` are the generic reader's answers (spandan.reader.read_facts). A yes or no with its sentence
    replaces what the phrase lists read or left unknown; it never replaces the form, the cited sections, accepted
    evidence or an officer answer. `cues=False` switches the phrase lists off (the benchmark's unseen-wording test)."""
    docs = Docs(documents if cues else [])
    fields = fields or {}
    cat = profile['categories']
    out = {}

    def cue(name, **kw):
        return docs.find(CUES[name], **kw)

    def section_fact(category):
        return cat.get(category)

    accused = (fields.get('accused') or {}).get('value') or {}
    people = [p for p in (accused.get('people') or []) if isinstance(p, dict) and (p.get('name') or '').strip()]
    complainant = (fields.get('complainant') or {}).get('value') or {}
    complainants = complainant if isinstance(complainant, list) else [complainant]

    # accused
    header = cue('accused_header', kinds=('complaint',))
    if people:
        out['accused_named'] = _fact(True, 'form', 'Accused named on the form: ' + ', '.join(
            p.get('name_latin') or p['name'] for p in people[:3]))
    elif (named := cue('accused_name')):
        out['accused_named'] = _fact(True, 'text', 'The narrative names the accused', named)
    elif header and not regex.search(r'અજાણ્ય', header['quote']):
        out['accused_named'] = _fact(True, 'text', 'The accused line names a person', header)
    elif accused.get('unknown') or (header and regex.search(r'અજાણ્ય', header['quote'])):
        out['accused_named'] = _fact(False, 'form', 'The form names no accused')
    else:
        out['accused_named'] = _fact(None, 'unknown', 'The form does not show the accused')
    hit = cue('unknown') or (cue('mob') if section_fact('public_order') or cue('mob') else None)
    if accused.get('unknown'):
        out['accused_unknown'] = _fact(True, 'form', 'The form says the accused is unknown')
    elif hit:
        out['accused_unknown'] = _fact(True, 'text', 'Unidentified offenders are mentioned', hit)
    else:
        out['accused_unknown'] = _fact(False, 'text', 'No unidentified offender is mentioned')
    hit = cue('caught')
    arrested = any(p.get('arrested') is True for p in people)
    out['accused_caught'] = (_fact(True, 'form', 'The form records an arrest') if arrested else
                             _fact(True, 'text', 'The accused was caught', hit) if hit else
                             _fact(False, 'text', 'No arrest or capture is mentioned'))
    wanted = [p for p in people if p.get('wanted')]
    hit = cue('fled')
    if wanted:
        out['accused_absconding'] = _fact(True, 'form', 'Wanted on the form: ' + ', '.join(
            p.get('name_latin') or p['name'] for p in wanted))
    elif hit and out['accused_named']['value']:
        out['accused_absconding'] = _fact(True, 'text', 'A named accused ran away or was not found', hit)
    else:
        out['accused_absconding'] = _fact(False, 'text', 'No named accused is said to have run away')
    hit = cue('many')
    if len(people) > 1:
        out['multiple_accused'] = _fact(True, 'form', f'{len(people)} accused on the form')
    elif hit:
        out['multiple_accused'] = _fact(True, 'text', 'More than one accused', hit)
    elif (pair := next((m for _, _, m in docs.findall(CUES['accused_name']) if m[2]), None)):
        out['multiple_accused'] = _fact(True, 'text', 'Two accused are named: ' + pair[1] + ', ' + pair[2])
    elif out['accused_named']['value'] and out['accused_unknown']['value']:
        out['multiple_accused'] = _fact(True, 'text', 'Named and unidentified accused')
    else:
        out['multiple_accused'] = _fact(False, 'text', 'One accused')

    # victim
    violent = any(section_fact(c) for c in ('hurt', 'robbery', 'sexual', 'public_order', 'death'))
    hit, none = cue('injury'), cue('no_injury')
    if section_fact('hurt'):
        out['victim_injured'] = _fact(True, 'section', 'Hurt is charged: ' + section_fact('hurt'))
    elif hit and not none:
        out['victim_injured'] = _fact(True, 'text', 'Injuries are mentioned', hit)
    elif none:
        out['victim_injured'] = _fact(False, 'text', 'The documents say no one was injured', none)
    elif violent or cue('accident'):
        out['victim_injured'] = _fact(None, 'unknown', 'A violent or traffic offence, but injuries are not mentioned')
    else:
        out['victim_injured'] = _fact(False, 'text', 'No injury is mentioned')
    hit = cue('death')
    out['victim_died'] = (_fact(True, 'section', 'A death offence is charged: ' + section_fact('death'))
                          if section_fact('death') and has_section(profile, 'BNS', *range(100, 107)) else
                          _fact(True, 'text', 'A death is mentioned', hit) if hit else
                          _fact(False, 'text', 'No death is mentioned'))
    hit = cue('missing')
    out['missing_person'] = (_fact(True, 'section', 'Kidnapping is charged: ' + section_fact('kidnapping'))
                             if section_fact('kidnapping') else
                             _fact(True, 'text', 'A person is missing or was taken', hit) if hit else
                             _fact(False, 'text', 'No one is said to be missing'))
    hit, girl = cue('sexual'), cue('girl')
    if section_fact('sexual'):
        out['victim_female'] = _fact(True, 'section', 'An offence against a woman is charged: ' + section_fact('sexual'))
    elif has_section(profile, 'BNS', 87):
        out['victim_female'] = _fact(True, 'section', 'BNS 87 (kidnapping a woman) is charged')
    elif hit and profile['cited']:
        out['victim_female'] = _fact(None, 'unknown', 'Harassment of a woman is mentioned but no offence against a '
                                     'woman is charged: is she a victim in this case?', hit)
    elif hit:
        out['victim_female'] = _fact(True, 'text', 'Sexual harassment or assault is described', hit)
    elif out['missing_person']['value'] and girl:
        out['victim_female'] = _fact(True, 'text', 'The missing person is a girl', girl)
    else:
        out['victim_female'] = _fact(False, 'text', 'Not an offence against a woman')
    child = None
    for doc, text, m in docs.findall(CUES['age']):
        if int(m[1]) < 18:
            child = {'doc': doc.get('id'), 'quote': _quote(text, m), 'start': m.start()}
            break
    hit = cue('minor_word')
    if child:
        out['victim_minor'] = _fact(True, 'text', 'An age under 18 is given', child)
    elif section_fact('kidnapping') and cue('guardianship'):
        out['victim_minor'] = _fact(True, 'section', 'Kidnapping from lawful guardianship: the victim is a child',
                                    cue('guardianship'))
    elif hit:
        out['victim_minor'] = _fact(True, 'text', 'A child is mentioned', hit)
    elif out['missing_person']['value'] or section_fact('sexual'):
        out['victim_minor'] = _fact(None, 'unknown', "The victim's age is not given")
    else:
        out['victim_minor'] = _fact(False, 'text', 'No child victim is mentioned')

    # property and vehicles
    vehicles = fields.get('vehicles') or []
    hit = _near(docs, CUES['vehicle'], CUES['vehicle_act'], 120)
    traffic = has_section(profile, 'MVA') or (has_section(profile, 'BNS', 281, 106, 125))
    if has_section(profile, 'MVA'):
        out['vehicle_involved'] = _fact(True, 'section', 'Motor Vehicles Act is charged: ' + has_section(profile, 'MVA'))
    elif vehicles:
        out['vehicle_involved'] = _fact(True, 'form', 'Vehicle number ' + vehicles[0]['value'])
    elif hit:
        out['vehicle_involved'] = _fact(True, 'text', 'A vehicle is described', hit)
    else:
        out['vehicle_involved'] = _fact(False, 'text', 'No vehicle is described')
    taking = section_fact('theft') or section_fact('robbery')
    if taking and out['vehicle_involved']['value'] and not has_section(profile, 'MVA'):
        out['vehicle_stolen'] = _fact(True, 'section', f'{taking} with a vehicle described')
    else:
        out['vehicle_stolen'] = _fact(False, 'text', 'No vehicle theft')
    hit = cue('theft')
    lost = section_fact('theft') or section_fact('robbery') or section_fact('extortion') or section_fact('cheating')
    out['property_lost'] = (_fact(True, 'section', 'A property offence is charged: ' + lost) if lost else
                            _fact(True, 'text', 'Property was taken', hit) if hit and not has_section(profile, 'GAMBLING') else
                            _fact(False, 'text', 'No property was taken'))
    hit = cue('seized')
    out['property_seized'] = (_fact(True, 'text', 'Property was seized', hit) if hit else
                              _fact(False, 'text', 'No seizure is mentioned'))
    hit = cue('weapon')
    out['weapon_used'] = (_fact(True, 'section', 'Arms Act is charged') if has_section(profile, 'ARMS') else
                          _fact(True, 'text', 'A weapon is described', hit) if hit else
                          _fact(False, 'text', 'No weapon is described'))
    hit = cue('digital')
    out['digital_evidence'] = (_fact(True, 'text', 'Phones, apps or online activity are described', hit) if hit else
                               _fact(False, 'text', 'No phone or online evidence is described'))
    hit = cue('money')
    out['financial_trail'] = (_fact(True, 'text', 'Bank, cheque or online payments are described', hit) if hit else
                              _fact(False, 'text', 'No money trail is described'))
    hit = cue('alcohol')
    out['alcohol'] = (_fact(True, 'section', 'Prohibition Act is charged') if has_section(profile, 'GPA') else
                      _fact(True, 'text', 'Drink is described', hit) if hit else
                      _fact(False, 'text', 'No drink is described'))
    place = ((fields.get('occurred') or {}).get('value') or {}).get('place') or ''
    hit = docs.find(CUES['public'], scope=_norm(place)) if place else None
    hit = hit or cue('public', strip_addresses=True)
    if hit:
        out['public_place'] = _fact(True, 'text', 'A road or public place', hit)
    elif any(section_fact(c) for c in ('theft', 'robbery', 'hurt', 'traffic', 'death')):
        out['public_place'] = _fact(None, 'unknown', 'The place type is not clear')
    else:
        out['public_place'] = _fact(False, 'text', 'Not described as a public place')
    ranked = [p for p in complainants if isinstance(p, dict) and (p.get('rank') or p.get('badge'))]
    hit = cue('police_style', kinds=('complaint',))
    out['police_complainant'] = (_fact(True, 'form', 'The complainant is an officer: ' + (ranked[0].get('rank') or 'badge ' + str(ranked[0].get('badge'))))
                                 if ranked else _fact(True, 'text', 'A State complaint by police', hit) if hit else
                                 _fact(False, 'form', 'The complainant is a member of the public'))
    hit = cue('mob')
    out['group_offence'] = (_fact(True, 'section', 'Unlawful assembly is charged: ' + section_fact('public_order'))
                            if section_fact('public_order') else
                            _fact(True, 'text', 'A crowd is described', hit) if hit else
                            _fact(False, 'text', 'No crowd is described'))
    hit = cue('accident')
    out['road_accident'] = (_fact(True, 'text', 'A road accident is described', hit)
                            if hit and out['vehicle_involved']['value'] else
                            _fact(False, 'text', 'No road accident is described'))
    hit = cue('left_scene')
    if out['road_accident']['value'] and (has_section(profile, 'MVA', 134) or hit):
        out['hit_and_run'] = _fact(True, 'section' if not hit else 'text', 'The driver left the scene', hit)
    else:
        out['hit_and_run'] = _fact(False, 'text', 'Not a hit and run')
    hit = cue('threat')
    out['threat'] = (_fact(True, 'section', 'Criminal intimidation is charged') if section_fact('intimidation') else
                     _fact(True, 'text', 'A threat is described', hit) if hit else
                     _fact(False, 'text', 'No threat is described'))

    # v6: the generic reader (spandan.reader). reader_mode 'fill' (the default, chosen on the benchmark): the model
    # settles only facts the rules left unknown; an answer it is trusted on (measured per fact on the dev split,
    # reader_trust.json) is used, any other is attached to the officer's question as a suggestion with its sentence.
    # 'calibrated' (for a stronger model): it may also read facts the phrase lists read, and an untrusted answer that
    # disagrees becomes a question. With 4B models 'calibrated' tripled officer actions (docs/v6/RESULTS.md).
    for key, reading in (readings or {}).items():
        if key not in out or out[key]['source'] not in ('text', 'unknown') or reading.get('answer') not in ('yes', 'no'):
            continue
        if reader_mode == 'fill' and out[key]['value'] is not None:
            continue
        value = reading['answer'] == 'yes'
        hit = {'quote': reading.get('quote', ''), 'doc': reading.get('doc')} if reading.get('quote') else None
        if reading.get('trust', 'auto') == 'auto':
            out[key] = _fact(value, 'model', 'Read from the case file by the model', hit)
        elif out[key]['value'] != value:
            out[key] = {**_fact(None, 'model_suggests', 'The model reads this as ' + ('yes' if value else 'no')
                                + '; please confirm.', hit), 'suggested': value}
    # accepted evidence facts, then officer answers, override the rule reading
    for fact in facts or []:
        kind = fact.get('kind')
        target = {'vehicle': 'vehicle_involved', 'bank_account': 'financial_trail', 'cctv': 'public_place',
                  'arrest': 'accused_caught', 'weapon': 'weapon_used', 'injury': 'victim_injured'}.get(kind)
        if target and out[target]['value'] is not True:
            out[target] = _fact(True, 'evidence', f'Accepted evidence: {kind} {fact.get("value", "")}'.strip())
    for key, value in (answers or {}).items():
        if key in out and value in (True, False):
            out[key] = _fact(value, 'officer', 'Answered by the officer')
    # Nobody named means somebody is still unidentified, whatever words the text used for it.
    named, unknown = out['accused_named'], out['accused_unknown']
    if named['value'] is False and named['source'] in ('form', 'officer', 'model') and unknown['value'] is not True \
            and unknown['source'] not in ('officer', 'form', 'evidence'):
        out['accused_unknown'] = _fact(True, named['source'], 'No accused is named, so the offender is not yet identified')
    return out


# ---------------------------------------------------------------- three-valued conditions


def AND(*xs):
    return False if any(x is False for x in xs) else None if any(x is None for x in xs) else True


def OR(*xs):
    return True if any(x is True for x in xs) else None if any(x is None for x in xs) else False


def NOT(x):
    return None if x is None else not x


class Ctx:
    def __init__(self, sit, profile, extra):
        self.sit, self.profile, self.extra, self.used = sit, profile, extra, []

    def __call__(self, name):
        self.used.append(name)
        return self.sit[name]['value']

    def cat(self, name):
        label = self.profile['categories'].get(name)
        if label:
            self.used.append('section:' + label)
        return bool(label)

    def section(self, act, *numbers):
        label = has_section(self.profile, act, *numbers)
        if label:
            self.used.append('section:' + label)
        return bool(label)


def _max7(c):
    p = c.profile
    if p['max_years'] is not None:
        c.used.append('punishment')
        return p['max_years'] >= 7
    return False if p['special_below_7'] else None


def _upto7(c):
    p = c.profile
    if p['max_years'] is not None or p['special_below_7']:
        c.used.append('punishment')
        return bool(p['all_below_7'])
    return None


CONDITIONS = {
    'has_scene': lambda c: OR(*(c.cat(x) for x in ('theft', 'robbery', 'hurt', 'death', 'traffic', 'kidnapping',
                                                    'sexual', 'public_order', 'trespass', 'mischief')),
                              c('victim_injured'), c('victim_died'), c('road_accident'), c('property_lost')),
    'max_years_7': _max7,
    'cctv_relevant': lambda c: AND(c('public_place'), OR(c('accused_unknown'), c.cat('theft'), c.cat('robbery'),
                                                         c('road_accident'), c('missing_person'), c('vehicle_stolen'))),
    'sexual_offence': lambda c: OR(c.cat('sexual'), AND(c('victim_female'), NOT(c('missing_person')))),
    'rape_offence': lambda c: c.cat('rape'),
    'missing_child': lambda c: AND(c('missing_person'), c('victim_minor')),
    'victim_minor': lambda c: c('victim_minor'),
    'victim_injured': lambda c: c('victim_injured'),
    'victim_died': lambda c: c('victim_died'),
    'accident_with_victim': lambda c: AND(c('road_accident'), OR(c('victim_injured'), c('victim_died'))),
    'road_accident': lambda c: c('road_accident'),
    'hit_and_run': lambda c: c('hit_and_run'),
    'driver_offence': lambda c: OR(c.section('MVA'), AND(OR(c.cat('traffic'), c('road_accident')), c('vehicle_involved'))),
    'drunk_driving': lambda c: OR(c.section('MVA', 185), AND(c('alcohol'), c('vehicle_involved'), NOT(c('vehicle_stolen')))),
    'act_gpa_66': lambda c: c.section('GPA', 66),
    'alcohol': lambda c: c('alcohol'),
    'seizure_relevant': lambda c: OR(c('property_seized'), AND(c('alcohol'), c('vehicle_involved')),
                                     AND(c('road_accident'), c('vehicle_involved')), c('weapon_used'),
                                     c.section('GAMBLING'), c.section('COPYRIGHT'), c.section('GPA', 65)),
    'expert_relevant': lambda c: OR(c('weapon_used'), c.section('COPYRIGHT'), c.section('GPA', 65),
                                    AND(c('digital_evidence'), c('property_seized'))),
    'vehicle_stolen': lambda c: c('vehicle_stolen'),
    'property_lost': lambda c: c('property_lost'),
    'property_alert': lambda c: AND(c('property_lost'), c('accused_unknown'), NOT(c('vehicle_stolen')),
                                    NOT(c.cat('extortion'))),
    'accused_unknown': lambda c: c('accused_unknown'),
    'identification_relevant': lambda c: AND(c('accused_unknown'), OR(c.cat('robbery'), c.cat('hurt'),
                                                                      c.cat('sexual'), c('group_offence'))),
    'notice_35_3': lambda c: AND(OR(c('accused_named'), c('accused_caught')), _upto7(c)),
    'arrest_relevant': lambda c: OR(c('accused_caught'), AND(c('accused_named'), NOT(_upto7(c)))),
    'custody_clock': lambda c: AND(c('accused_caught'), NOT(c.profile['bailable'])),
    'accused_absconding': lambda c: c('accused_absconding'),
    'accused_named': lambda c: c('accused_named'),
    'digital_evidence': lambda c: c('digital_evidence'),
    'financial_trail': lambda c: c('financial_trail'),
    'act_moneylenders': lambda c: c.section('MONEYLENDERS'),
    'disobedience_223': lambda c: OR(c.section('BNS', 223), c.section('IPC', 188)),
    'group_offence': lambda c: c('group_offence'),
    'weapon_used': lambda c: c('weapon_used'),
    'act_gambling': lambda c: c.section('GAMBLING'),
    'act_copyright': lambda c: c.section('COPYRIGHT'),
    'public_servant_hurt': lambda c: OR(c.cat('public_servant'), AND(c('police_complainant'), c('victim_injured'),
                                                                     NOT(c('alcohol')))),
    'delay_in_report': lambda c: c.extra.get('delay_days') is not None and c.extra['delay_days'] > 1,
    'civilian_complainant': lambda c: NOT(c('police_complainant')),
}


@lru_cache(maxsize=4)
def _load_rules(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def rules(path=RULES_PATH):
    return _load_rules(str(path))


def _condition(item, ctx):
    when = item['when']
    if when is True:
        return True
    return CONDITIONS[when](ctx)


NEGATION = regex.compile(r'^(?:\s*ન\s*(?:હતી|હતો|હતા|હોય|થ)|.{0,30}?(?:બાકી|કરવાનુ|કરવાનું|કરવા\s*માટે|કરવાની|કરાવવા|નથી|નહી|નહીં|\bnot\b|pending|to be\b))', regex.I)


def completion(item, docs):
    """The first document passage showing the step was done, unless the words around it say it is still to do."""
    for pattern in item.get('done') or []:
        compiled = _compiled(pattern)
        for doc, text, m in docs.findall(compiled):
            if NEGATION.match(text[m.end():m.end() + 40]):
                continue
            return {'doc': doc.get('id'), 'doc_name': doc.get('name'), 'kind': doc.get('kind'), 'quote': _quote(text, m)}
    return None


@lru_cache(maxsize=512)
def _compiled(pattern):
    return regex.compile(pattern, regex.I)


def _delay_days(fields):
    occurred = ((fields.get('occurred') or {}).get('value') or {}).get('dates') or []
    reported = ((fields.get('reported') or {}).get('value') or {}).get('dates') or []
    try:
        if occurred and reported:
            return (date.fromisoformat(min(reported)) - date.fromisoformat(max(occurred))).days
    except ValueError:
        return None
    return None


def _why(ctx, sit, profile):
    lines, seen = [], set()
    for name in ctx.used:
        if name in seen:
            continue
        seen.add(name)
        if name == 'punishment':
            if profile['max_years'] is not None:
                years = profile['max_years']
                text = 'life or death' if years >= 99 else f'{years:g} years' if years == int(years) else f'at least {int(years)} years'
                lines.append({'text': f'Highest punishment: {text} ({profile["max_years_section"]})'})
            elif profile['special_below_7']:
                lines.append({'text': 'Special-law offences punishable with less than 7 years: ' + ', '.join(profile['special_below_7'])})
        elif name.startswith('section:'):
            lines.append({'text': 'Section cited: ' + name.split(':', 1)[1]})
        elif name in sit and sit[name]['value'] is not None:
            fact = sit[name]
            label = FEATURES[name][1] if fact['value'] else FEATURES[name][2]
            lines.append({'text': label, 'detail': fact['why'], 'quote': fact.get('quote'), 'source': fact['source']})
    return lines


def evaluate(documents, fields, sections, tables=None, *, facts=None, answers=None, decisions=None, rule_set=None,
             profile=None, readings=None, done_readings=None, cues=True, reader_mode='fill'):
    """The checklist for a case. `documents` = [{id, name, kind, text}] with the complaint first; `sections` = the
    cited sections ({act, section, label}); `answers` = officer answers {feature: bool}; `decisions` = officer
    decisions per item {item_id: {status: done|not_applicable, note}}."""
    rule_set = rule_set or rules()
    fields = fields or {}
    profile = profile or offence_profile(sections or [], tables)
    sit = situation(documents, fields, profile, facts=facts, answers=answers, readings=readings, cues=cues,
                    reader_mode=reader_mode)
    extra = {'delay_days': _delay_days(fields)}
    docs = Docs(documents if cues else [])
    done_readings = done_readings or {}

    def completion_of(item):
        # v6: the reader's yes adds a step done in words the phrase lists do not know; its no overrules a phrase hit
        # (an order or a pending request that the negation check missed)
        reading = done_readings.get(item['id']) or {}
        if reading.get('answer') == 'yes':
            return {'doc': reading.get('doc'), 'doc_name': reading.get('doc_name'), 'quote': reading.get('quote'),
                    'source': 'model'}
        if reading.get('answer') == 'no':
            return None
        return completion(item, docs)
    items = []
    for item in rule_set['items']:
        ctx = Ctx(sit, profile, extra)
        applies = _condition(item, ctx)
        if applies is False:
            done = completion_of(item) if item.get('show_if_done') else None
            if done:
                items.append({'id': item['id'], 'title': item['title'], 'level': item['level'], 'urgency': item['urgency'],
                              'phase': item['phase'], 'basis': item['basis'], 'status': 'done', 'required': False,
                              'why': [{'text': 'Done although the rules did not require it for this case'}],
                              'depends_on': [], 'done_in_record': done, 'decision': None})
            continue
        unknown = sorted({u for u in ctx.used if u in sit and sit[u]['value'] is None})
        if applies is None and 'punishment' in ctx.used and not unknown:
            unknown = ['sections']
        done = completion_of(item)  # a step found done settles a 'may apply' too
        decision = (decisions or {}).get(item['id'])
        status = ('done' if done else 'open') if applies else 'possible'
        if decision and decision.get('status') in ('done', 'not_applicable'):
            status = 'officer_' + decision['status']
        why = _why(ctx, sit, profile)
        if item['id'] == 'DELAY_REASON':
            why = [{'text': f'Reported {extra["delay_days"]} days after the offence'}]
        items.append({'id': item['id'], 'title': item['title'], 'level': item['level'], 'urgency': item['urgency'],
                      'phase': item['phase'], 'basis': item['basis'], 'status': status, 'required': applies is True,
                      'why': why,
                      'depends_on': unknown, 'done_in_record': done, 'decision': decision})
    items.sort(key=lambda i: (i['status'] in ('done', 'officer_done', 'officer_not_applicable'), i['status'] == 'possible',
                              URGENCY_ORDER[i['urgency']], LEVEL_ORDER[i['level']]))
    return {'version': VERSION, 'rules_version': rule_set['version'], 'rules_status': rule_set['status'],
            'documents': [{'id': d.get('id'), 'name': d.get('name'), 'kind': d.get('kind')} for d in documents],
            'situation': sit, 'offence': profile,
            'items': items, 'questions': questions(sit, profile, extra, rule_set),
            'summary': _summary(items)}


def _summary(items):
    count = lambda pred: sum(1 for i in items if pred(i))
    return {'open': count(lambda i: i['status'] == 'open'), 'done': count(lambda i: i['status'] in ('done', 'officer_done')),
            'possible': count(lambda i: i['status'] == 'possible'),
            'immediate_open': count(lambda i: i['status'] == 'open' and i['urgency'] == 'immediate'),
            'law_open': count(lambda i: i['status'] == 'open' and i['level'] == 'law')}


def applicable_ids(sit, profile, extra=None, rule_set=None):
    """{item_id: True|None} for the items whose condition is not False (used for questions and the benchmark)."""
    rule_set = rule_set or rules()
    out = {}
    for item in rule_set['items']:
        value = _condition(item, Ctx(sit, profile, extra or {}))
        if value is not False:
            out[item['id']] = value
    return out


def questions(sit, profile, extra, rule_set=None):
    """Unknown facts ranked by decision value: how many steps (weighted law 3, proof 2, lead 1) the answer settles."""
    rule_set = rule_set or rules()
    levels = {i['id']: i['level'] for i in rule_set['items']}
    titles = {i['id']: i['title'] for i in rule_set['items']}
    base = applicable_ids(sit, profile, extra, rule_set)
    out = []
    for name, fact in sit.items():
        if fact['value'] is not None:
            continue
        settled, adds = set(), set()
        for value in (True, False):
            trial = {**sit, name: {**fact, 'value': value}}
            after = applicable_ids(trial, profile, extra, rule_set)
            for key in set(base) | set(after):
                if base.get(key, False) is None and after.get(key, False) is not None:
                    settled.add(key)
                if value and after.get(key) is True and base.get(key) is not True:
                    adds.add(key)
        score = sum(LEVEL_WEIGHT[levels[k]] for k in settled)
        # Ask only when a legal duty or proof hangs on the answer; a lead that may apply is shown, not asked.
        if any(levels[k] != 'lead' for k in settled):
            suggested = fact.get('suggested')
            out.append({'feature': name, 'question': FEATURES[name][0], 'why': fact['why'], 'value': score,
                        'quote': fact.get('quote'), 'suggested': suggested,
                        'if_yes_adds': [titles[k] for k in sorted(adds, key=lambda k: LEVEL_ORDER[levels[k]])]})
    return sorted(out, key=lambda q: -q['value'])


# ---------------------------------------------------------------- helpers for the app

def all_sections(fields, text):
    """The cited sections: the brief's reading, else every citation anywhere in the document (a fatal-accident FIR
    listed its sections only in a closing index, so v4 had none)."""
    found = fields.get('sections') or []
    if found and not all(s.get('from_filename') for s in found):
        return found, 'form'
    anywhere = _sections(ascii_digits(text or ''), original=text)
    if anywhere:
        return anywhere, 'document'
    return found, 'filename' if found else 'none'


def flat(result, limit=None):
    """The checklist as plain lines (for older views and exports)."""
    lines = [i['title'] for i in result['items'] if i['status'] in ('open', 'possible')]
    return lines[:limit] if limit else lines
