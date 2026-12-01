"""Case brief: the facts printed on a Gujarat police form, read by rules in well under a second.

A Gujarat FIR opens with a fixed header (crime number and sections, complainant, accused, time and place of the
offence, time of report, registering and investigating officer, brief facts). v1 sent every header line through the
same translate-and-check loop as the narrative, which took most of the model time and still left the officer
without the basic facts for many minutes. v2 reads the header with rules, quotes the exact source for every field,
looks up the cited sections in the KB, and builds the investigation checklist before any model runs.

Nothing here decides anything. Every field carries the source quote it came from, so the officer can check it
against the original, and the narrative still goes through the full translation and claim checks.
"""

import hashlib
import re
from collections import Counter
from datetime import date

import regex

from .rules import WORDS

BRIEF_VERSION = 'brief-v5.0'
INTAKE_STATUSES = ('complaint', 'draft_fir', 'registered_fir', 'uncertain')
GU_DIGITS = str.maketrans('૦૧૨૩૪૫૬૭૮૯०१२३४५६७८९', '01234567890123456789')


def ascii_digits(text):
    return text.translate(GU_DIGITS)


# ---------------------------------------------------------------- transliteration (approximate, for reading only)

_VOWELS = {'અ': 'a', 'આ': 'aa', 'ઇ': 'i', 'ઈ': 'ee', 'ઉ': 'u', 'ઊ': 'oo', 'ઋ': 'ru', 'એ': 'e', 'ઐ': 'ai',
           'ઓ': 'o', 'ઔ': 'au', 'ઍ': 'e', 'ઑ': 'o'}
_SIGNS = {'ા': 'a', 'િ': 'i', 'ી': 'i', 'ુ': 'u', 'ૂ': 'u', 'ૃ': 'ru', 'ે': 'e', 'ૈ': 'ai', 'ો': 'o', 'ૌ': 'au',
          'ૅ': 'e', 'ૉ': 'o'}
_CONSONANTS = {'ક': 'k', 'ખ': 'kh', 'ગ': 'g', 'ઘ': 'gh', 'ઙ': 'n', 'ચ': 'ch', 'છ': 'chh', 'જ': 'j', 'ઝ': 'jh',
               'ઞ': 'n', 'ટ': 't', 'ઠ': 'th', 'ડ': 'd', 'ઢ': 'dh', 'ણ': 'n', 'ત': 't', 'થ': 'th', 'દ': 'd',
               'ધ': 'dh', 'ન': 'n', 'પ': 'p', 'ફ': 'f', 'બ': 'b', 'ભ': 'bh', 'મ': 'm', 'ય': 'y', 'ર': 'r',
               'લ': 'l', 'ળ': 'l', 'વ': 'v', 'શ': 'sh', 'ષ': 'sh', 'સ': 's', 'હ': 'h'}


# A place or address is shown in Gujarati, plus this reading. Unknown words stay in Gujarati.
# Romanization is not a translation and is not used here.
_PLACE_GLOSS = (
    ('ગેટની બહાર', 'outside the gate'), ('એપાર્ટમેન્ટ', 'Apartment'), ('કેનાલ', 'Canal'), ('રોડ', 'Road'),
    ('પર્લ', 'Pearl'), ('શીલજ', 'Shilaj'), ('ઘાટલોડીયા', 'Ghatlodiya'), ('અમદાવાદ', 'Ahmedabad'),
    ('થલતેજ', 'Thaltej'), ('ગોવર્ધન', 'Govardhan'), ('પાર્ટી', 'Party'), ('પ્લોટ', 'Plot'),
    ('પાસે', 'near'), ('શહેર', 'city'), ('વેપાર', 'trade'), ('બીટ', 'beat'),
    ('સાઇટ', 'site'), ('લેબર', 'labour'), ('મજુરી', 'labour'), ('મજૂરી', 'labour'),
    ('કોલોની', 'colony'), ('શેલા', 'Shela'),
    ('સાણંદ', 'Sanand'), ('પલાસીયો', 'Palasio'),
    ('સ્કાય સીટી', 'Sky City'), ('સ્કાય', 'Sky'), ('સીટી', 'City'),
    ('મુળ રહે', 'originally residing'), ('રહે', 'residing'),
    ('ગામ', 'village'), ('ફળીયુ', 'faliyu'), ('દાહોદ', 'Dahod'), ('ગરબાડા', 'Garbada'),
)
_PLACE_ABBREV = {'તા': 'taluka', 'જી': 'district'}
_PLACE_PARTICLE = {'ના', 'ની', 'નો', 'નુ', 'નું', 'ને', 'માં', 'થી'}
_GU_NUMBERS = {word: value for word, value in WORDS.items() if regex.search(r'\p{Gujarati}', word)}
_GU_NUMBERS.update({'સડસઠ': 67, 'અડસઠ': 68, 'એકસઠ': 61, 'બાસઠ': 62, 'ત્રેસઠ': 63, 'ચોસઠ': 64,
                    'પાંસઠ': 65, 'છાસઠ': 66, 'ઓગણસિત્તેર': 69, 'અગ્યાર': 11})
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def _number_word(token):
    return _GU_NUMBERS.get(token.strip('.,;:'))


def _compose_numbers(values):
    """એક સો સડસઠ -> 167. A hundred or thousand multiplies what came before it."""
    total = acc = 0
    for value in values:
        if value in (100, 1000, 100000):
            acc = (acc or 1) * value
        elif acc >= 100:
            acc += value
        else:
            total += acc
            acc = value
    return total + acc


def gloss_place(text):
    """Rule English for a Gujarati place or address. Words with no gloss stay in Gujarati."""
    if not text:
        return None
    text = regex.sub(r'તા\.', ' તા ', text)
    text = regex.sub(r'જી\.', ' જી ', text)
    text = regex.sub(r'પી\.?\s*એસ\.?\s*પી\.?', ' PSP ', text)
    text = regex.sub(r'[.\-–:]+', ' ', text)
    tokens = _clean(text).split()
    phrases = sorted(_PLACE_GLOSS, key=lambda item: -len(item[0].split()))
    out = []
    index = 0
    while index < len(tokens):
        matched = False
        for phrase, english in phrases:
            parts = phrase.split()
            if tokens[index:index + len(parts)] == parts:
                out.append(english)
                index += len(parts)
                matched = True
                break
        if matched:
            continue
        token = tokens[index].strip('.,;:')
        if token in _PLACE_ABBREV:
            out.append(_PLACE_ABBREV[token])
        elif token in _PLACE_PARTICLE:
            pass
        elif '/' in token and all(_number_word(part) is not None for part in token.split('/')):
            out.append('/'.join(str(_number_word(part)) for part in token.split('/')))
        else:
            values, cursor = [], index
            while cursor < len(tokens) and (value := _number_word(tokens[cursor].strip('.,;:'))) is not None:
                values.append(value)
                cursor += 1
            if values:
                out.append(str(_compose_numbers(values)))
                index = cursor
                continue
            out.append(token)
        index += 1
    english = regex.sub(r'\s+', ' ', ' '.join(out)).strip()
    return english or None


def english_when(dates, times):
    """14 Jan 2025, 5:00 pm to 15 Jan 2025, 10:00 am. Empty when the form gives no date."""
    def point(iso, clock):
        year, month, day = (int(part) for part in iso.split('-'))
        label = f'{day} {_MONTHS[month - 1]} {year}'
        if not clock:
            return label
        hour, minute = (int(part) for part in clock.split(':'))
        suffix = 'am' if hour < 12 else 'pm'
        return f'{label}, {hour % 12 or 12}:{minute:02d} {suffix}'

    if not dates:
        return None
    start = point(dates[0], times[0] if times else None)
    if len(dates) > 1:
        return start + ' to ' + point(dates[-1], times[-1] if len(times) > 1 else None)
    return start


def _registration(value):
    match = regex.fullmatch(r'([A-Z]{2})(\d{2})([A-Z]{1,3})(\d{3,4})', value or '')
    return f'{match[1]} {match[2]} {match[3]} {match[4]}' if match else value


def what_happened(text, fields):
    """One English sentence from the brief-facts words and the identifiers already read. Not a model translation."""
    if not text:
        return None
    if 'અપહરણ' in text:
        daughter = regex.search(r'(?:દિકરી|દીકરી)\s+(\S+)', text)
        age = regex.search(r'ઉ\.?\s*વ\.?\s*(\d{1,2})', ascii_digits(text))
        who = daughter[1] if daughter else 'the complainant’s daughter' if 'દિકરી' in text or 'દીકરી' in text else 'a person'
        years = f', aged {int(age[1])}' if age else ''
        taker = ' by an unknown person' if regex.search(r'અજાણ્ય', text) else ''
        return f'Kidnapping of {who}{years}{taker}.'
    if 'ચોરી' not in text:
        return None
    kind = []
    if 'ગ્રે' in text:
        kind.append('grey')
    if 'હોન્ડા' in text:
        kind.append('Honda')
    if 'એક્ટીવા' in text:
        kind.append('Activa')
    elif regex.search(r'ટુ\s*વ્હીલર', text):
        kind.append('two-wheeler')
    thing = ' '.join(kind) or 'property'
    plate = _registration((fields.get('vehicles') or [{}])[0].get('value')) if fields.get('vehicles') else None
    amount = next((item.get('rupees') for item in fields.get('amounts') or [] if isinstance(item, dict)), None)
    who = ' by an unknown thief' if regex.search(r'અજાણ્ય', text) else ''
    money = f', about ₹{amount:,}' if amount else ''
    number = f' ({plate})' if plate else ''
    return f'Theft of a {thing}{number}{money}{who}.'


def romanize(text):
    """Gujarati to Latin letters, with the final inherent vowel dropped (પ્રવિણસિંહ -> Pravinsinh). Approximate."""
    out = []
    chars = list(text)
    for i, ch in enumerate(chars):
        nxt = chars[i + 1] if i + 1 < len(chars) else ''
        if ch in _CONSONANTS:
            out.append(_CONSONANTS[ch])
            if nxt not in _SIGNS and nxt not in ('્', '઼'):
                end = not nxt or not ('઀' <= nxt <= '૿') or nxt in 'ંઃ'
                if not end:  # the inherent vowel is dropped at a word end
                    out.append('a')
        elif ch in _SIGNS:
            out.append(_SIGNS[ch])
        elif ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch == 'ં':
            out.append('n')
        elif ch in '઼્ઃ':
            continue
        else:
            out.append(ascii_digits(ch))
    words = ''.join(out).split()
    return ' '.join(w[:1].upper() + w[1:] for w in words)


# Gujarati letter names in vehicle numbers: જીજે ૦૧ એસ આર ૬૮૧૦ -> GJ 01 SR 6810
LETTER_NAMES = {'એ': 'A', 'બી': 'B', 'સી': 'C', 'ડી': 'D', 'ઇ': 'E', 'ઈ': 'E', 'એફ': 'F', 'જી': 'G', 'એચ': 'H',
                'આઇ': 'I', 'આઈ': 'I', 'જે': 'J', 'કે': 'K', 'એલ': 'L', 'એમ': 'M', 'એન': 'N', 'ઓ': 'O', 'પી': 'P',
                'ક્યુ': 'Q', 'આર': 'R', 'એસ': 'S', 'ટી': 'T', 'યુ': 'U', 'વી': 'V', 'ડબલ્યુ': 'W', 'એક્સ': 'X',
                'વાય': 'Y', 'ઝેડ': 'Z'}
_LETTER_ALT = '|'.join(sorted(map(re.escape, LETTER_NAMES), key=len, reverse=True))

# ---------------------------------------------------------------- patterns (on text with ASCII digits)

GU = r'\p{Gujarati}'
SEP = r'[\s.:\-–—]*'
P = {
    'crime_number': regex.compile(r'ગુ\.?\s*ર\.?\s*નં?\.?' + SEP + r'(\d{5,}\s*/\s*\d{4})'),
    'station': regex.compile(r'([' + GU + r']{2,}?)\s*(?:પોલીસ\.?\s*સ્ટેશન|પો\.?\s*સ્ટે\.?)'),
    'complainant': regex.compile(r'ફર[ીિ]યાદી\s*[:\-–]+\s*(.+?)(?=\n\s*\n|આરોપી|ગુ\.?\s*બ\.?|$)', regex.S),
    'accused': regex.compile(r'આરોપી(?:ઓ)?\s*[:\-–]+\s*(.+?)(?=ગુ\.?\s*બ\.?\s*તા|દા\.?\s*ક|ત\.?\s*ક\.?\s*અ|$)', regex.S),
    'occurred': regex.compile(r'ગુ\.?\s*બ\.?\s*તા\.?\s*ટા\.?\s*(?:જ(?:ગ્યા)?\.?)?' + SEP + r'(.+?)(?=ગુ\.?\s*જા\.?|\n\s*\n\s*\n|$)', regex.S),
    'reported': regex.compile(r'ગુ\.?\s*જા\.?\s*તા\.?\s*ટા\.?' + SEP + r'(.+?)(?=\n\s*\n|દા\.?\s*ક|$)', regex.S),
    'registered_by': regex.compile(r'દા\.?\s*ક(?:રનાર|\.)?\s*(?:અ(?:ધિ)?\.?)?\s*[:\-–]+\s*(.+?)(?=\n\s*\n|ત\.?\s*ક|$)', regex.S),
    # v3: also the spelled-out label "તપાસ કરનાર" (investigating), which some stations use instead of ત.ક.અ.
    'investigated_by': regex.compile(r'(?:ત\.?\s*ક(?:રનાર|\.)?\s*(?:અ(?:ધિ)?\.?)?|તપાસ\s*કરનાર(?:\s*અધિકારી)?)'
                                     r'\s*[:\-–]+\s*(.+?)(?=\n\s*\n|ટુ|$)', regex.S),
    'brief_facts': regex.compile(r'ટુ[ંક]*[ીિ]?\s*વિગત\s*[:\-–]*\s*(.+?(?:બાબત|વિગેરે)\.?)', regex.S),
    # v4: a brief-facts line with no closing "બાબત"/"વિગેરે": its paragraph is read, and the brief says it is unterminated.
    'brief_facts_open': regex.compile(r'ટુ[ંક]*[ીિ]?\s*વિગત\s*[:\-–]*\s*(.+?)(?=\n\s*\n|\Z)', regex.S),
}
DATE = regex.compile(r'(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})')
TIME = regex.compile(r'કલાક\.?\s*[\-:]?\s*(\d{1,2})\s*[/:.]\s*(\d{2})')
CLOCK = regex.compile(r'(?<!\d)(\d{1,2}):(\d{2})(?!\d)')
OCCURRENCE_LABEL = regex.compile(
    r'^(?:બનાવનો સમય|date and time of occurrence|occurrence (?:window|time))' + SEP + r'([^\n]+)', regex.M | regex.I)
RECEIPT_LABEL = regex.compile(
    r'^(?:પોલીસ સ્ટેશનમાં માહિતી મળ્યાનો સમય|information received at (?:the )?police station|police receipt time)'
    + SEP + r'([^\n]+)', regex.M | regex.I)
LOCATION_LABEL = regex.compile(
    r'^(?:બનાવનું સ્થળ|place of occurrence)' + SEP + r'([^\n]+)', regex.M | regex.I)
AGE = regex.compile(r'ઉ\.?\s*વ\.?\s*[\-.:]*\s*(\d{1,3})')
MOBILE = regex.compile(r'(?<!\d)([6-9]\d{9})(?!\d)')
BADGE = regex.compile(r'બ\.?\s*નં\.?\s*[\-:]?\s*(\d{2,5})')
AMOUNT = regex.compile(r'રૂ\.?\s*(?:પિયા)?\s*([\d,]{2,})\s*/?')
PLACE = regex.compile(r'મોજે\s*(.+?)(?=(?:પ|પુ|ઉ|દ|પૂ)\.?\s*ક[િી]\.?\s*મ[ીિ]|[\s,]\S+\s*બીટ|\n|$)')
DISTANCE = regex.compile(r'(?:પ|પુ|ઉ|દ|પૂ)\.?\s*ક[િી]\.?\s*મ[ીિ]\.?\s*[\-–]*\s*(\d+)')
VEHICLE_LATIN = regex.compile(r'\b(GJ)[\s.\-]*(\d{1,2})[\s.\-]*([A-Z]{1,3})[\s.\-]*(\d{3,4})\b', regex.I)
VEHICLE_GU = regex.compile(r'જી[\s.\-]*જે[\s.\-]*(\d{1,2})[\s.\-]*((?:(?:' + _LETTER_ALT +
                           r')[\s.\-]*){1,3})(\d{3,4})(?!\d)')
CHASSIS = regex.compile(r'ચેસ[ીિ]સ\s*(?:નંબર|નં)\.?\s*(?:જોતા)?\s*[:\-]?\s*([A-Z0-9]{8,20})')
ENGINE = regex.compile(r'એન્જ[ીિ]ન\s*(?:નંબર|નં)\.?\s*(?:જોતા)?\s*[:\-]?\s*([A-Z0-9]{6,20})')
UNKNOWN_ACCUSED = regex.compile(r'અજાણ્ય[ોાી]')
ENUMERATOR = regex.compile(r'\(\s*(\d{1,2})\s*\)')
NAME_STOP = regex.compile(r'(?:ઉ\.?\s*વ|બ\.?\s*નં|રહે|ધંધો|નોકરી|મો\.?\s*નં|જાતે|સ/ઓ|ઉર્ફે)')
WANTED = regex.compile(r'વોન્ટેડ|નાસી|નાશી')

# Acts as written in Gujarati police forms, and how the KB names them.
ACTS = [
    ('BNS', 'Bharatiya Nyaya Sanhita, 2023', regex.compile(r'બી\.?\s*એન\.?\s*એસ\.?|ભારતીય\s*ન્યાય\s*સંહિતા|\bB\.?\s*N\.?\s*S\.?\b', regex.I)),
    ('IPC', 'Indian Penal Code, 1860', regex.compile(r'ઇ\.?\s*પી\.?\s*કો\.?|\bI\.?\s*P\.?\s*C\.?\b', regex.I)),
    ('MVA', 'Motor Vehicles Act, 1988', regex.compile(r'એમ\.?\s*વી\.?\s*એ[ક્]*ટ|મોટર\s*વ્હીકલ|\bM\.?\s*V\.?\s*Act', regex.I)),
    ('GPA', 'Gujarat Prohibition Act, 1949', regex.compile(r'પ્રોહ[ીિ](?:બ[ીિ]શન)?')),
    ('GAMBLING', 'Gujarat Prevention of Gambling Act, 1887', regex.compile(r'જુગાર\s*[ધઘ]ારા')),
    ('ARMS', 'Arms Act, 1959', regex.compile(r'આર્મ્સ\s*એ[ક્]*ટ|હથિયાર\s*ધારા|\barms?\s*act', regex.I)),
    ('COPYRIGHT', 'Copyright Act, 1957', regex.compile(r'કોપી\s*રાઈટ|કોપીરાઇટ|copy\s*right', regex.I)),
    ('MONEYLENDERS', 'Gujarat Money-Lenders Act, 2011', regex.compile(r'મની\s*લેન્ડર્સ')),
    ('GP', 'Gujarat Police Act, 1951', regex.compile(r'જી\.?\s*પી\.?\s*એ[ક્]*ટ|ગુજરાત\s*પોલીસ\s*અધિનિયમ')),
]

# Practical checklists for special laws that the KB cites but has no element table for. Draft, pending legal review.
SPECIAL_CHECKLISTS = {
    'MVA:185': ['Breath analyser or blood test result, with time of test', 'Medical examination certificate',
                'Seizure panchnama of the vehicle', 'Driving licence and registration certificate (RC) checked',
                'Statement of the officer who stopped the vehicle'],
    'MVA:184': ['Spot panchnama and sketch of the road', 'Seizure of the vehicle', 'Eyewitness statements',
                'Driving licence and RC checked'],
    'MVA:177': ['Record of the traffic rule broken', 'Driving licence and RC checked'],
    'GPA:66': ['Medical examination for alcohol (blood or breath test)', 'Whether the person holds a liquor permit',
               'Panch witnesses to the condition of the person'],
    'GPA:65': ['Quantity and type of liquor seized, in the panchnama', 'Samples sealed and sent to FSL',
               'Vehicle or premises used, and its owner'],
    'GAMBLING:12': ['Raid panchnama with panch witnesses', 'Cash and playing cards seized, counted in the panchnama',
                    'Names of those caught and of those who ran away', 'Arrest memos for those caught'],
    'GAMBLING:4': ['Proof the place was a common gaming house', 'Cash and instruments seized'],
    'ARMS:25': ['Seizure panchnama of the weapon', 'Whether a licence exists for the weapon',
                'Weapon sent to FSL', 'Sanction for prosecution where required'],
    'COPYRIGHT:63': ['Seizure of the infringing copies', 'Authorisation or complaint of the rights holder',
                     'Expert opinion that the copies are infringing'],
}
GENERIC_STEPS = {
    'statement': 'Record the statements of the complainant and witnesses (BNSS 180)',
    'spot': 'Visit the scene and prepare a spot panchnama',
    'seizure': 'Seize the property or vehicle named and prepare a seizure list (BNSS 105: record it by audio-video means)',
    'arrest': 'Arrest procedure for named accused: grounds of arrest, arrest memo, information to a relative (BNSS 47, 48)',
    'trace': 'Trace the unknown accused: CCTV near the scene, informers, records of similar offences',
    'vehicle': 'Check the vehicle number in VAHAN / e-Challan and circulate it to nearby stations as stolen',
    'medical': 'Arrange medical examination of the injured person (BNSS 51, 184)',
    'magistrate': 'Send the FIR copy to the Magistrate (BNSS 193 report follows investigation)',
}


def _vehicles(norm, text):
    """Vehicle numbers, normalised, each with its first quote and offset in the source text (v3: for View original)."""
    found = {}
    for m in VEHICLE_LATIN.finditer(norm):
        found.setdefault(f'{m[1].upper()}{int(m[2]):02}{m[3].upper()}{m[4]}', (m[0], m.start(), m.end()))
    for m in VEHICLE_GU.finditer(norm):
        letters = ''.join(LETTER_NAMES[x] for x in regex.findall(_LETTER_ALT, m[2]))
        found.setdefault(f'GJ{int(m[1]):02}{letters}{m[3]}', (text[m.start():m.end()], m.start(), m.end()))
    return [{'value': k, 'quote': q, 'start': a, 'end': b} for k, (q, a, b) in found.items()]


def registration_numbers(text):
    return {entry['value'] for entry in _vehicles(ascii_digits(text), text)}


def _field(value, match, group, text, **extra):
    start, end = match.span(group)
    return {'value': value, 'quote': text[start:end].strip(), 'start': start, 'end': end, **extra}


def _clean(text):
    return regex.sub(r'\s+', ' ', text).strip(' ,.-–:')


def _dates(text):
    found = []
    for m in DATE.finditer(text):
        day, month, year = int(m[1]), int(m[2]), int(m[3])
        if 1990 <= year <= 2100:
            try:
                found.append(date(year, month, day).isoformat())
            except ValueError:
                continue
    return found


def _times(text):
    found = [*TIME.finditer(text)]
    found.extend(match for match in CLOCK.finditer(text)
                 if not any(match.start() < prior.end() and prior.start() < match.end() for prior in found))
    # Forms write 11/00વાગ્યે with no space and no "કલાક".
    found.extend(match for match in regex.finditer(r'(?<!\d)(\d{1,2})\s*[/:.]\s*(\d{2})(?=\s*વાગ)', text)
                 if not any(match.start() < prior.end() and prior.start() < match.end() for prior in found))
    return [f'{int(match[1]):02}:{match[2]}' for match in sorted(found, key=lambda item: item.start())
            if int(match[1]) < 24 and int(match[2]) < 60]


# Police ranks as abbreviated on Gujarat forms, longest first.
RANKS = [(regex.compile(p), rank) for p, rank in [
    (r'પો\.?\s*સબ\.?\s*[ઇઈ][ન્]*સ[પે]*[ક્ટ]*[રટ]?\.?', 'PSI'), (r'પો\.?\s*સ\.?\s*ઇ\.?', 'PSI'), (r'પી\.?\s*એસ\.?\s*આઇ\.?', 'PSI'),
    (r'પો\.?\s*ઇ[ન્]*સ[પે]*[ક્ટ]*[રટ]?\.?', 'PI'), (r'પી\.?\s*આઇ\.?', 'PI'),
    (r'પો\.?\s*સ્ટે\.?\s*ઓફી\.?', 'PSO'), (r'એ\.?\s*એસ\.?\s*આઇ\.?', 'ASI'),
    (r'અ\.?\s*હે\.?\s*કો(?:ન્સ)?\.?', 'Armed Head Constable'),
    (r'આ\.?\s*પો\.?\s*કો(?:ન્સ)?\.?', 'Unarmed Police Constable'), (r'અ\.?\s*પો\.?\s*કો(?:ન્સ)?\.?', 'Armed Police Constable'),
    (r'હે\.?\s*કો(?:ન્સ)?\.?', 'Head Constable'), (r'પો\.?\s*કો(?:ન્સ)?\.?', 'Police Constable'),
    (r'વુ\.?\s*હે\.?\s*કો\.?', 'Woman Head Constable'), (r'પી\.?\s*એસ\.?\s*ઓ\.?', 'PSO'),
    (r'લો\.?\s*ર\.?', 'Lok Rakshak'), (r'જી\.?\s*આર\.?\s*ડી\.?', 'GRD')]]
HONORIFIC = regex.compile(r'^(?:(?:શ્રી|શ્રીમતી|શ્રીસ\.?\s*ત\.?|સ\.?\s*ત\.?|સરકાર\s*તરફે)\s*[\-:.]?\s*)+')


def _person(chunk):
    """Name, age, mobile, rank and the rest (address) of one person line."""
    text = _clean(chunk)
    text = HONORIFIC.sub('', text)
    ranks = []
    while True:  # 'પી.એસ.ઓ. એ.એસ.આઇ. કાંતીભાઇ': several rank words may lead the name
        text = HONORIFIC.sub('', text).lstrip(' .,:-')
        hit = next(((p, r) for p, r in RANKS if (m := p.match(text))), None)
        if not hit:
            break
        ranks.append(hit[1])
        text = hit[0].sub('', text, count=1)
    # A rank can follow the name ('બી.પી.પટેલ પો.સબ.ઈન્સ'), and the station is often glued on with no space.
    for _ in range(4):
        hit = next(((p, r, m) for p, r in RANKS if (m := p.search(text))), None)
        if not hit:
            break
        pattern, rank, match = hit
        ranks.append(rank)
        text = text[:match.start()] + ' ' + text[match.end():]
    text = regex.sub(r'(?:(?!\d)\p{Gujarati}){2,15}પોલીસ\s*\.?\s*સ્ટેશન\s*$', ' ', text)
    text = regex.sub(r'પોલીસ\s*\.?\s*સ્ટેશન\s*$', ' ', _clean(text))
    stop = NAME_STOP.search(text)
    relation_match = regex.search(r'(સ\s*/\s*ઓ|પુત્રી|પુત્ર|દીકરી|પત્ની)', text)
    cuts = [item for item in (stop.start() if stop else None, relation_match.start() if relation_match else None) if item is not None]
    name = _clean(text[:min(cuts)] if cuts else text[:60])
    name = regex.sub(r'^(?:શ્રી|શ્રીમતી|શ્રીસ\.?\s*ત|શ્રી\s*સ\.?\s*ત\.?)\s*', '', name)
    relation = relation_of = None
    if relation_match:
        kind = regex.sub(r'\s+', '', relation_match[1])
        relation = {'સ/ઓ': 'son of', 'પુત્ર': 'son of', 'પુત્રી': 'daughter of', 'દીકરી': 'daughter of',
                    'પત્ની': 'wife of'}.get(kind)
        rest = text[relation_match.end():]
        end = regex.search(r'જાતે|ઉ\.?\s*વ|ધંધો|રહે|મો\.?\s*નં', rest)
        relation_of = _clean(rest[:end.start()] if end else rest[:40]) or None
    age = AGE.search(text)
    mobile = MOBILE.search(text)
    resident = regex.search(r'રહે\.?\s*[:\-]*\s*(.+?)(?=મો\.?\s*નં|$)', text)
    occupation = regex.search(r'ધંધો\.?\s*[:\-]*\s*([' + GU + r']+)\s*(?=હાલ\s+રહે|રહે\b|મો\.|$)', text)
    caste = regex.search(r'જાતે\s*([' + GU + r']+)', text)
    address = _clean(resident[1]) if resident else None
    job = occupation[1] if occupation else None
    person = {'name': name, 'name_latin': romanize(name) if name else None, 'rank': ' / '.join(ranks) or None,
              'age': int(age[1]) if age else None, 'mobile': mobile[1] if mobile else None,
              'address': address, 'address_english': gloss_place(address),
              'occupation': job, 'occupation_english': gloss_place(job) if job and gloss_place(job) != job else None,
              'relation': relation, 'relation_of': relation_of, 'caste': caste[1] if caste else None}
    badge = BADGE.search(text)
    if badge:
        person['badge'] = badge[1]
    return person


SUB = r'\(\s*[\dA-Za-z' + GU + r'\-]{1,6}\s*\)'
NUM = r'(?<!\d)\d{1,3}(?!\d)(?:\s*' + SUB + r')*(?:[A-Za-z](?![A-Za-z])|(?:' + _LETTER_ALT + r')(?![' + GU + r']))?'
CITATION = regex.compile(r'(?:[\s\-]*એ[ક્]*ટ)?(?:[\s\-,.]*(?:18|19|20)\d{2})?\s*(?:ની|ના)?[\s.:\-–]*(?:કલમ|ક\.|ધારા|સેક્શન|sec(?:tion)?\.?)?'
                         r'[\s.:\-–]*(' + NUM + r'(?:\s*(?:,|તથા|અને|/|&)\s*' + NUM + r')*)', regex.I)


def _letter(part):
    part = part.strip()
    if part in LETTER_NAMES:
        return LETTER_NAMES[part].lower()
    return ''.join(LETTER_NAMES.get(x, x) for x in regex.split(r'(?<=\d)-|-(?=\d)', part)).lower()         if part.isascii() else '-'.join(LETTER_NAMES.get(x, x).lower() for x in part.split('-'))


def _sections(text, start=0, original=None):
    """Acts and section numbers from a citation such as 'એમ.વી એક્ટ. ૧૮૫ તથા પ્રોહી કલમ-૬૬(૧)બી મુજબ'.

    The numbers must follow the act name directly (optionally 'Act', a year and 'કલમ'), so a crime number or a date
    is never read as a section."""
    found = []
    for code, _, pattern in ACTS:
        for mark in pattern.finditer(text):
            m = CITATION.match(text, mark.end())
            if not m:
                continue
            for n in regex.finditer(NUM, m[1]):
                number = regex.match(r'\d+', n[0])[0]
                rest = n[0][len(number):]
                subs = [_letter(x) for x in regex.findall(r'\(([^)]+)\)', rest)]
                tail = regex.sub(SUB, '', rest).strip()
                if tail:
                    subs.append(_letter(tail))
                label = number + ''.join(f'({x})' for x in subs if x)
                offset = start + m.start(1) + n.start()
                quote = n[0] if original is None else original[offset:offset + len(n[0])]
                found.append({'act': code, 'section': str(int(number)), 'label': f'{code} {label}', 'quote': quote,
                              'start': offset})
    found.sort(key=lambda item: item['start'])
    seen, unique = set(), []
    for item in found:
        if item['label'] not in seen:
            seen.add(item['label'])
            unique.append(item)
    return unique


def doc_kind(text, filename=''):
    name = filename.lower()
    if regex.search(r'ચાર્જ\s*શ[ીિ]ટ|આરોપનામ|તહોમતનામ|charge\s*-?\s*sh', text[:3000], regex.I) or 'charg' in name:
        return 'chargesheet'
    if P['crime_number'].search(text[:6000]) and regex.search(r'ફર[ીિ]યાદ', text):
        return 'fir'
    if regex.search(r'ફર[ીિ]યાદ|complaint|शिकायत', text[:2000], regex.I):
        return 'complaint'
    return 'statement'


def header_end(text):
    """Where the officer-filled header stops and the complainant's own statement begins."""
    facts = P['brief_facts'].search(text) or P['brief_facts_open'].search(text)
    after = facts.end() if facts else 0
    if not facts:
        return 0
    start = regex.compile(r'(?:મારુ|મારૂ|મારું)\s*નામ|હું\s|હુ\s|હુંઆ|રૂબરૂમાં?\s*(?:આવી|મારી)').search(text, after)
    return start.start() if start else after


def extract_fields(text, filename=''):
    """All header fields, each with the exact source quote. `text` is the document's extracted source text."""
    norm = ascii_digits(text)  # same length as text, so offsets stay valid
    head = norm[:max(header_end(norm), 2500)]
    fields = {'kind': doc_kind(norm, filename)}
    if m := P['crime_number'].search(head):
        fields['crime_number'] = _field(regex.sub(r'\s+', '', m[1]), m, 1, text)
    if m := P['station'].search(head):
        fields['police_station'] = _field(m[1], m, 1, text, latin=romanize(m[1]))
    first = head[:(m.start() if (m := P['complainant'].search(head)) else 700)]
    fields['sections'] = _sections(first, original=text) or _sections(head, original=text)
    if not fields['sections'] and filename:
        fields['sections'] = [{**s, 'quote': filename, 'from_filename': True, 'start': None}
                              for s in _sections(regex.sub(r'[\[\]]', lambda c: '(' if c[0] == '[' else ')', filename))]
    if m := P['complainant'].search(head):
        fields['complainant'] = _field(_person(m[1]), m, 1, text)
    if m := P['accused'].search(head):
        block = m[1]
        unknown = bool(UNKNOWN_ACCUSED.search(block))
        parts = [p for p in ENUMERATOR.split(block)]
        people = []
        if len(parts) > 2:
            wanted_from = None
            for i in range(1, len(parts) - 1, 2):
                before = parts[i - 1]
                if WANTED.search(before[-30:]):
                    wanted_from = int(parts[i])
                person = _person(parts[i + 1])
                person['number'] = int(parts[i])
                person['wanted'] = bool(wanted_from and person['number'] >= wanted_from)
                if person['name']:
                    people.append(person)
        elif not unknown:
            people = [_person(block)]
        unknown_label = regex.fullmatch(r'\s*અજાણ્ય[ોાી]\s+(?:ચોર\s+)?ઇસમ\s*', block) if unknown else None
        fields['accused'] = _field({'unknown': unknown, 'people': people,
                                    'unknown_label': unknown_label[0].strip() if unknown_label else None}, m, 1, text)
    if m := P['occurred'].search(head) or OCCURRENCE_LABEL.search(head):
        chunk = m[1]
        place = PLACE.search(chunk)
        distance = DISTANCE.search(chunk)
        beat = regex.search(r'([' + GU + r']+)\s*બીટ', chunk)
        place = _clean(place[1]) if place else None
        fields['occurred'] = _field({'dates': _dates(chunk), 'times': _times(chunk),
                                     'place': place, 'place_english': gloss_place(place),
                                     'distance_km': int(distance[1]) if distance else None,
                                     'beat': beat[1] if beat else None,
                                     'beat_english': (gloss_place(beat[1]) + ' beat') if beat else None}, m, 1, text)
        value = fields['occurred']['value']
        value['when_english'] = english_when(value['dates'], value['times'])
    if m := P['reported'].search(head) or RECEIPT_LABEL.search(head):
        fields['reported'] = _field({'dates': _dates(m[1]), 'times': _times(m[1])}, m, 1, text)
    if m := LOCATION_LABEL.search(head):
        fields['occurrence_location'] = _field(_clean(m[1]), m, 1, text)
    for key in ('registered_by', 'investigated_by'):
        if m := P[key].search(head):
            fields[key] = _field(_person(m[1]), m, 1, text)
    if m := P['brief_facts'].search(norm):
        fields['brief_facts'] = _field(_clean(text[m.start(1):m.end(1)]), m, 1, text)
    elif m := P['brief_facts_open'].search(norm):
        fields['brief_facts'] = _field(_clean(text[m.start(1):m.end(1)]), m, 1, text, unterminated=True)
    # Identifiers anywhere in the document: the things an investigator searches and links.
    fields['vehicles'] = _vehicles(norm, text)
    fields['chassis'] = sorted({m[1] for m in CHASSIS.finditer(norm)})
    fields['engine'] = sorted({m[1] for m in ENGINE.finditer(norm)})
    fields['mobiles'] = sorted(set(MOBILE.findall(norm)))
    amounts = Counter()
    for m in AMOUNT.finditer(norm):
        value = m[1].replace(',', '')
        if value.isdigit() and int(value) > 0:
            amounts[int(value)] += 1
    fields['amounts'] = [{'rupees': value, 'mentions': n} for value, n in sorted(amounts.items(), reverse=True)]
    fields['dates'] = sorted(set(_dates(norm)))
    fields['header_end'] = header_end(norm)
    return fields


# ---------------------------------------------------------------- chargesheets (police report under BNSS 193)

CS_HEADINGS = {
    'accused': r'આરોપી(?:ઓ)?\s*[:\-–]+',
    'complainant': r'ફર[ીિ]યાદી\s*[:\-–]+',
    'witnesses': r'સાક્ષી(?:ઓ)?\s*[:\-–]+',
    'panch': r'પંચ(?:નુ|નું|ના|ો)?\s*(?:નામ)?\s*[:\-–]+',
    'investigated_by': r'તપાસ\s*કરનાર\s*અધિકારી\s*[:\-–]*',
}
CS_ITEM = regex.compile(r'(?:^|\n)\s*(\d{1,2})\s*\)\s*(.+?)(?=\n\s*\d{1,2}\s*\)|\n\s*\n|$)', regex.S)


def chargesheet_fields(text):
    norm = ascii_digits(text)
    fields = {'kind': 'chargesheet'}
    if m := regex.search(r'(\d{8,}/CH/\d+)', norm):
        fields['chargesheet_number'] = _field(m[1], m, 1, text)
    if m := regex.search(r'(?:First Information Report|પ્રથમ\s*બાતમી\s*નંબર)[^\d]{0,80}?(\d{8,})', norm, regex.S):
        fields['crime_number'] = _field(m[1], m, 1, text)
    if m := regex.search(r'પોલીસ\s*થાણું\s*[:\-]*\s*\n+\s*([' + GU + r' ]+)', norm):
        fields['police_station'] = _field(m[1].strip(), m, 1, text, latin=romanize(m[1].strip()))
    marks = sorted((m.start(), m.end(), key) for key, pattern in CS_HEADINGS.items()
                   for m in regex.finditer(pattern, norm))
    for index, (start, end, key) in enumerate(marks):
        stop = marks[index + 1][0] if index + 1 < len(marks) else min(len(norm), end + 2500)
        block = norm[end:stop]
        items = [_person(m[2]) for m in CS_ITEM.finditer(block)] or ([_person(block)] if block.strip() else [])
        items = [i for i in items if i['name']]
        if items and key not in fields:
            fields[key] = {'value': items if key != 'investigated_by' else items[0], 'quote': text[end:stop].strip()[:300],
                           'start': end, 'end': stop}
    fields['property'] = sorted(set(regex.findall(r'(\d{8,}/MP/\d+)', norm)))
    fields['sections'] = _sections(norm, original=text)
    fields['vehicles'] = _vehicles(norm, text)
    fields['chassis'], fields['engine'] = [], []
    fields['mobiles'] = sorted(set(MOBILE.findall(norm)))
    fields['dates'] = sorted(set(_dates(norm)))
    fields['amounts'] = []
    arrested = regex.search(r'અટક\s*કરી|ધરપકડ|arrest', norm, regex.I)
    fields['accused_arrested'] = bool(arrested)
    fields['header_end'] = 0
    return fields


def chargesheet_gaps(fields):
    """What a police report under BNSS 193(3) should state, checked against what this document shows."""
    wants = {'crime_number': 'FIR number the report is for', 'police_station': 'Police station',
             'complainant': 'Complainant or informant', 'accused': 'Accused persons and whether arrested',
             'witnesses': 'Persons acquainted with the circumstances (witnesses)', 'panch': 'Panch witnesses',
             'investigated_by': 'Investigating officer'}
    gaps = [label for key, label in wants.items() if not fields.get(key)]
    if not fields.get('sections'):
        gaps.append('Sections of law charged')
    if not fields.get('property'):
        gaps.append('Seized property (muddamal) and whether sent to the Magistrate, or a statement that none was seized')
    return gaps


# ---------------------------------------------------------------- triage: which passages need the models

CLOSING = regex.compile(r'(?:[\s.…_\-]+|\s*રૂબરૂ\s*|\s*સહી\s*કરેલ[.\s]*|'
                        r'\s*એટલી મારી ફરીયાદ હકીકત મારા લખાવ્યા મુજબની બરાબર(?: અને ખરી)? છે[.\s]*)')


# v3: header words that are labels or form vocabulary, not facts. What is left of a header line after removing
# these and every value the brief extracted is "residual" text that no field accounts for.
FORM_WORDS = regex.compile(r'(?<![' + GU + r'])(?:'
    r'ગુ\.?\s*ર\.?\s*નં?\.?|ગુ\.?\s*બ\.?\s*તા\.?\s*ટા\.?(?:\s*જ(?:ગ્યા)?\.?)?|ગુ\.?\s*જા\.?\s*તા\.?\s*ટા\.?|'
    r'દા\.?\s*ક(?:રનાર|\.)?\s*(?:અ(?:ધિ)?\.?)?|ત\.?\s*ક(?:રનાર|\.)?\s*(?:અ(?:ધિ)?\.?)?|ટુ[ંક]*[ીિ]?\s*વિગત|'
    r'ફર[ીિ]યાદી|આરોપી(?:ઓ)?|સુચીપત્ર|પોલીસ\s*સ્ટેશન|પો\.?\s*સ્ટે\.?|ઉ\.?\s*વ\.?|બ\.?\s*નં\.?|મો\.?\s*નં\.?|રહે\.?|'
    r'ધંધો|નોકરી|જાતે|સ/ઓ|ઉર્ફે|તા\.|જી\.|કલમ|ક\.|મુજબ|તથા|વિગેરે|એક્ટ|એક્ટ\.?|કલાક|વાગે|વાગ્યે|વાગ્યાના|ના|ની|નો|'
    r'મોજે|(?:પુ|પૂ|પ|ઉ|દ)\.?\s*ક[ીિ]\.?\s*મી\.?\s*[\-–]*\s*\d+|કિ\.?\s*મી\.?|કી\.?\s*મી\.?|બીટ|દિશાએ|પ\.|પુ\.|ઉ\.|દ\.|પૂ\.|અ\.?\s*હે\.?\s*કો\.?|પો\.?\s*કો\.?|હે\.?\s*કો\.?|એ\.?\s*એસ\.?\s*આઇ\.?|'
    r'પી\.?\s*એસ\.?\s*આઇ\.?|પો\.?\s*સ\.?\s*ઇ\.?|પી\.?\s*આઇ\.?|પી\.?\s*એસ\.?\s*ઓ\.?|લો\.?\s*ર\.?|આ\.?\s*પો\.?\s*કો\.?|શ્રી|અજાણ્ય[ોાી]|ઇસમ|ચોર|'
    r'સાંજના|સવારના|દરમ્યાન|વાગ્યા|થી|નામઠામ|ખબર|નથી|કોઈ|કોઇ|'
    r'વોન્ટેડ|નાસી\s*ગયેલ|નાશી\s*ગયેલ|પકડાયેલ|બી\.?\s*એન\.?\s*એસ\.?|ઇ\.?\s*પી\.?\s*કો\.?|એમ\.?\s*વી\.?|પ્રોહ[ીિ]\S*|'
    r'જુગાર\s*[ધઘ]ારા|ગુજરાત|મોબાઇલ|મોબાઈલ|નંબર|નં\.?|રજી\.?|ગામ|તાલુકો|જિલ્લો|જીલ્લો)(?![' + GU + r'])')


def _value_strings(value):
    """Every string inside an extracted field value: names, addresses, places, numbers."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _value_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _value_strings(v)]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [str(value)]
    return []


def residual(body, fields, start=None, end=None):
    """The letters of a header passage that no extracted field, label or form word accounts for."""
    text = ascii_digits(body)
    known = set()

    def local(field):
        offset = field.get('start')
        return start is None or offset is not None and start < field.get('end', offset + 1) and offset < end

    station = (fields.get('police_station') or {}).get('value')
    if isinstance(station, str):
        known.add(station)  # the station is named again after officers' ranks ("નોકરી રામપુર પોલીસ સ્ટેશન")
    for key, field in fields.items():
        if isinstance(field, dict) and 'value' in field and local(field):
            known.update(_value_strings(field['value']))
            if key in ('crime_number', 'police_station'):
                known.add(field['quote'])
            if key in ('occurred', 'reported'):
                for date_value in field['value']['dates']:
                    year, month, day = date_value.split('-')
                    for separator in ('/', '-', '.'):
                        for d in {day, str(int(day))}:
                            for m in {month, str(int(month))}:
                                known.add(separator.join((d, m, year)))
                for clock in field['value']['times']:
                    known.add(clock.replace(':', '/'))
        elif key == 'sections':
            known.update(s.get('quote', '') for s in field if local(s))
        elif key == 'vehicles':
            known.update(v['quote'] for v in field if local(v))
    # v4: a "value" of many words is a field regex that swallowed narration (a place or address that ran on into the
    # complainant's story). It cannot account for those words, so they stay residual and the passage goes to the models.
    for s in sorted((k for k in known if k and len(k.strip()) >= 2 and len(k.split()) <= 20), key=len, reverse=True):
        text = text.replace(ascii_digits(s), ' ')
    text = FORM_WORDS.sub(' ', text)
    return regex.sub(r'\s+', ' ', regex.sub(r'[^\p{L}\p{M}\p{N}\s]', ' ', text)).strip()


FIELD_LABELS = {
    'crime_number': 'Crime number', 'chargesheet_number': 'Chargesheet number', 'police_station': 'Police station',
    'sections': 'Sections of law', 'complainant': 'Complainant', 'accused': 'Accused',
    'occurred': 'Offence date, time and place', 'occurrence_location': 'Place of occurrence', 'reported': 'Report date and time',
    'registered_by': 'Registering officer', 'investigated_by': 'Investigating officer', 'brief_facts': 'Brief facts',
    'vehicles': 'Vehicle number', 'witnesses': 'Witnesses', 'panch': 'Panch witnesses',
}


def _where(passages, offset):
    """The id of the passage that holds a character offset of the source text."""
    if offset is None:
        return None
    return next((p['id'] for p in passages if p['start'] <= offset < p['end']), None)


def destinations(fields, passages):
    """Exactly which brief fields each passage was read into: {passage id: [{field, label, quotes, start, end}]}.

    v4: the reader names these instead of a generic "in case brief" label, so an officer sees that line 3 became the
    crime number and sections, and can check each against the line."""
    spans = []
    for key, field in fields.items():
        if key not in FIELD_LABELS:
            continue
        items = field if isinstance(field, list) else [field]
        for item in items:
            if not isinstance(item, dict) or item.get('start') is None:
                continue
            quote = item.get('quote') or ''
            spans.append((key, item['start'], item.get('end', item['start'] + max(len(quote), 1)), quote))
    out = {}
    for p in passages:
        merged = {}
        for key, start, end, quote in sorted(spans, key=lambda s: s[1]):
            if start < p['end'] and end > p['start']:
                lo, hi = max(start, p['start']), min(end, p['end'])
                hit = merged.setdefault(key, {'field': key, 'label': FIELD_LABELS[key], 'quotes': [], 'start': lo, 'end': hi})
                hit['start'], hit['end'] = min(hit['start'], lo), max(hit['end'], hi)
                text = _clean(quote)[:120]
                if text and text not in hit['quotes'] and len(hit['quotes']) < 4:
                    hit['quotes'].append(text)
        if merged:
            out[p['id']] = list(merged.values())
    return out


def triage(passages, fields, dest=None):
    """Passages inside the officer-filled header (except the brief facts) and the closing formula are captured by the
    brief and need no model, but only when the brief accounts for their words. v3: a header line that still holds
    narration or a run of words no field explains goes to the models. v4: the reason names the exact fields.
    Returns {passage id: reason}."""
    end = fields.get('header_end') or 0
    facts = fields.get('brief_facts')
    dest = destinations(fields, passages) if dest is None else dest
    skip = {}
    for p in passages:
        body = p['source'] if 'source' in p else p['effective_source']
        overlaps_facts = facts and p['start'] < facts['end'] and p['end'] > facts['start']
        if end and p['end'] <= end and not overlaps_facts and fields.get('kind') == 'fir':
            if residual(body, fields, p['start'], p['end']):
                continue  # meaningful text the brief does not hold: translate and check it like the narrative
            names = [d['label'] for d in dest.get(p['id'], [])]
            skip[p['id']] = ('Form header: read into ' + ', '.join(names)) if names else \
                'Form heading or label: it holds no values to read'
        elif CLOSING.fullmatch(body):
            skip[p['id']] = 'Closing formula or signature block'
    return skip


def mixed_passages(passages, fields, dest, skip):
    """Passages that gave the brief a form field but are not skipped: a header line that also carries narration, or a
    passage that runs from the header into the story. Their fields are read, and the passage is still checked."""
    out = {}
    for p in passages:
        form = [d['label'] for d in dest.get(p['id'], []) if d['field'] != 'brief_facts']
        if not form or p['id'] in skip:
            continue
        body = p['source'] if 'source' in p else p['effective_source']
        left = residual(body, fields, p['start'], p['end'])
        out[p['id']] = {'fields': form, 'residual': left[:200],
                        'reason': 'Fields were read from this passage and the rest of it is still translated and checked.'}
    return out


# ---------------------------------------------------------------- placeholders, coverage and conflicts (v4)

PLACEHOLDER_ONLY = regex.compile(r'[\s_.\-–—*#?×xX…/\\]*|0+(?:\s*/\s*0*)?|N\s*/?\s*A|NIL|TBD|નથી|ખાલી', regex.I)
PLACEHOLDER_IN = regex.compile(r'[xX×]{3,}|_{3,}|\.{4,}|…{2,}|\?{2,}|\*{3,}')
LABEL_PATTERNS = {
    'complainant': r'ફર[ીિ]યાદી', 'accused': r'આરોપી(?:ઓ)?',
    'occurred': r'ગુ\.?\s*બ\.?\s*તા\.?\s*ટા\.?(?:\s*જ(?:ગ્યા)?\.?)?', 'reported': r'ગુ\.?\s*જા\.?\s*તા\.?\s*ટા\.?',
    'registered_by': r'દા\.?\s*ક(?:રનાર|\.)?\s*(?:અ(?:ધિ)?\.?)?', 'investigated_by': r'ત\.?\s*ક(?:રનાર|\.)?\s*(?:અ(?:ધિ)?\.?)?',
    'brief_facts': r'ટુ[ંક]*[ીિ]?\s*વિગત',
}
LABEL_SCAN = {key: regex.compile(r'(?<![' + GU + r'])' + pattern + r'\s*[:\-–]+\s*([^\n]*)') for key, pattern in LABEL_PATTERNS.items()}
CRIME_LABEL = regex.compile(r'(?<![' + GU + r'])ગુ\.?\s*ર\.?\s*નં?\.?' + SEP + r'(\S*)')


def _numeric_placeholder(value):
    """A register number made of zeros: 00000000000000/2025, or a serial of eight zeros or more."""
    digits = ascii_digits(value).split('/')[0].strip()
    return bool(digits) and (not digits.strip('0') or '0' * 8 in digits)


def find_placeholders(norm, text, passages, fields):
    """Header values that are blanks, dashes, X-runs or zero numbers rather than facts. Offsets index the source text."""
    head = norm[:max(fields.get('header_end') or 0, 2500)]
    found, seen = [], set()

    def add(key, start, end, why):
        if (key, start) in seen:
            return
        seen.add((key, start))
        quote = text[start:end].strip()
        found.append({'field': key, 'label': FIELD_LABELS.get(key, key), 'quote': quote[:120], 'start': start, 'end': end,
                      'passage': _where(passages, start), 'why': why})

    for m in CRIME_LABEL.finditer(head):
        token = m[1]
        if not token or PLACEHOLDER_IN.search(token) or _numeric_placeholder(token) and regex.search(r'\d', token):
            add('crime_number', m.start(1), max(m.end(1), m.start(1) + 1), 'The crime register number is blank or made of filler characters.')
    for key, pattern in LABEL_SCAN.items():
        for m in pattern.finditer(head):
            value = m[1].strip()
            if PLACEHOLDER_ONLY.fullmatch(value) or (key != 'brief_facts' and PLACEHOLDER_IN.search(value)):
                add(key, m.start(1), max(m.end(1), m.start(1) + 1), f'{FIELD_LABELS[key]} holds filler characters, not a value.')
    for number in fields.get('mobiles', []):
        if regex.fullmatch(r'(\d)\1{9}', number):
            at = norm.find(number)
            add('mobiles', at, at + len(number), 'A mobile number made of one repeated digit.')
    for vehicle in fields.get('vehicles', []):
        if vehicle['value'].endswith('0000') or vehicle['value'][2:4] == '00':
            add('vehicles', vehicle['start'], vehicle['end'], 'A vehicle number with a zero district or serial.')
    return sorted(found, key=lambda item: item['start'])


def facts_coverage(fields, passages, text):
    """Which passages hold the brief facts, and whether they cover the facts completely and without a gap.

    The brief facts often run across several passages. Every passage that overlaps them must be sent for checking,
    and the English for the facts is shown as one text only when the covering passages are contiguous and cover the
    whole span."""
    facts = fields.get('brief_facts')
    if not facts:
        return None
    covering = sorted((p for p in passages if p['start'] < facts['end'] and p['end'] > facts['start']),
                      key=lambda p: p['start'])
    contiguous = all(not text[a['end']:b['start']].strip() for a, b in zip(covering, covering[1:]))
    gap_before = bool(covering) and covering[0]['start'] > facts['start'] and \
        bool(text[facts['start']:covering[0]['start']].strip())
    gap_after = bool(covering) and covering[-1]['end'] < facts['end'] and \
        bool(text[covering[-1]['end']:facts['end']].strip())
    complete = bool(covering) and not gap_before and not gap_after

    def exact(p):  # the passage holds nothing but brief facts, so its English can stand for them
        before = text[p['start']:facts['start']] if p['start'] < facts['start'] else ''
        after = text[facts['end']:p['end']] if p['end'] > facts['end'] else ''
        return not before.strip() and not after.strip()

    parts = [{'passage': p['id'], 'start': max(p['start'], facts['start']), 'end': min(p['end'], facts['end']),
              'text': text[max(p['start'], facts['start']):min(p['end'], facts['end'])].strip(),
              'exact': exact(p)} for p in covering]
    return {'passages': [p['id'] for p in covering], 'parts': parts, 'contiguous': contiguous, 'complete': complete,
            'unterminated': bool(facts.get('unterminated')), 'start': facts['start'], 'end': facts['end']}


def _key(*parts):
    return 'r' + hashlib.sha1('|'.join(str(p) for p in parts).encode('utf-8')).hexdigest()[:14]


def document_conflicts(norm, text, passages):
    """Different crime numbers printed in one document: header against narrative, or two forms joined together."""
    found = {}
    for m in P['crime_number'].finditer(norm):
        value = regex.sub(r'\s+', '', m[1])
        found.setdefault(value, []).append({'passage': _where(passages, m.start(1)), 'quote': text[m.start(1):m.end(1)].strip()})
    if len(found) < 2:
        return []
    return [{'field': 'crime_number', 'label': 'Crime number', 'values': [{'value': v, 'sources': s} for v, s in found.items()]}]


def intake_check(declared, kind, fields, placeholders):
    """The status the officer chose at intake against what the document reads as."""
    declared = declared if declared in INTAKE_STATUSES else None
    notes = []
    number = (fields.get('crime_number') or {}).get('value')
    blank_number = not number or any(item['field'] == 'crime_number' for item in placeholders)
    if declared == 'registered_fir' and (kind != 'fir' or blank_number):
        notes.append('Marked as a registered FIR, but the document does not show a real crime register number. '
                     'Check the file or change the intake status.')
    if declared == 'complaint' and kind == 'fir' and not blank_number:
        notes.append('Marked as a complaint, but the form carries a crime register number. If the FIR is registered, '
                     'change the intake status.')
    if declared == 'draft_fir' and kind == 'fir' and not blank_number:
        notes.append('Marked as a draft FIR, but the form carries a crime register number. Confirm whether it is registered.')
    return {'declared': declared, 'detected': kind, 'notes': notes}


def intake_reasons(intake):
    """Review items for an intake status that disagrees with the document (recomputed whenever the status changes)."""
    return [{'key': _key('intake', intake['declared'], intake['detected'], index), 'code': 'intake_status',
             'scope': 'intake', 'field': 'document_status', 'label': 'Intake status does not match the document',
             'detail': note} for index, note in enumerate(intake['notes'])]


def source_brief(fields, passages, text, sections, coverage, norm):
    """The brief an officer reads first: the allegation, the window in which it occurred, where, and the sections cited.

    Each part keeps its own source passages and quotes. A part says only that rules READ it (or that it is missing,
    incomplete or needs review); nothing here claims a check."""
    facts = fields.get('brief_facts')
    allegation = {'status': 'missing', 'text': None, 'quote': None, 'passages': [], 'contiguous': True, 'complete': False}
    if facts:
        ok = coverage and coverage['contiguous'] and coverage['complete'] and not coverage['unterminated']
        allegation = {'status': 'read' if ok else 'incomplete', 'text': facts['value'], 'quote': facts['quote'],
                      'passages': coverage['passages'], 'parts': coverage['parts'], 'contiguous': coverage['contiguous'],
                      'complete': coverage['complete'], 'unterminated': coverage['unterminated'],
                      'start': facts['start'], 'end': facts['end']}
    occurred_field = fields.get('occurred') or {}
    occurred = occurred_field.get('value') or {}
    dates, times, origin = list(occurred.get('dates') or []), list(occurred.get('times') or []), 'occurred'
    if not dates and facts:
        dates, times, origin = _dates(ascii_digits(facts['value'])), _times(ascii_digits(facts['value'])), 'brief_facts'
    issues = []
    if len(dates) > 2:
        issues.append('More than two dates are written; confirm which bound the window.')
    if len(dates) >= 2 and dates[-1] < dates[0]:
        issues.append('The window ends before it starts. Check the dates.')
    reported = ((fields.get('reported') or {}).get('value') or {})
    if dates and reported.get('dates') and min(reported['dates']) < dates[0]:
        issues.append('The report date is before the start of the window.')
    source = occurred_field if origin == 'occurred' else facts or {}
    window = {'status': 'missing' if not dates and not times else 'needs_review' if origin != 'occurred' or issues else 'read',
              'start_date': dates[0] if dates else None, 'end_date': dates[-1] if len(dates) > 1 else None,
              'start_time': times[0] if times else None, 'end_time': times[-1] if len(times) > 1 else None,
              'source': origin if dates or times else None, 'quote': source.get('quote') if dates or times else None,
              'passage': _where(passages, source.get('start')) if dates or times else None,
              'start': source.get('start'), 'end': source.get('end'), 'issues': issues,
              'reported': {'dates': reported.get('dates') or [], 'times': reported.get('times') or [],
                           'quote': (fields.get('reported') or {}).get('quote'),
                           'passage': _where(passages, (fields.get('reported') or {}).get('start'))}}
    station = fields.get('police_station')
    labelled_location = fields.get('occurrence_location') or {}
    place = occurred.get('place') or labelled_location.get('value')
    location_source = occurred_field if occurred.get('place') else labelled_location
    location = {'status': 'read' if place or station else 'missing', 'place': place,
                'place_english': occurred.get('place_english'), 'distance_km': occurred.get('distance_km'),
                'beat': occurred.get('beat'), 'beat_english': occurred.get('beat_english'),
                'police_station': station['value'] if station else None,
                'police_station_latin': station.get('latin') if station else None,
                'quote': location_source.get('quote'), 'passage': _where(passages, location_source.get('start')),
                'station_passage': _where(passages, station.get('start')) if station else None}
    window['when_english'] = occurred.get('when_english') or english_when(dates, times)
    location['place_english'] = location.get('place_english') or gloss_place(place)
    by_label = {s['label']: s for s in sections}
    citations = [{'label': s['label'], 'act': s['act'], 'section': s['section'], 'quote': s['quote'],
                  'passage': _where(passages, s.get('start')), 'from_filename': bool(s.get('from_filename')),
                  'offence': (by_label.get(s['label']) or {}).get('offence'),
                  'warning': (by_label.get(s['label']) or {}).get('warning')} for s in fields.get('sections', [])]
    return {'allegation': allegation, 'occurrence_window': window, 'location': location, 'citations': citations}


# ---------------------------------------------------------------- KB lookups and the checklist

def _kb_index(tables):
    schedule = {row['provision']: row for row in tables.get('law/schedule.jsonl', [])}
    provisions = {row['id']: row for row in tables.get('law/provisions.jsonl', [])}
    elements = {}
    for row in tables.get('law/elements.jsonl', []):
        elements.setdefault(row['provision'], []).append(row)
    return schedule, provisions, elements


# Common IPC sections and their BNS counterparts (the government's correspondence table). Draft, pending legal review.
IPC_TO_BNS = {'34': '3(5)', '120B': '61(2)', '143': '189(2)', '147': '191(2)', '148': '191(3)', '149': '190',
              '188': '223', '201': '238', '279': '281', '294': '296', '302': '103(1)', '304A': '106(1)', '307': '109',
              '323': '115(2)', '324': '118(1)', '325': '117(2)', '337': '125(a)', '338': '125(b)', '341': '126(2)',
              '342': '127(2)', '354': '74', '363': '137(2)', '379': '303(2)', '380': '305', '384': '308(2)',
              '392': '309(4)', '406': '316(2)', '420': '318(4)', '427': '324(4)', '452': '333', '457': '331(4)',
              '465': '336(2)', '467': '338', '468': '336(3)', '471': '340(2)', '498A': '85', '504': '352', '506': '351(2)'}


def resolve_sections(sections, tables, offence_date=None):
    schedule, provisions, elements = _kb_index(tables)
    resolved = []
    for item in sections:
        key = f'{item["act"]}:{item["section"]}'
        row = {**item, 'key': key, 'act_name': next(name for code, name, _ in ACTS if code == item['act'])}
        if item['act'] == 'IPC' and offence_date and offence_date >= '2024-07-01':
            match = IPC_TO_BNS.get(item['label'].split()[-1].split('(')[0].upper())
            row['warning'] = 'IPC cited for an offence on or after 1 July 2024; BNS applies' + (
                f' (IPC {item["section"]} corresponds to BNS {match}).' if match else '.')
        if item['act'] == 'BNS' and offence_date and offence_date < '2024-07-01':
            row['warning'] = 'BNS cited for an offence before 1 July 2024; IPC applies.'
        if sched := schedule.get(key):
            row.update(offence=sched['offence'], punishment=sched['punishment'], cognizable=sched['cognizable'],
                       bailable=sched['bailable'], triable_by=sched['triable_by'], kb_id=sched['id'])
        elif prov := provisions.get(key):
            first = regex.sub(r'\d*\[|\]', '', prov['text'].split('\n')[0])  # drop amendment footnote brackets
            first = _clean(regex.sub(r'^\s*\d+[A-Z]?\.\s*', '', first))
            # The section's heading names the offence; the first line of the text is only a fallback.
            title = _clean(prov.get('title') or '')
            row.update(offence=title or f'Section {item["section"]}: ' + first[:140] + ('…' if len(first) > 140 else ''),
                       kb_id=prov['id'])
        row['elements'] = [{'element': e['element'], 'evidence': e.get('evidence_hint'),
                            'ask': e.get('question_if_missing')}
                           for e in sorted(elements.get(key, []), key=lambda e: e['order'])]
        row['checklist'] = SPECIAL_CHECKLISTS.get(key, [])
        resolved.append(row)
    return resolved


def checklist(fields, sections):
    steps = [GENERIC_STEPS['statement']]
    accused = (fields.get('accused') or {}).get('value') or {}
    if accused.get('unknown'):
        steps.append(GENERIC_STEPS['trace'])
    if accused.get('people'):
        steps.append(GENERIC_STEPS['arrest'])
        wanted = [p['name_latin'] or p['name'] for p in accused['people'] if p.get('wanted')]
        if wanted:
            steps.append('Trace the accused who ran away: ' + ', '.join(wanted))
    if fields.get('vehicles') or fields.get('amounts'):
        steps.append(GENERIC_STEPS['seizure'])
    if any(s['act'] == 'BNS' and s['section'] in ('303', '304', '305', '309', '317') for s in sections) \
            and fields.get('vehicles'):
        steps.append(GENERIC_STEPS['vehicle'])
    if any(s['act'] == 'BNS' and s['section'] in ('115', '117', '118', '109', '281', '125') for s in sections):
        steps.append(GENERIC_STEPS['medical'])
    if any(s['act'] == 'BNS' for s in sections) and not accused.get('people'):
        steps.append(GENERIC_STEPS['spot'])
    for section in sections:
        for item in section['checklist']:
            steps.append(f'{section["label"]}: {item}')
        for element in section['elements']:
            if element['evidence']:
                steps.append(f'{section["label"]}: evidence that "{element["element"]}" — {element["evidence"]}')
    steps.append(GENERIC_STEPS['magistrate'])
    return list(dict.fromkeys(steps))


def checklist_lines(investigation):
    """The v5 checklist as plain lines: open steps first, then steps that may apply."""
    return [i['title'] for i in investigation['items'] if i['status'] in ('open', 'possible')]


def missing(fields):
    """Header facts the form should have but this document does not show."""
    wants = {'crime_number': 'Crime register number (ગુ.ર.નં.)', 'complainant': 'Complainant details',
             'occurred': 'Date, time and place of the offence', 'reported': 'Date and time of report',
             'investigated_by': 'Investigating officer', 'brief_facts': 'Brief facts (ટુંકી વિગત)'}
    gaps = [label for key, label in wants.items() if not fields.get(key)]
    if not fields.get('sections'):
        gaps.append('Sections of law')
    occurred = (fields.get('occurred') or {}).get('value') or {}
    if fields.get('occurred') and not occurred.get('dates'):
        gaps.append('A date for the offence')
    complainant = (fields.get('complainant') or {}).get('value') or {}
    if fields.get('complainant') and not complainant.get('mobile') and not complainant.get('badge'):
        gaps.append("Complainant's mobile number")
    return gaps


def consistency(fields, text=''):
    """Facts on the form that contradict each other: worth a question before the FIR is relied on."""
    notes = []
    occurred = ((fields.get('occurred') or {}).get('value') or {}).get('dates') or []
    reported = ((fields.get('reported') or {}).get('value') or {}).get('dates') or []
    number = (fields.get('crime_number') or {}).get('value') or ''
    if occurred and reported and min(reported) < min(occurred):
        notes.append(f'The report date ({min(reported)}) is before the offence date ({min(occurred)}). Check the year.')
    if number and '/' in number and reported and number.split('/')[-1] != min(reported)[:4] \
            and not (occurred and number.split('/')[-1] == min(occurred)[:4]):
        notes.append(f'The crime number year ({number.split("/")[-1]}) differs from the report year ({min(reported)[:4]}).')
    if occurred and max(occurred) > fields.get('today', '9999'):
        notes.append('An offence date is in the future.')
    offence_years = {int(item[:4]) for item in occurred}
    # A birth date (2008 beside an offence in 2025) is not a mistyped offence year. A year one or two
    # away (2024 on a 2025 form) is.
    other_years = sorted({f'{year:04d}' for match in DATE.finditer(ascii_digits(text or ''))
                          if 1990 <= (year := int(match[3])) <= 2100 and year not in offence_years
                          and any(abs(year - offence) <= 2 for offence in offence_years)})
    if offence_years and other_years:
        notes.append('A date in the document uses ' + ', '.join(other_years) +
                     ', which is not the offence year (' + ', '.join(f'{year:04d}' for year in sorted(offence_years)) + ').')
    return notes


SCALAR_IDENTIFIERS = (('crime_number', 'Crime number'), ('chargesheet_number', 'Chargesheet number'),
                      ('police_station', 'Police station'))
SET_IDENTIFIERS = (('vehicles', 'Vehicle number'), ('chassis', 'Chassis number'), ('engine', 'Engine number'),
                   ('mobiles', 'Mobile number'))


def _identifier_entries(brief, kind):
    """{value: {value, quote, passage}} for one identifier kind of a stored brief (older briefs carry fewer sources)."""
    fields = brief.get('fields') or {}
    found = brief.get('identifier_sources') or {}
    if kind in dict(SCALAR_IDENTIFIERS):
        field = fields.get(kind)
        if not field or field.get('value') in (None, ''):
            return {}
        value = field['value']
        return {value: {'value': value, 'quote': field.get('quote'), 'passage': (brief.get('passages') or {}).get(kind)}}
    out = {}
    for item in fields.get(kind) or []:
        if isinstance(item, dict):
            out[item['value']] = {'value': item['value'], 'quote': item.get('quote'), 'passage': item.get('passage')}
        else:
            source = found.get(f'{kind}:{item}') or {}
            out[item] = {'value': item, 'quote': source.get('quote') or item, 'passage': source.get('passage')}
    return out


def compare_briefs(previous, current):
    """What changed between two readings of the same case: every identifier that differs, and the ones that conflict.

    A conflict is an identifier the earlier reading held that the new reading replaces or no longer finds. Both sides
    keep their source passage and quote, so the officer can open each line and decide which one the document supports."""
    changes, conflicts = [], []
    for kind, label in SCALAR_IDENTIFIERS + SET_IDENTIFIERS:
        before, after = _identifier_entries(previous, kind), _identifier_entries(current, kind)
        gone, new = [before[v] for v in before if v not in after], [after[v] for v in after if v not in before]
        if not gone and not new:
            continue
        changes.append({'field': kind, 'label': label, 'before': [e['value'] for e in before.values()],
                        'after': [e['value'] for e in after.values()]})
        if gone:
            conflicts.append({
                'key': _key('history', kind, *sorted(e['value'] for e in gone), '>', *sorted(e['value'] for e in new)),
                'code': 'historical_conflict', 'scope': 'history', 'field': kind, 'label': label,
                'change': 'changed' if new else 'dropped',
                'before': [{**e, 'brief_id': previous.get('id')} for e in gone], 'after': new,
                'detail': f'{label} read earlier is ' + ('replaced by a different value.' if new else 'no longer found.')})
    return {'changes': changes, 'conflicts': conflicts}


def apply_history(brief, previous):
    """Record a new reading's differences from the one it replaces, and carry forward earlier conflicts that still hold."""
    if not previous:
        return
    diff = compare_briefs(previous, brief)
    reasons = brief['review']['reasons']
    have = {r['key'] for r in reasons}
    for conflict in diff['conflicts']:
        reasons.append(conflict)
        have.add(conflict['key'])
    for old in (previous.get('review') or {}).get('reasons', []):
        if old.get('scope') != 'history' or old['key'] in have:
            continue
        values = set(_identifier_entries(brief, old['field']))
        after = {e['value'] for e in old.get('after') or []}
        # Still unresolved while the replacement value stands (or, for a dropped identifier, while it stays absent).
        if (after and after <= values) or (not after and not {e['value'] for e in old['before']} & values):
            reasons.append(old)
            have.add(old['key'])
    brief['review']['required'] = bool(reasons)
    brief['changes'] = diff['changes']


def _locate_identifiers(norm, text, passages, fields):
    """Source passage and quote for identifiers that are kept as bare strings (chassis, engine, mobile numbers)."""
    found = {}
    for kind in ('chassis', 'engine', 'mobiles'):
        for value in fields.get(kind) or []:
            at = norm.find(value)
            if at >= 0:
                found[f'{kind}:{value}'] = {'passage': _where(passages, at), 'quote': text[at:at + len(value)],
                                            'start': at}
    return found


def build_brief(text, filename, passages, tables, declared_status=None):
    norm = ascii_digits(text)
    kind = doc_kind(norm, filename)
    fields = chargesheet_fields(text) if kind == 'chargesheet' else extract_fields(text, filename)
    occurred = (fields.get('occurred') or {}).get('value') or {}
    offence_date = (occurred.get('dates') or [None])[0]
    sections = resolve_sections(fields.get('sections', []), tables or {}, offence_date)
    checks = consistency(fields, text) + [f'{s["label"]}: {s["warning"]}' for s in sections if s.get('warning')]
    located = {}
    for key, value in fields.items():
        if isinstance(value, dict) and value.get('start') is not None:
            located[key] = next((p['id'] for p in passages if p['start'] <= value['start'] < p['end']), None)
    for vehicle in fields.get('vehicles', []):  # v3: every identifier can open its exact passage
        vehicle['passage'] = next((p['id'] for p in passages if p['start'] <= vehicle['start'] < p['end']), None)
    dest = destinations(fields, passages)
    skip = triage(passages, fields, dest)
    coverage = facts_coverage(fields, passages, text)
    placeholders = find_placeholders(norm, text, passages, fields) if kind != 'chargesheet' else []
    intake = intake_check(declared_status, kind, fields, placeholders)
    reasons = []
    for item in placeholders:
        reasons.append({'key': _key('placeholder', item['field'], item['start']), 'code': 'placeholder', 'scope': 'document',
                        'field': item['field'], 'label': item['label'] + ' is a placeholder', 'detail': item['why'],
                        'quote': item['quote'], 'passage': item['passage']})
    if coverage and not (coverage['contiguous'] and coverage['complete'] and not coverage['unterminated']):
        why = 'The brief facts have no closing words, so only their first paragraph was read.' if coverage['unterminated'] \
            else 'The passages do not cover the brief facts without a gap.'
        reasons.append({'key': _key('coverage', coverage['start']), 'code': 'facts_coverage', 'scope': 'document',
                        'field': 'brief_facts', 'label': 'Brief facts may be incomplete', 'detail': why,
                        'passage': coverage['passages'][0] if coverage['passages'] else None})
    for conflict in document_conflicts(norm, text, passages) if kind == 'fir' else []:
        reasons.append({'key': _key('document', conflict['field'], *(v['value'] for v in conflict['values'])),
                        'code': 'document_conflict', 'scope': 'document', 'field': conflict['field'], 'label': conflict['label'] +
                        ' differs inside this document', 'detail': 'The document prints more than one ' + conflict['label'].lower() + '.',
                        'values': conflict['values'], 'passage': conflict['values'][0]['sources'][0]['passage']})
    reasons += intake_reasons(intake)
    investigation = None
    if kind != 'chargesheet':
        # v5: the situation-aware checklist (spandan/checklist.py). The brief stores the offence profile, read once
        # with the KB; the case view recomputes the checklist from every document of the case.
        from .checklist import all_sections, evaluate as evaluate_checklist, offence_profile
        cited, cited_from = all_sections(fields, text)
        profile = {**offence_profile(cited, tables or {}), 'sections_from': cited_from}
        investigation = evaluate_checklist([{'id': 'complaint', 'name': filename, 'kind': 'complaint', 'text': text}],
                                           fields, cited, profile=profile)
    return {
        'version': BRIEF_VERSION, 'kind': fields['kind'], 'fields': fields, 'sections': sections,
        'checklist': checklist_lines(investigation) if investigation else [],
        'checklist_v4': checklist(fields, sections) if kind != 'chargesheet' else [],
        'offence_profile': investigation['offence'] if investigation else None,
        'investigation': investigation,
        'missing': chargesheet_gaps(fields) if kind == 'chargesheet' else missing(fields) if kind == 'fir' else [],
        'passages': located,
        'skip': skip, 'consistency': checks,
        # v4
        'destinations': dest, 'mixed': mixed_passages(passages, fields, dest, skip), 'facts_coverage': coverage,
        'source_brief': source_brief(fields, passages, text, sections, coverage, norm), 'placeholders': placeholders,
        'reading': {'what': what_happened((fields.get('brief_facts') or {}).get('value'), fields),
                    'when': occurred.get('when_english'), 'where': occurred.get('place_english')},
        'identifier_sources': _locate_identifiers(norm, text, passages, fields), 'intake': intake,
        'review': {'required': bool(reasons), 'reasons': reasons},
    }


def _placeholder_identifier(kind, value):
    if kind == 'mobile':
        return bool(regex.fullmatch(r'(\d)\1{9}', value))
    if kind == 'vehicle':
        return value.endswith('0000') or value[2:4] == '00'
    return False


def link_keys(brief):
    """Identifiers that link cases: vehicles, chassis and engine numbers, mobiles, and people's names.

    v4: a placeholder identifier (a mobile of one repeated digit, a vehicle with a zero district) never links cases."""
    fields = brief['fields']
    keys = [('vehicle', v['value']) for v in fields.get('vehicles', []) if not _placeholder_identifier('vehicle', v['value'])]
    keys += [('chassis', v) for v in fields.get('chassis', [])] + [('engine', v) for v in fields.get('engine', [])]
    # An officer's own number (complainant in a police-raid FIR, registering or investigating officer) repeats across
    # every case they file; it is not an investigative link.
    officers = set()
    for key in ('complainant', 'registered_by', 'investigated_by', 'panch', 'witnesses'):
        values = (fields.get(key) or {}).get('value')
        for person in (values if isinstance(values, list) else [values] if values else []):
            if person.get('mobile') and (person.get('rank') or person.get('badge') or key != 'complainant'):
                officers.add(person['mobile'])
    keys += [('mobile', v) for v in fields.get('mobiles', []) if v not in officers and not _placeholder_identifier('mobile', v)]
    people = []
    if c := fields.get('complainant'):
        for person in (c['value'] if isinstance(c['value'], list) else [c['value']]):
            people.append(('complainant', person))
    accused = (fields.get('accused') or {}).get('value') or {}
    for p in (accused if isinstance(accused, list) else accused.get('people', [])):
        people.append(('accused', p))
    for role, person in people:
        name = regex.sub(r'\s+', ' ', person.get('name') or '').strip()
        if len(name) >= 6:
            keys.append((role + '_name', regex.sub(r'\s', '', name)))
    return list(dict.fromkeys(keys))
