"""v8.2 name and object anchors (L1, rules, no model).

Entity errors were the largest miss left in v7 (15 of 16 missed on the fictional dev set): a name, an object or a
place in the English that is not the one in the source ("Rameshbhai" -> "Mahesh", "phone" -> "wallet",
"motorcycle" -> "car", "market" -> "station"). Two narrow checks:

Names. Every capitalised name in the English must sound like some word of the source. Both sides are reduced to a
consonant skeleton (vowels and h dropped, aspirates folded: ભ/भ/bh -> b, શ/ष/sh -> s, વ/v/w/b -> v ...) and compared:
same first consonant and a similarity of at least NAME_MATCH. Any Brahmi-derived script works (the Indic blocks share
one layout, so a letter is mapped through its Devanagari twin); Arabic-script and Ol Chiki sources are skipped.
Only names the English ADDS are checked: a source name the English leaves out is left to the checker model.

Objects and places. A small police lexicon of concepts (phone, motorcycle, knife, house, market...) with the source
words for Gujarati, Hindi and English and the English words that may translate them. When the source names a
concept, the English must use one of its words. Ambiguous source words (ગાડી, गाड़ी = car, vehicle, cart) accept
every reading. Other languages: names only, until their packs get a lexicon.
"""
import difflib
import unicodedata

import regex

from . import languages

ENTITY_VERSION = 'entities-v1'
NAME_MATCH = 0.75
TOKEN = regex.compile(r'⟦(?:ID|EMAIL|PHONE|VEHICLE|ACCOUNT|DOB|TERM)\d+⟧')

# Devanagari consonant -> skeleton letter. Other Brahmi scripts are mapped through the same offset (U+0980 Bengali,
# U+0A00 Gurmukhi, U+0A80 Gujarati, U+0B00 Odia, U+0B80 Tamil, U+0C00 Telugu, U+0C80 Kannada, U+0D00 Malayalam).
_DEVA = {
    'क': 'k', 'ख': 'k', 'ग': 'g', 'घ': 'g', 'ङ': 'n', 'च': 'c', 'छ': 'c', 'ज': 'j', 'झ': 'j', 'ञ': 'n',
    'ट': 't', 'ठ': 't', 'ड': 'd', 'ढ': 'd', 'ण': 'n', 'त': 't', 'थ': 't', 'द': 'd', 'ध': 'd', 'न': 'n', 'ऩ': 'n',
    'प': 'p', 'फ': 'p', 'ब': 'v', 'भ': 'v', 'म': 'm', 'य': 'y', 'र': 'r', 'ऱ': 'r', 'ल': 'l', 'ळ': 'l', 'ऴ': 'l',
    'व': 'v', 'श': 's', 'ष': 's', 'स': 's', 'ह': '', 'क़': 'k', 'ख़': 'k', 'ग़': 'g', 'ज़': 'j', 'ड़': 'r', 'ढ़': 'r',
    'फ़': 'p', 'य़': 'y',
}
_BLOCKS = (0x0900, 0x0980, 0x0A00, 0x0A80, 0x0B00, 0x0B80, 0x0C00, 0x0C80, 0x0D00)
_LATIN = (('sh', 's'), ('ch', 'c'), ('kh', 'k'), ('gh', 'g'), ('jh', 'j'), ('th', 't'), ('dh', 'd'), ('ph', 'p'),
          ('bh', 'v'), ('x', 'ks'), ('q', 'k'), ('z', 'j'), ('w', 'v'), ('b', 'v'), ('f', 'p'), ('h', ''))


def _indic_skeleton(word):
    out = []
    for char in unicodedata.normalize('NFC', word):
        code = ord(char)
        for base in _BLOCKS:
            if base <= code < base + 0x80:
                twin = chr(0x0900 + code - base)
                out.append(_DEVA.get(twin, ''))
                break
    return ''.join(out)


def _latin_skeleton(word):
    word = unicodedata.normalize('NFKD', word.casefold())
    word = ''.join(c for c in word if 'a' <= c <= 'z')
    for old, new in _LATIN:
        word = word.replace(old, new)
    word = regex.sub(r'[aeiouy]+$', '', word)  # a final y is a vowel in English spellings (Sanjay keeps its j-y)
    return regex.sub(r'[aeiou]', '', word)


def skeleton(word):
    return _indic_skeleton(word) if languages.is_indic(word) else _latin_skeleton(word)


def _y_tail(word):
    return regex.sub(r'y$', '', word)


def sounds_like(english, source_word):
    a, b = _y_tail(_latin_skeleton(english)), _y_tail(skeleton(source_word))
    if len(a) < 2 or len(b) < 2 or a[0] != b[0]:
        return False
    if b.startswith(a) or a.startswith(b):  # Rameshbhai / Ramesh, Patel / Pateliya
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= NAME_MATCH


# Capitalised English words that are not names (titles, places in forms, documents, days and months).
NOT_NAMES = frozenset('''
i a an the on in at to of and or but then when while after before as by for from with my his her their our your he she
it they we this that these those there here what who where why how mr mrs ms shri smt sri km kumari dr sir madam
police station inspector sub sub-inspector constable head assistant officer psi pi asi hc pc court magistrate judge
government hospital civil district taluka village city town nagar road street society colony area market bazaar bank
branch section sections act rules ipc bns bnss crpc mv fir ndps pocso it rs inr no number mobile phone otp upi atm
pan aadhaar card gujarat india indian hindi gujarati english state national highway nh sh complainant accused witness
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september
october november december am pm
'''.split())


def english_names(text):
    """Capitalised words that may be names: not the first word of a sentence, not a known title or form word."""
    text = TOKEN.sub(' ', text)
    names = []
    for match in regex.finditer(r'(?<![\p{L}\p{N}])\p{Lu}[\p{Ll}]+(?:-\p{Lu}[\p{Ll}]+)?', text):
        word = match[0]
        before = text[:match.start()].rstrip()
        if not before or before[-1] in '.!?:;"“(' or word.casefold() in NOT_NAMES:
            continue
        names.append(word)
    return names


def name_checks(source, candidate, language=None):
    if regex.search(r'[\p{Script=Arabic}\p{Script=Ol_Chiki}\p{Script=Meetei_Mayek}]', source):
        return []
    words = regex.findall(r'[\p{L}\p{M}]+', TOKEN.sub(' ', source))
    unknown = sorted({name for name in english_names(candidate)
                      if not any(sounds_like(name, word) for word in words)})
    return [{'name': 'Names match the source', 'ok': not unknown,
             'detail': 'Every name in the English sounds like a word of the source.' if not unknown else
                       'The English has a name that does not appear in the source: ' + ', '.join(unknown) + '.',
             'added': unknown, 'slot': 'actor', 'method': ENTITY_VERSION}]


# concept -> (source terms for gu, hi, en; English words that translate it). '-' marks a stem (languages.py).
LEXICON = {
    # ફોન કર્યો / फोन किया = "called": the verb is not the object, and "call" may translate either.
    'phone': (('મોબાઇલ', 'મોબાઈલ', r're:ફોન(?!\s*(?:કર|કરી|કર્ય|કરે|કરવ))[\p{L}\p{M}]*', 'मोबाइल',
               r're:फ़?ोन(?!\s*(?:कर|किया|किये|किए))[\p{L}\p{M}]*'),
              ('phone', 'mobile', 'cellphone', 'handset', 'smartphone', 'call', 'called')),
    'motorcycle': (('મોટર સાયકલ', 'મોટરસાયકલ', 'મોટર સાઇકલ', 'મોટરસાઇકલ', 'બાઇક', 'બાઈક', 'मोटरसाइकिल',
                    'मोटर साइकिल', 'बाइक', 'motorcycle', 'motorbike'),
                   ('motorcycle', 'motorbike', 'bike', 'two-wheeler', 'motor cycle')),
    'scooter': (('સ્કૂટર', 'સ્કુટર', 'એક્ટીવા', 'એક્ટિવા', 'स्कूटर', 'स्कूटी', 'एक्टिवा', 'scooter', 'activa'),
                ('scooter', 'scooty', 'activa', 'two-wheeler', 'moped')),
    'car': (('કાર', 'कार', 'car'), ('car', 'vehicle', 'jeep', 'suv')),
    'knife': (('છરી', 'છરો', 'ચપ્પુ', 'ચપ્પા', 'चाकू', 'छुरा', 'छुरी', 'knife'), ('knife', 'blade', 'dagger')),
    'stick': (('લાકડી', 'ધોકો', 'ધોકા', 'ધોકાથી', 'लाठी', 'डंडा', 'डंडे', 'डंडों', 'stick'),
              ('stick', 'lathi', 'baton', 'club', 'rod', 'cane', 'cudgel')),
    # not ઘરેણાં (jewellery)
    'house': ((r're:ઘર(?!ેણ)[\p{L}\p{M}]*', 'घर-', 'house', 'home'), ('house', 'home', 'residence', 'dwelling')),
    'shop': (('દુકાન-', 'दुकान-', 'shop'), ('shop', 'store')),
    'market': (('બજાર-', 'માર્કેટ', 'बाजार-', 'बाज़ार-', 'market', 'bazaar'), ('market', 'bazaar', 'marketplace')),
    'hospital': (('દવાખાન-', 'હોસ્પિટલ-', 'હોસ્પીટલ-', 'अस्पताल-', 'हॉस्पिटल-', 'दवाखान-', 'hospital'),
                 ('hospital', 'clinic', 'dispensary')),
    'temple': (('મંદિર-', 'मंदिर-', 'temple'), ('temple', 'shrine', 'mandir')),
    'door': (('દરવાજ-', 'બારણ-', 'दरवाज-', 'दरवाज़-', 'door'), ('door', 'gate', 'entrance')),
    'window': (('બારી', 'બારીમાંથી', 'खिड़की', 'खिडकी', 'window'), ('window',)),
    'bangle': (('બંગડી-', 'चूड़ी-', 'चूड़ि-', 'चूडी-', 'कंगन', 'bangle'), ('bangle', 'bracelet', 'kada')),
    'ring': (('વીંટી-', 'વીટી-', 'अंगूठी-', 'ring'), ('ring',)),
    'chain': (('ચેઇન', 'ચેન', 'સાંકળ', 'चेन', 'चैन', 'जंजीर', 'chain'), ('chain', 'necklace')),
    'wallet': (('પાકીટ', 'પાકિટ', 'પર્સ', 'पर्स', 'बटुआ', 'wallet', 'purse'), ('wallet', 'purse')),
    'bag': (('થેલી', 'થેલો', 'થેલા', 'બેગ', 'थैला', 'थैली', 'बैग', 'bag'), ('bag', 'sack', 'pouch')),
    'account': (('ખાતા-', 'ખાતું', 'ખાતુ', 'खाता', 'खाते', 'खातों', 'account'), ('account',)),
}
_BOUNDARY = r'[\p{L}\p{M}\p{N}]'
_SOURCE = {concept: regex.compile(languages.marker_pattern(terms, _BOUNDARY), regex.I)
           for concept, (terms, _) in LEXICON.items()}
_ENGLISH = {concept: regex.compile(r'\b(?:' + '|'.join(regex.escape(w).replace(r'\ ', r'[\s-]+') for w in words)
                                   + r')(?:s|es)?\b', regex.I)
            for concept, (_, words) in LEXICON.items()}


def object_checks(source, candidate, language=None):
    if language not in (None, 'gu', 'hi', 'en', 'mul'):
        return []
    source = unicodedata.normalize('NFC', TOKEN.sub(' ', source))
    candidate = TOKEN.sub(' ', candidate)
    lost = sorted(c for c, pattern in _SOURCE.items() if pattern.search(source) and not _ENGLISH[c].search(candidate))
    return [{'name': 'Objects and places kept', 'ok': not lost,
             'detail': 'Every object or place from the police lexicon in the source is named in the English.'
                       if not lost else 'The source names ' + ', '.join(lost) + ', but the English does not.',
             'missing': lost, 'slot': 'object', 'method': ENTITY_VERSION}]
