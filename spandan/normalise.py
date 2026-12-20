"""v7.4 normalisation agent: romanised Gujarati/Hindi sources and look-alike characters, before translation and checks.

Two problems, both found by the Phase 1 adversarial slices:

1. Romanised source. A Gujarati complaint typed in Latin letters ("mara ghar ma thi be mobile chorai gaya") is
   >= 98% Latin script, so `_script_language` called it English and the pipeline carried it through untranslated
   until an L0 check held it. `romanised_language()` recognises romanised Gujarati or Hindi from common function
   words, so the passage is translated as that language instead. `gujarati_from_roman()` is a rule-table
   transliteration to Gujarati script; it is only a hint for the writer (off by default, `SPANDAN_TRANSLITERATE=1`),
   used only when it round-trips exactly, and the original text stays the source for every check and for provenance.

2. Look-alike characters. Cyrillic or Greek letters that look like Latin ones ("nоt" with a Cyrillic o) blind rules
   that match words by spelling. `fold_homoglyphs()` maps them to Latin in text that is otherwise Latin, and the fold
   is recorded as a check. A letter with no Latin look-alike is left alone, so mixed-script output still fails L0.

Deterministic, no model call.
"""

import os

import regex

from . import languages

NORMALISE_VERSION = 'normalise-v1'

# Cyrillic and Greek letters that render like a Latin letter (lower and upper case).
CONFUSABLES = {
    'а': 'a', 'в': 'b', 'е': 'e', 'к': 'k', 'м': 'm', 'н': 'h', 'о': 'o', 'р': 'p', 'с': 'c', 'т': 't', 'у': 'y',
    'х': 'x', 'ѕ': 's', 'і': 'i', 'ј': 'j', 'һ': 'h', 'ԁ': 'd', 'ԛ': 'q', 'ԝ': 'w', 'ү': 'y',
    'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'У': 'Y',
    'Х': 'X', 'Ѕ': 'S', 'І': 'I', 'Ј': 'J',
    'α': 'a', 'ο': 'o', 'ρ': 'p', 'ν': 'v', 'ι': 'i', 'κ': 'k', 'τ': 't', 'υ': 'u', 'χ': 'x',
    'Α': 'A', 'Β': 'B', 'Ε': 'E', 'Ζ': 'Z', 'Η': 'H', 'Ι': 'I', 'Κ': 'K', 'Μ': 'M', 'Ν': 'N', 'Ο': 'O', 'Ρ': 'P',
    'Τ': 'T', 'Υ': 'Y', 'Χ': 'X',
}
_FOLD = str.maketrans(CONFUSABLES)
_LETTER = regex.compile(r'\p{L}')
_LATIN = regex.compile(r'\p{Script=Latin}')


def fold_homoglyphs(text):
    """(folded text, number of characters changed). Folds only when the text is Latin once look-alikes count as
    Latin (at least 90% of letters), so genuine Cyrillic, Greek or Indic text is never rewritten."""
    if not text:
        return text, 0
    letters = _LETTER.findall(text)
    confusable = sum(ch in CONFUSABLES for ch in letters)
    if not confusable:
        return text, 0
    latin = sum(bool(_LATIN.match(ch)) for ch in letters)
    if (latin + confusable) / len(letters) < 0.9:
        return text, 0
    return text.translate(_FOLD), confusable


# Function words that mark romanised Gujarati or Hindi (Latin letters, no diacritics). Words shared by both
# languages ('ne', 'ke', 'thi', 'nahi', 'par') are not used to choose between them.
GUJARATI_WORDS = {'che', 'chhe', 'chhu', 'hatu', 'hati', 'hata', 'nathi', 'ane', 'tatha', 'nu', 'ni', 'na', 'no',
                  'ma', 'man', 'mathi', 'jyare', 'mara', 'mari', 'maru', 'maro', 'tame', 'ame', 'hu', 'kidhu', 'gaya',
                  'gayo', 'gai', 'avi', 'avya', 'thayu', 'karyu', 'joyu', 'joya', 'lidhu', 'lidho', 'pase', 'sathe',
                  'tyare', 'etle', 'pan', 'em', 'evu', 'chorai', 'ghare', 'roj', 'taarikh', 'tarikh', 'sanje',
                  'savare', 'manas', 'manase', 'mane', 'temne', 'teo', 'koi', 'koine', 'kai', 'hoy', 'rite'}
HINDI_WORDS = {'hai', 'hain', 'tha', 'thi', 'aur', 'ki', 'ka', 'ke', 'ko', 'se', 'mein', 'mai', 'main',
               'mera', 'meri', 'mere', 'humne', 'unhone', 'kaha', 'gaya', 'gayi', 'gaye', 'diya', 'liya', 'dekha',
               'raha', 'rahi', 'wala', 'wali', 'aaya', 'aayi', 'hua', 'kiya', 'nahin', 'jab', 'tab', 'lekin',
               'bhi', 'yah', 'woh', 'ghar'}
# Words that are also common English words are never evidence of romanised text.
ENGLISH_WORDS = {'the', 'main', 'he', 'me', 'my', 'in', 'on', 'to', 'a', 'an', 'is', 'was', 'be', 'pan', 'man', 'hoy',
                 'no', 'em', 'tab', 'rite', 'ka', 'ki', 'mane', 'ma'}
_WORD = regex.compile(r'[A-Za-z]+')
INDIC = languages.INDIC_LETTER  # v7.9: text already in any Indic script is not romanised
# v7.9: romanised function words from the other language packs (Tamil 'illai', Bengali 'achhe'...). Words that
# are Gujarati, Hindi or English markers above are dropped, so they cannot change a Gujarati/Hindi decision.
OTHER_WORDS = {lang.code: set(lang.romanised) - GUJARATI_WORDS - HINDI_WORDS - ENGLISH_WORDS
               for lang in languages.LANGUAGES.values() if lang.romanised and lang.code not in languages.LEGACY}


def _plain(word):
    """Fold the long-vowel spellings phones and transliterators use ('maaraa', 'nathee', 'joo') to short ones."""
    return regex.sub(r'(?<=[a-z])h\b', '', word.replace('aa', 'a').replace('ee', 'i').replace('oo', 'u')) or word


def romanised_language(text, minimum_words=5):
    """'gu' or 'hi' when `text` reads as romanised Gujarati or Hindi (v7.9: or another language with romanised words
    in its pack), 'mul' when it is romanised Indic but the languages cannot be told apart, else None (English, too
    short, or already in an Indic script)."""
    if INDIC.search(text or ''):
        return None
    words = [w.lower() for w in _WORD.findall(text or '')]
    if len(words) < minimum_words:
        return None
    words_ = [w for w in words if w not in ENGLISH_WORDS]
    gu = sum(w in GUJARATI_WORDS or _plain(w) in GUJARATI_WORDS for w in words_)
    hi = sum(w in HINDI_WORDS or _plain(w) in HINDI_WORDS for w in words_)
    scores = {'gu': gu, 'hi': hi, **{code: sum(w in vocab or _plain(w) in vocab for w in words_)
                                     for code, vocab in OTHER_WORDS.items()}}
    ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    (best, top), (_, second) = ranked[0], ranked[1]
    if top / len(words) < 0.1:
        return None
    # With only Gujarati and Hindi words present this is the v7.4 rule (gu >= 2 hi -> gu; hi >= 2 gu -> hi).
    if best in ('gu', 'hi') and not any(scores[code] for code in OTHER_WORDS):
        return 'gu' if gu >= 2 * hi else 'hi' if hi >= 2 * gu else 'mul'
    return best if top >= 2 * second else 'mul'


# Rule table for romanised Gujarati -> Gujarati script (longest match first). Phone-typed romanisation has no
# diacritics, so retroflex and dental (t/ṭ, d/ḍ, n/ṇ) cannot be told apart: dental is chosen. That is why the
# output is only a hint, and only when romanising it again gives back the input exactly.
_CONSONANTS = [('chh', 'છ'), ('kh', 'ખ'), ('gh', 'ઘ'), ('ch', 'ચ'), ('jh', 'ઝ'), ('th', 'થ'), ('dh', 'ધ'),
               ('ph', 'ફ'), ('bh', 'ભ'), ('sh', 'શ'), ('k', 'ક'), ('g', 'ગ'), ('j', 'જ'), ('t', 'ત'), ('d', 'દ'),
               ('n', 'ન'), ('p', 'પ'), ('f', 'ફ'), ('b', 'બ'), ('m', 'મ'), ('y', 'ય'), ('r', 'ર'), ('l', 'લ'),
               ('v', 'વ'), ('w', 'વ'), ('s', 'સ'), ('h', 'હ'), ('z', 'ઝ')]
_VOWELS = [('aa', 'આ', 'ા'), ('ee', 'ઈ', 'ી'), ('oo', 'ઊ', 'ૂ'), ('ai', 'ઐ', 'ૈ'), ('au', 'ઔ', 'ૌ'),
           ('a', 'અ', ''), ('i', 'ઇ', 'િ'), ('u', 'ઉ', 'ુ'), ('e', 'એ', 'ે'), ('o', 'ઓ', 'ો')]
_BACK = {g: r for r, g in _CONSONANTS if r != 'w' and r != 'f' and r != 'z'}
_BACK.update({'ફ': 'f', 'ઝ': 'jh'})
_BACK_VOWELS = {g: r for r, g, _ in _VOWELS}
_BACK_SIGNS = {s: r for r, _, s in _VOWELS if s}


def _transliterate_word(word):
    out, i, after_consonant = [], 0, False
    lower = word.lower()
    while i < len(lower):
        for roman, letter in _CONSONANTS:
            if lower.startswith(roman, i):
                if after_consonant:
                    out.append('્')  # consonant cluster: no vowel between
                out.append(letter)
                i += len(roman)
                after_consonant = True
                break
        else:
            for roman, independent, sign in _VOWELS:
                if lower.startswith(roman, i):
                    if roman == 'a' and after_consonant and i + 1 == len(lower):
                        sign = 'ા'  # word-final "a" is how phones write a final long aa ("mara" = મારા-like)
                    out.append(sign if after_consonant else independent)
                    i += len(roman)
                    after_consonant = False
                    break
            else:
                return None  # a character outside the table: give up on this word
    return ''.join(out)


def _romanise_word(word):
    """Inverse of _transliterate_word, used for the round-trip check."""
    out = []
    chars = list(word)
    for i, ch in enumerate(chars):
        nxt = chars[i + 1] if i + 1 < len(chars) else ''
        if ch in _BACK:
            out.append(_BACK[ch])
            if nxt and nxt not in _BACK_SIGNS and nxt != '્':
                out.append('a')
        elif ch in _BACK_SIGNS:
            out.append('a' if ch == 'ા' and not nxt else _BACK_SIGNS[ch])
        elif ch in _BACK_VOWELS:
            out.append(_BACK_VOWELS[ch])
        elif ch == '્':
            continue
        else:
            out.append(ch)
    return ''.join(out)


def gujarati_from_roman(text):
    """(Gujarati-script text, round_trip_ok). Words that cannot be transliterated are kept in Latin letters and make
    the round trip fail, so the hint is not used."""
    ok = True

    def word(m):
        nonlocal ok
        converted = _transliterate_word(m[0])
        if converted is None or _romanise_word(converted) != m[0].lower():
            ok = False
            return m[0]
        return converted
    return regex.sub(r'[A-Za-z]+', word, text), ok


def transliteration_enabled():
    return os.environ.get('SPANDAN_TRANSLITERATE', '0') == '1'
