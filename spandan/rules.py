import collections
import hashlib
import json
import re
import unicodedata

import regex

from . import languages as _languages

RULES_VERSION = 'typed-anchors-v4.1'  # v8.5 romanised read in script; v8.1 roles; v8.2 names/objects; v7.9 packs
TOKEN = re.compile(r'⟦(?:ID|EMAIL|PHONE|VEHICLE|ACCOUNT|DOB|TERM)\d+⟧')
GLOSSARY = {'चोरी': 'theft', 'धमकी': 'threat', 'पंचनामा': 'panchnama',
            'ચોરી': 'theft', 'ધમકી': 'threat', 'પંચનામું': 'panchnama'}
IDENTIFIERS = {
    'EMAIL': r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b',
    'VEHICLE': r'\b[A-Za-z]{2}\s*\d{2}\s*[A-Za-z]{1,3}\s*\d{4}\b',
    'DOB': r'(?:\b(?:date of birth|DOB)\b|जन्म\s*तिथि|જન્મ\s*તારીખ)\s*[:\-]?\s*\d{1,4}[/.-]\d{1,2}[/.-]\d{2,4}',
    'ACCOUNT': r'(?:\b(?:account|acct)(?:\s*(?:number|no\.?))?|खाता(?:\s*नंबर)?|ખાતા(?:\s*નંબર)?)\s*[:#-]?\s*(?P<value>\d(?:[ -]?\d){5,19})(?![ -]?\d)',
    'ID': r'(?<!\d)\d(?:[ -]?\d){11}(?![ -]?\d)',
    'PHONE': r'(?<![\d+])(?:\+91[ -]?)?\d(?:[ -]?\d){9}(?![ -]?\d)',
}
MARKERS = {
    # 'no' before '.', ':', '#', '-' or a digit is the abbreviation for number ("FIR No. 12"), not a negation.
    'polarity': ('नहीं|नही|मत|बिना|न', 'નથી|નહીં|નહી|નહિ|નહોતો|નહોતી|નહોતું|નહોતા|વગર|ન',
                 r"not|never|no(?!\s*[.:#-]|\s*\d)|without|cannot|can't|couldn't|didn't|don't|doesn't|wasn't|weren't|neither|nor|unable"),
    'approximation': ('लगभग|करीब|तकरीबन|आसपास', 'લગભગ|આશરે|આસપાસ', 'approximately|approximate|approx|nearly|about|around|roughly|or so'),
    'uncertainty': ('शायद|संभवतः|मुझे लगता है|मुझे शक है', 'કદાચ|સંભવતઃ|મને લાગે છે|મને શંકા છે', r"maybe|perhaps|possibly|might|may|I think|I suspect|I am unsure|I'm unsure|I am not sure"),
    'reported speech': ('बताया कि|कहा कि|बताया|कहा|सुना|अनुसार|मुताबिक',
                        'જણાવ્યું કે|કહ્યું કે|જણાવ્યું|કહ્યું|સાંભળ્યું|મુજબની|મુજબનું|મુજબના|મુજબ|પ્રમાણે',
                        'told|said|reported|according to|as per|heard'),
}
# Phase 2: a learned overlay (spandan/learned.json, written only by `python -m spandan.learning apply` for a proposal
# that passed the acceptance test) can add marker terms. The rules version then names the overlay.
from .learning import extend_markers as _extend_markers, overlay as _overlay  # noqa: E402

LEARNED = _overlay()
if LEARNED:
    MARKERS = _extend_markers(MARKERS, LEARNED['markers'])
    RULES_VERSION = f"{RULES_VERSION}+learned-{LEARNED['digest'][:12]}"
WORDS = {
    **dict(zip('शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस'.split(), range(21))),
    **dict(zip('શૂન્ય એક બે ત્રણ ચાર પાંચ છ સાત આઠ નવ દસ અગિયાર બાર તેર ચૌદ પંદર સોળ સત્તર અઢાર ઓગણીસ વીસ'.split(), range(21))),
    **dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split(), range(21))),
    **dict(zip('thirty forty fifty sixty seventy eighty ninety'.split(), range(30, 100, 10))),
    'पांच': 5, 'सौ': 100, 'સો': 100, 'hundred': 100, 'हजार': 1000, 'हज़ार': 1000, 'હજાર': 1000, 'thousand': 1000,
    'लाख': 100000, 'લાખ': 100000, 'lakh': 100000, 'करोड़': 10000000, 'કરોડ': 10000000, 'crore': 10000000,
    'तीस': 30, 'ચાળીશ': 40, 'ચાળીસ': 40, 'चालीस': 40, 'पचास': 50, 'પચાસ': 50,
    **dict(zip('ત્રીસ સાઠ સિત્તેર એંસી નેવું'.split(), (30, 60, 70, 80, 90))),
    **dict(zip('साठ सत्तर अस्सी नब्बे'.split(), (60, 70, 80, 90))),
    # Gujarati 'about N' forms (દસેક = about ten); the approximation itself is checked separately.
    **dict(zip('પાંચેક દસેક પંદરેક વીસેક પચીસેક ત્રીસેક ચાળીસેક પચાસેક સોએક'.split(), (5, 10, 15, 20, 25, 30, 40, 50, 100))),
}
MONTHS = dict(zip('january february march april may june july august september october november december'.split(), range(1, 13)))
MONTHS.update(zip('जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर'.split(), range(1, 13)))
MONTHS.update(zip('જાન્યુઆરી ફેબ્રુઆરી માર્ચ એપ્રિલ મે જૂન જુલાઈ ઑગસ્ટ સપ્ટેમ્બર ઑક્ટોબર નવેમ્બર ડિસેમ્બર'.split(), range(1, 13)))
MONTHS.update({'फरवरी': 2, 'सितम्बर': 9, 'अक्तूबर': 10, 'ઓગસ્ટ': 8, 'ઓક્ટોબર': 10, 'ડીસેમ્બર': 12})
MONTH_TOKEN = '|'.join(map(re.escape, MONTHS))
NUMBER_TOKEN = '|'.join(sorted(map(re.escape, WORDS), key=len, reverse=True))
CLOCK_SUFFIX = r'(?:a\.?m\.?|p\.?m\.?|o.clock|बजे|વાગ્યે|વાગ્યાના|વાગ્યાથી|વાગ્યાની|વાગ્યાનો|વાગ્યા|વાગે)'
# Police forms write clock times as 'ક. 18/30' or 'કલાક 18:30' (hours/minutes).
FORM_CLOCK = r'(?:ક\.|કલાક|कलाक|घंटे)\s*:?\s*([01]?\d|2[0-3])\s*[/:.]\s*([0-5]\d)(?!\d)'
# Line-leading list enumerators ('1)', '(2)', '3.', 'ક)') are layout, not facts.
# v7.9: a one- or two-letter enumerator in any Indic script (before v7.9 Gujarati and Devanagari only).
ENUMERATOR = regex.compile(r'(?m)^[ 	]*[(\[]?(?:\d{1,2}|[a-z]|' + _languages.INDIC_LETTER.pattern + '{1,2})[)\\].][ 	]+')
NUMBER = r'\d+(?:[,.]\d+)*(?:st|nd|rd|th)?'
BOUNDARY = r'[\p{L}\p{M}\p{N}]'
QUANTITY = regex.compile(fr'(?<!{BOUNDARY})(?:{NUMBER}|{NUMBER_TOKEN})(?!{BOUNDARY})(?!-wheeler)', regex.I)
CURRENCIES = r'₹|Rs\.?|INR|rupees?|रुपये|रुपए|रुपया|रु\.?|રૂપિયા|રૂપિયો'


class _Words:
    """Number words, month names and marker patterns for one language. LEGACY (Gujarati + Hindi + English, as
    before v7.9) is used for gu, hi, en, code-mixed text, unknown languages and registry-only languages."""

    def __init__(self, words, months, markers):
        self.words, self.months = words, months
        self.month_token = '|'.join(map(re.escape, months))
        number_token = '|'.join(sorted(map(re.escape, words), key=len, reverse=True))
        self.quantity = regex.compile(fr'(?<!{BOUNDARY})(?:{NUMBER}|{number_token})(?!{BOUNDARY})(?!-wheeler)', regex.I)
        self.markers = markers  # category -> compiled pattern


def _legacy_markers():
    return {category: regex.compile(fr'(?<!{BOUNDARY})(?:{"|".join(terms)})(?!{BOUNDARY})', regex.I)
            for category, terms in MARKERS.items()}


_ENGLISH_MONTHS = {m: v for m, v in MONTHS.items() if m.isascii()}
_PACKS = {}


def _words(language=None):
    lang = _languages.get(language) if language not in (None, *_languages.LEGACY) else None
    key = language if lang and lang.has_words else None
    cached = _PACKS.get(key)
    # Rebuilt when MARKERS or WORDS is replaced (a learned overlay, learn.markers_with, shadow mode).
    if cached is not None and cached.source[0] is MARKERS and cached.source[1] is WORDS:
        return cached
    if key is None:
        _PACKS[None] = _Words(WORDS, MONTHS, _legacy_markers())
    else:
        months = {**_ENGLISH_MONTHS, **{unicodedata.normalize('NFC', m): i + 1 for i, m in enumerate(lang.months)}}
        markers = {}
        for category, terms in MARKERS.items():
            english = terms[-1]  # the English alternation, so an English word in the source still counts
            own = _languages.marker_pattern(lang.markers.get(category, ()), BOUNDARY)
            markers[category] = regex.compile(
                (own + '|' if own else '') + fr'(?<!{BOUNDARY})(?:{english})(?!{BOUNDARY})', regex.I)
        english_words = {w: v for w, v in WORDS.items() if w.isascii()}
        _PACKS[key] = _Words({**english_words, **{unicodedata.normalize('NFC', w): v
                                                  for w, v in lang.numbers.items()}}, months, markers)
    _PACKS[key].source = (MARKERS, WORDS)
    return _PACKS[key]


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return hashlib.sha256(value).hexdigest()


class Masker:
    def __init__(self, sources):
        self.vault = {}
        self.values = {}
        self.counts = collections.Counter()
        self.glossary = {}
        for source in sources:
            self.mask(source)

    def _put(self, kind, value, render=None):
        key = (kind, value)
        if key not in self.values:
            self.counts[kind] += 1
            token = f'⟦{kind}{self.counts[kind]}⟧'
            self.values[key] = token
            self.vault[token] = value
            if render is not None:
                self.glossary[token] = render
        return self.values[key]

    def mask(self, text):
        for kind, pattern in IDENTIFIERS.items():
            def replace(match):
                value = match.groupdict().get('value') or match.group()
                return match.group().replace(value, self._put(kind, value), 1)
            text = re.sub(pattern, replace, text, flags=re.I)
        for term, translation in GLOSSARY.items():
            text = regex.sub(fr'(?<!{BOUNDARY}){term}(?!{BOUNDARY})',
                             lambda match: self._put('TERM', match.group(), translation), text)
        return text

    def restore(self, text):
        return TOKEN.sub(lambda m: self.glossary.get(m[0], self.vault.get(m[0], m[0])), text)


def _ascii_digits(text):
    return ''.join(str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text)


def _number(text):
    text = re.sub(r'(?:st|nd|rd|th)$', '', text)
    text = text.replace(',', '')
    if '.' in text:
        return text.rstrip('0').rstrip('.')
    return str(int(text))


def _word_number(parts):
    total = current = 0
    for part in parts:
        if part == 100:
            current = max(1, current) * 100
        elif part >= 1000:
            total += max(1, current) * part
            current = 0
        else:
            current += part
    return str(total + current)


def value_anchors(text, language=None):
    pack = _words(language)
    text = ENUMERATOR.sub(' ', _ascii_digits(TOKEN.sub(' ', text))).casefold()
    text = re.sub(r'(?<=\d)\.(?=\d{2}\s*(?:[ap]\.?m\.?))', ':', text)
    anchors = []
    # Recognize explicit roles first. Each matched span is consumed exactly once.
    date_word = fr'(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({pack.month_token})(?:[\s,]+(\d{{4}}))?(?!{BOUNDARY})'
    month_first = fr'(?<!{BOUNDARY})({pack.month_token})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:[\s,]+(\d{{4}}))?(?!{BOUNDARY})'
    clock = fr'(?<!\d)(\d{{1,2}})(?::(\d{{2}}))?\s*({CLOCK_SUFFIX})(?!{BOUNDARY})'
    clock24 = r'(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)'
    numeric_date = r'(?<!\d)(\d{1,4})[/\-](\d{1,2})[/\-](\d{2,4})(?!\d)'

    def named_date(match, day, month):
        return f'{match[3] or "?"}-{pack.months[match[month]]:02}-{int(match[day]):02}'

    def raw_date(match):
        year, month, day = (match[1], match[2], match[3]) if len(match[1]) == 4 else (match[3], match[2], match[1])
        return f'{year}-{int(month):02}-{int(day):02}'

    def time_value(match):
        hour = int(match[1])
        suffix = match[3].replace('.', '')
        context = text[max(0, match.start() - 36):min(len(text), match.end() + 20)]
        if suffix in ('am', 'pm'):
            hour = hour % 12 + (12 if suffix == 'pm' else 0) if 1 <= hour <= 12 else -1
        elif 1 <= hour <= 12:
            if regex.search(r'शाम|संध्या|दोपहर|સાંજ|બપોર|in the evening|in the afternoon', context):
                hour = hour % 12 + 12
            elif regex.search(r'रात|રાત|at night', context):
                hour = hour % 12 + (12 if hour >= 6 and hour != 12 else 0)
            elif regex.search(r'सुबह|सवेरे|સવારે|in the morning', context):
                hour = hour % 12
            else:
                return f'{hour:02}:{match[2] or "00"} (period unspecified)'
        return f'{hour:02}:{match[2] or "00"}'

    used = [False] * len(text)
    for role, pattern, convert in (
        ('date', date_word, lambda m: named_date(m, 1, 2)),
        ('date', month_first, lambda m: named_date(m, 2, 1)),
        ('date', numeric_date, raw_date),
        ('time', FORM_CLOCK, lambda m: f'{int(m[1]):02}:{m[2]}'),
        ('time', clock, time_value),
        ('time', clock24, lambda m: f'{int(m[1]):02}:{m[2]}'),
        ('amount', fr'(?:{CURRENCIES})\s*({NUMBER})(?!{BOUNDARY})', lambda m: _number(m[1])),
        ('amount', fr'(?<!{BOUNDARY})({NUMBER})\s*(?:{CURRENCIES})(?!{BOUNDARY})', lambda m: _number(m[1])),
    ):
        for match in regex.finditer(pattern, text):
            start, end = match.span()
            if not any(used[start:end]):
                anchors.append((start, role, convert(match)))
                used[start:end] = [True] * (end - start)

    rest = ''.join(' ' if used[i] else character for i, character in enumerate(text))
    pending = []
    pending_end = 0
    for match in pack.quantity.finditer(rest):
        word = match[0]
        gap = text[pending_end:match.start()]
        continuation = pending and regex.fullmatch(r'[\s-]*(?:and\s+)?', gap) and (
            pack.words.get(word, 0) >= 100 or pending[-1][1] >= 20
        )
        if pending and not continuation:
            anchors.append((pending[0][0], 'quantity', _word_number([value for _, value in pending])))
            pending = []
        if word in pack.words:
            pending.append((match.start(), pack.words[word]))
            pending_end = match.end()
        else:
            anchors.append((match.start(), 'quantity', _number(word)))
    if pending:
        anchors.append((pending[0][0], 'quantity', _word_number([value for _, value in pending])))
    return [(role, value) for _, role, value in sorted(anchors)]


def marker_anchors(text, language=None):
    markers = []
    text = text.casefold().replace('’', "'")
    if language not in (None, *_languages.LEGACY):
        text = unicodedata.normalize('NFC', text)
    for category, pattern in _words(language).markers.items():
        # Phase 1: case-insensitive. The text is casefolded, so before Phase 1 the terms 'I think', 'I suspect' and
        # 'I am not sure' could never match: an English uncertainty was invisible and a kept one was a false alarm.
        for match in pattern.finditer(text):
            markers.append((match.start(), category))
    return [category for _, category in sorted(markers)]


def digit_numbers(text):
    """Every number written in digits, normalised: '૦૮/૩૦' -> 8, 30; '5,000' -> 5000; English month names -> numbers."""
    text = ENUMERATOR.sub(' ', _ascii_digits(TOKEN.sub(' ', text))).casefold()
    numbers = [_number(match) for match in re.findall(r'\d+(?:,\d{2,3})*(?:\.\d+)?', text)]
    numbers += [str(MONTHS[month]) for month in re.findall(r'\b(' + '|'.join(
        m for m in MONTHS if m.isascii()) + r')\b', text)]
    return collections.Counter(numbers)


# Phase 1: numbers written as words. digit_numbers() sees only digits, so before Phase 1 a Gujarati or Hindi number word
# (બે, दो) dropped from the English, or a number the English invented, reached L2 and L3 unchecked. One (એક, एक, one) is
# left out on purpose: it is also the indefinite article ("એક ઇસમ" = "a person").
CLOCK_ENGLISH = regex.compile(r'(?<!\d)\d{1,2}:\d{2}(?!\d)|(?<!\d)\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?|o.clock)(?![a-z])', regex.I)


def word_numbers(text, language=None):
    """Values of numbers written as words ('બે' -> 2, 'twenty five' -> 25), ignoring every digit."""
    letters = regex.sub(r'\p{Nd}+', ' ', TOKEN.sub(' ', text))
    if language not in (None, *_languages.LEGACY):
        letters = unicodedata.normalize('NFC', letters)
    return collections.Counter(value for role, value in value_anchors(letters, language)
                               if role == 'quantity' and value != '1')


def all_numbers(text, skip_clock=False, language=None):
    if skip_clock:
        text = CLOCK_ENGLISH.sub(' ', text)
    numbers = digit_numbers(text) + word_numbers(text, language)
    numbers.pop('1', None)
    return numbers


# Phase 1: number words in romanised Gujarati or Hindi ("be", "tran", "paanch hajaar"), the way complaints are typed
# on phones. Used only for a source with no Gujarati or Devanagari letters, and only on the lenient side: a number in
# the English that one of these words accounts for is not "added". They never make "Number words kept" demand a
# number, because several are also English words ("be", "do") and an English source would then raise false alarms.
ROMAN_UNITS = {
    'be': 2, 'bey': 2, 'do': 2, 'don': 2, 'tran': 3, 'tranh': 3, 'teen': 3, 'tin': 3, 'char': 4, 'chaar': 4,
    'chār': 4, 'paanch': 5, 'panch': 5, 'pach': 5, 'paach': 5, 'chha': 6, 'chh': 6, 'chhah': 6, 'chhe': 6, 'saat': 7,
    'sat': 7, 'aath': 8, 'aanth': 8, 'ath': 8, 'nav': 9, 'nau': 9, 'das': 10, 'dus': 10, 'agiyaar': 11, 'agyaar': 11,
    'gyarah': 11, 'baar': 12, 'barah': 12, 'pandar': 15, 'pandrah': 15, 'vees': 20, 'bees': 20, 'trees': 30,
    'tees': 30, 'chaalees': 40, 'chalis': 40, 'pachaas': 50, 'pachas': 50,
}
ROMAN_MULTIPLIERS = {'so': 100, 'sau': 100, 'hajaar': 1000, 'hajar': 1000, 'hazaar': 1000, 'hazar': 1000,
                     'lakh': 100000, 'laakh': 100000}
INDIC_LETTER = _languages.INDIC_LETTER  # v7.9: every Indic script, not only Devanagari and Gujarati


def romanised_numbers(text):
    """Values that romanised Gujarati / Hindi number words in `text` can stand for: each unit, and unit x multiplier
    for a unit followed by a multiplier ('paanch hajaar' -> 5 and 5000). Empty for text with Indic letters."""
    if INDIC_LETTER.search(text):
        return collections.Counter()
    words = regex.findall(r'\p{L}+', TOKEN.sub(' ', text).casefold())
    values = collections.Counter()
    for i, word in enumerate(words):
        if word in ROMAN_UNITS:
            unit = ROMAN_UNITS[word]
            values[str(unit)] += 1
            if i + 1 < len(words) and words[i + 1] in ROMAN_MULTIPLIERS:
                values[str(unit * ROMAN_MULTIPLIERS[words[i + 1]])] += 1
    return values


def number_checks(source, candidate, language=None, native=''):
    """L1: a number word in the source must reach the English (as a word or in digits), and the English may not
    contain a number (two or more) that the source does not. Clock times in the English are left to the clock rule."""
    # v8.5: `native` is the script reading of a romanised source (transliterate.for_checks); its number words count.
    words_source = source + '\n' + native if native else source
    source_all = all_numbers(words_source, language=language) | romanised_numbers(source)
    english_all = all_numbers(candidate)
    expected_words = word_numbers(words_source, language)
    lost = expected_words - english_all
    added = all_numbers(candidate, skip_clock=True) - source_all
    return [
        {'name': 'Number words kept', 'ok': not lost,
         'detail': 'Every number written as a word in the source appears in the English.' if not lost else
                   'A number written as a word in the source is missing from the English: ' + ', '.join(sorted(lost)) + '.',
         'expected': sorted(expected_words.elements()), 'missing': sorted(lost.elements()), 'slot': 'quantity'},
        {'name': 'No numbers added', 'ok': not added,
         'detail': 'The English adds no number that the source does not contain.' if not added else
                   'The English contains a number the source does not: ' + ', '.join(sorted(added)) + '.',
         'added': sorted(added.elements()), 'slot': 'quantity'},
    ]


def money(text):
    return [value for role, value in value_anchors(text) if role == 'amount']


# Markers whose loss is critical in both directions; for the others the English must keep what the source has.
STRICT_MARKERS = ('polarity',)


def _source_clocks(text):
    """(hour, minute or None). 'અગ્યારેક વાગ્યે' is about 11. 'સાડા આંઠ' is 8:30, not 8:45."""
    words = {'અગ્યાર': 11, 'અગિયાર': 11, 'બાર': 12, 'દસ': 10, 'નવ': 9, 'આંઠ': 8, 'આઠ': 8, 'સાત': 7,
             'છ': 6, 'પાંચ': 5, 'ચાર': 4, 'ત્રણ': 3, 'બે': 2, 'એક': 1}
    keys = sorted(words, key=len, reverse=True)
    found = []
    for match in regex.finditer(r'(?:(સાડા|સવા|પોણા|પોણે)\s+)?(?<!\p{L})(' + '|'.join(keys) +
                                 r')ેક?(?!\p{L})\s*વાગ', text):
        hour = words[match[2]]
        if match[1] == 'સાડા':
            found.append((hour, 30))
        elif match[1] == 'સવા':
            found.append((hour, 15))
        elif match[1] in ('પોણા', 'પોણે'):
            found.append((hour - 1 or 12, 45))
        else:
            found.append((hour, None))
    return found


def _source_clock_hours(text):
    """Hours written as Gujarati words before વાગ ('અગ્યારેક વાગ્યે' is about 11)."""
    return [hour for hour, _minute in _source_clocks(text)]


def _english_hours(text):
    """Hours in an English line, on a 12-hour clock, so 17:00 agrees with પાંચ."""
    found = set()
    for match in regex.finditer(r'\b(\d{1,2}):(\d{2})\b', text):
        hour = int(match[1])
        if hour <= 23:
            found.add(hour % 12 or 12)
    for match in regex.finditer(r'(?<!\d)(\d{1,2})(?!\d)', text):
        hour = int(match[1])
        if 1 <= hour <= 12:
            found.add(hour)
    for word, hour in {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
                       'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12}.items():
        if regex.search(rf'\b{word}\b', text, regex.I):
            found.add(hour)
    return found


def _wording_checks(source, candidate):
    """Local checks for facts the digit rule cannot see: clock words, Activa, and a house number."""
    checks = []
    clocks = _source_clocks(source)
    if clocks:
        got = _english_hours(candidate)
        missing = []
        for hour, minute in clocks:
            label = str(hour) if minute is None else f'{hour}:{minute:02d}'
            if hour not in got or (minute is not None and not regex.search(rf'(?<!\d){hour}:{minute:02d}\b', candidate)):
                missing.append(label)
        checks.append({'name': 'Clock words', 'ok': not missing,
                       'detail': 'A time written in Gujarati words must be the same time in the English. સાડા is half past.',
                       'expected': [str(hour) if minute is None else f'{hour}:{minute:02d}' for hour, minute in clocks],
                       'observed': sorted(got), 'slot': 'quantity'})
    problems = []
    if 'એક્ટીવા' in source and not regex.search(r'(?i)(?<![a-z])activa(?![a-z])', candidate):
        problems.append('એક્ટીવા must stay “Activa”.')
    if 'એક્ટીવા' in source and regex.search(r'(?i)(?<![a-z])active(?![a-z])', candidate) \
            and 'activa' not in candidate.casefold():
        problems.append('“active” is not Activa.')
    if 'બોપલ' in source and not regex.search(r'(?i)(?<![a-z])bopal(?![a-z])', candidate):
        problems.append('બોપલ is Bopal.')
    if regex.search(r'તા\.?\s*ટા', source) and regex.search(r'(?i)\btata\b', candidate):
        problems.append('તા.ટા. is the form’s date and time, not Tata.')
    if regex.search(r'આપ\s*સાહેબ', source) and regex.search(r'(?i)you,?\s+the complainant', candidate):
        problems.append('આપ સાહેબ is the officer being addressed, not the complainant.')
    if 'ગુજરાન' in source and regex.search(r'(?i)\bgujarat\b', candidate):
        problems.append('ગુજરાન is a livelihood, not Gujarat.')
    # A name typed with no spaces after મારુ નામ was copied by a checked English as one invented word.
    glued = regex.search(r'(?<!\p{L})(?:(?!\d)\p{Gujarati}){12,}(?!\p{L})', source)
    if glued and regex.search(r'\b[A-Za-z]{14,}\b', candidate):
        problems.append('Words run together in the Gujarati were copied as one English word.')
    house = regex.search(r'મ\.?\s*નં', source)
    mobile = regex.search(r'મોબાઇલ|મોબાઈલ|મો\.?\s*નં', source)
    if house and not mobile and regex.search(r'(?i)\bmobile\b', candidate):
        problems.append('મ.નં is a house number, not a mobile number.')
    if problems or 'એક્ટીવા' in source or (house and not mobile):
        checks.append({'name': 'Police vocabulary', 'ok': not problems,
                       'detail': ' '.join(problems) or 'Activa and house numbers keep their meaning.',
                       'slot': 'quantity'})
    return checks


def failed_wording(source, english):
    """The first local wording rule the English breaks, or None when it can be shown as checked."""
    if not english:
        return None
    failed = next((check for check in check_anchors(source, english)
                   if check['name'] in ('Clock words', 'Police vocabulary') and not check['ok']), None)
    return failed['detail'] if failed else None


# v8.1: who is speaking and which party is which. The speaker errors that the meaning markers could not see ("I saw"
# -> "He saw", "my phone" -> "his phone", "the accused hit" -> "the complainant hit") were 16 of 20 missed on the
# fictional dev set in v6 and v7. Two narrow anchors, never a whole-statement comparison (that failed on correct
# translations in the real-document test):
#   first person: the English must keep at least as many I/me/my/we/our as the source has (Gujarati and Hindi drop
#     the subject, so the English may have more, never fewer);
#   party roles: a party named in the source (accused, complainant, witness) must be named in the English, and the
#     English may not name a complainant or witness the source does not (an invented accused is the separate
#     'Roles not invented' check).
FIRST_PERSON = {
    # મારી is also the verb "kill/beat" (મારી નાખવાની = to kill): counted only when no such verb follows.
    'gu': ('હું', 'મેં', 'મને', 'મારા', 'મારો', r're:મારી(?!\s*(?:નાખ|નાંખ|નાખવ|નાંખવ|દીધ|દેવ))', 'મારું', 'મારુ', 'અમે', 'અમને', 'અમારા', 'અમારો', 'અમારી',
           'અમારું', 'મારાથી', 'મારામાં', 'મારાં'),
    'hi': ('मैं', 'मैंने', 'मुझे', 'मुझसे', 'मेरा', 'मेरी', 'मेरे', 'हम', 'हमने', 'हमें', 'हमारा', 'हमारी', 'हमारे'),
    'en': ('i', 'me', 'my', 'mine', 'myself', 'we', 'us', 'our', 'ours', "i'm", "i've", "i'd"),
}
ROLE_WORDS = {
    'gu': {'accused': ('આરોપી-',), 'complainant': ('ફરિયાદી-', 'ફરીયાદી-'), 'witness': ('સાહેદ-', 'સાક્ષી-')},
    'hi': {'accused': ('आरोपी-', 'अभियुक्त-', 'मुलजिम-'), 'complainant': ('शिकायतकर्ता-', 'फरियादी-', 'परिवादी-'),
           'witness': ('गवाह-', 'साक्षी-')},
}
ENGLISH_ROLES = {
    'accused': regex.compile(r"(?<!\b(?:he|she|they|i|we|you|who|was|were|is|are|has|have|had|been|being|falsely|"
                             r"wrongly)\s+)\baccused\b", regex.I),
    'complainant': regex.compile(r'\b(?:complainants?|informants?)\b', regex.I),
    'witness': regex.compile(r'\bwitness(?:es)?\b(?!ed)', regex.I),
}


def _role_patterns(language):
    lang = _languages.get(language) if language not in (None, *_languages.LEGACY) else None
    if lang and lang.first_person:
        first, roles = lang.first_person + FIRST_PERSON['en'], lang.roles
    else:
        first = FIRST_PERSON['gu'] + FIRST_PERSON['hi'] + FIRST_PERSON['en']
        roles = {r: ROLE_WORDS['gu'][r] + ROLE_WORDS['hi'][r] for r in ROLE_WORDS['gu']}
    return (regex.compile(_languages.marker_pattern(first, BOUNDARY), regex.I),
            {role: regex.compile(_languages.marker_pattern(terms, BOUNDARY), regex.I) for role, terms in roles.items()})


def first_person(text, language=None):
    text = unicodedata.normalize('NFC', TOKEN.sub(' ', text)).casefold().replace('’', "'")
    return len(_role_patterns(language)[0].findall(text))


# Looser source spellings, used only to excuse a role the English names (romanised 'fariyaadi', code-mixed
# 'complaintીને'); never to demand one, since 'complaint' is also the document itself.
LOOSE_ROLES = {role: regex.compile(_languages.marker_pattern(terms, BOUNDARY), regex.I) for role, terms in {
    'accused': ('aarop-', 'arop-', 'accus-', 'mulzim-', 'muljim-'),
    'complainant': ('fariya-', 'fariyaa-', 'phariya-', 'complain-', 'shikayat-', 'informant-'),
    'witness': ('saahed-', 'sahed-', 'gavah-', 'gawah-', 'gawaah-', 'sakshi-', 'saakshi-', 'witness-'),
}.items()}


def party_roles(text, language=None, english=False, loose=False):
    text = unicodedata.normalize('NFC', TOKEN.sub(' ', text))
    patterns = ENGLISH_ROLES if english else _role_patterns(language)[1]
    found = {role for role, pattern in patterns.items() if pattern.search(text)}
    if not english:  # an English word in the source (code-mixed text) counts too
        found |= {role for role, pattern in ENGLISH_ROLES.items() if pattern.search(text)}
    if loose:
        found |= {role for role, pattern in LOOSE_ROLES.items() if pattern.search(text)}
    return found


def role_checks(source, candidate, language=None):
    """L1 (v8.1): first person kept, and the parties named in the source keep their roles in the English."""
    in_source, in_english = first_person(source, language), first_person(candidate, 'en')
    source_roles, english_roles = party_roles(source, language), party_roles(candidate, english=True)
    lost_roles = sorted(source_roles - english_roles)
    added_roles = sorted((english_roles - party_roles(source, language, loose=True)) - {'accused'})
    return [
        {'name': 'Speaker kept', 'ok': in_english >= in_source,
         'detail': 'The English keeps every first-person reference (I, me, my, we) of the source.'
                   if in_english >= in_source else
                   f'The source speaks in the first person {in_source} time(s) but the English only {in_english}: '
                   'the statement may now be attributed to someone else.',
         'source_first_person': in_source, 'english_first_person': in_english, 'slot': 'speaker'},
        {'name': 'Party roles kept', 'ok': not lost_roles and not added_roles,
         'detail': 'Every party named in the source (accused, complainant, witness) keeps its role in the English.'
                   if not lost_roles and not added_roles else
                   'The English ' + '; '.join(
                       ([f'drops the {", ".join(lost_roles)} named in the source'] if lost_roles else []) +
                       ([f'names a {", ".join(added_roles)} the source does not'] if added_roles else [])) + '.',
         'source_roles': sorted(source_roles), 'english_roles': sorted(english_roles), 'slot': 'actor'},
    ]


def check_anchors(source, candidate, language=None):
    from . import entities as _entities  # v8.2 (imported here: entities imports languages only, rules is imported early)
    from . import transliterate as _transliterate
    # v8.5: a romanised source is also read in its own script ("n hato" -> "ન હતો"), so its negation, number words
    # and party roles count. Digits and names are read from the original only.
    native = _transliterate.for_checks(source, language)
    words_source = source + '\n' + native if native else source
    """L1: no number written in digits may be dropped or changed, amounts keep their order, and meaning markers
    survive. A time or a police word that the English changes is held here too."""
    expected, observed = digit_numbers(source), digit_numbers(candidate)
    missing = expected - observed
    expected_money, observed_money = money(source), money(candidate)
    # v7.9: `language` (the identified source language) selects that language's word pack for the source side.
    expected_markers, actual_markers = marker_anchors(words_source, language), marker_anchors(candidate)
    lost = collections.Counter(expected_markers) - collections.Counter(actual_markers)
    added = {label: n for label, n in (collections.Counter(actual_markers) - collections.Counter(expected_markers)).items()
             if label in STRICT_MARKERS}
    marker_slot = next((slot for label, slot in [('polarity', 'polarity'), ('reported speech', 'evidentiality'),
                                                 ('uncertainty', 'certainty'), ('approximation', 'certainty')]
                        if label in lost or label in added), 'statement')
    return [
        {'name': 'Values and roles', 'ok': not missing and [v for v in observed_money if v in expected_money] == expected_money,
         'detail': 'Every number in the source appears in the English, and amounts keep their order.',
         'expected': sorted(expected.elements()), 'observed': sorted(observed.elements()),
         'missing': sorted(missing.elements()), 'slot': 'quantity'},
        {'name': 'Meaning markers', 'ok': not lost and not added,
         'detail': 'Negation, approximation, uncertainty and reported-speech markers survive translation.',
         'expected': expected_markers, 'observed': actual_markers, 'slot': marker_slot},
        *number_checks(source, candidate, language, native),
        *role_checks(words_source, candidate, language),
        *_entities.name_checks(source, candidate, language),
        *_entities.object_checks(words_source, candidate, language),
        *_wording_checks(source, candidate),
    ]
