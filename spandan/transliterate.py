"""v8.5 romanised text in its own script, for the rule checks only.

A complaint typed in Latin letters ("men koeene OTP aapyo n hato") was translated since v7.4, but the L1 word checks
read Gujarati or Devanagari words and found nothing in it: the negation 'n' was invisible, so a correct "did not"
looked ADDED and was held, while a dropped one passed; 'aaropee' (accused) was invisible, so a correct "the accused"
was held as invented. On the fictional romanised slice that was 7 of 18 correct translations held.

`to_native(text, language)` writes the Latin words in the language's script. The result is never shown or
translated; check_anchors and the role checks read it beside the original. Backends:

    rules      (default) the v7.4 Gujarati rule table, plus phone spellings that the table cannot know (men -> મેં);
               Hindi through the Gujarati table and the shared Indic block layout (Gujarati letter -> Devanagari twin)
    indicxlit  AI4Bharat IndicXlit, if installed (pip install ai4bharat-transliteration) and SPANDAN_XLIT=indicxlit;
               covers the other scheduled languages. Optional, offline once its model files are present.

Phone romanisation has no diacritics, so dental and retroflex (t/ṭ, d/ḍ, n/ṇ) cannot be told apart and the rule
backend writes the dental one: a word spelled with a retroflex in the word lists (મોટર) may not match. That only
makes a check see less, as before v8.5; it never makes it see something that is not there.
"""
import os
from functools import lru_cache

import regex

from . import normalise

XLIT_VERSION = 'xlit-v1'
# Phone spellings the letter table cannot recover (an anusvara, a long vowel written short).
EXCEPTIONS = {
    'gu': {'men': 'મેં', 'hun': 'હું', 'hu': 'હું', 'che': 'છે', 'chhe': 'છે', 'nathi': 'નથી', 'nahi': 'નહીં',
           'nahin': 'નહીં', 'ne': 'ને', 'na': 'ન', 'n': 'ન'},
    'hi': {'main': 'मैं', 'mai': 'मैं', 'maine': 'मैंने', 'mujhe': 'मुझे', 'nahin': 'नहीं', 'nahi': 'नहीं',
           'hai': 'है', 'hain': 'हैं', 'mein': 'में', 'na': 'न', 'n': 'न'},
}
_WORD = regex.compile(r'[A-Za-z]+')


_NASAL_BEFORE_CONSONANT = regex.compile('ન્(?=[ક-હ])')
_FINAL_NASAL = regex.compile('([ુાેો])ન$')


def _gujarati_word(word):
    lower = word.lower()
    if lower in EXCEPTIONS['gu']:
        return EXCEPTIONS['gu'][lower]
    converted = normalise._transliterate_word(lower)
    if converted:  # phones write the anusvara as n: kahyun -> કહ્યું, maan -> માં, bangadi -> બંગદી
        converted = _FINAL_NASAL.sub(r'\1ં', _NASAL_BEFORE_CONSONANT.sub('ં', converted))
    return converted


def _devanagari_twin(gujarati):
    # The Gujarati block (U+0A80) mirrors Devanagari (U+0900) letter for letter.
    return ''.join(chr(ord(c) - 0x0A80 + 0x0900) if '\u0a80' <= c <= '\u0aff' else c for c in gujarati)


def _hindi_word(word):
    lower = word.lower()
    if lower in EXCEPTIONS['hi']:
        return EXCEPTIONS['hi'][lower]
    converted = _gujarati_word(lower) if lower not in EXCEPTIONS['gu'] else normalise._transliterate_word(lower)
    return _devanagari_twin(converted) if converted else None


@lru_cache(maxsize=1)
def _xlit_engine():
    if os.environ.get('SPANDAN_XLIT') != 'indicxlit':
        return None
    try:
        from ai4bharat.transliteration import XlitEngine  # optional dependency
    except Exception:
        return None
    return XlitEngine


def _indicxlit(text, language):
    engine_class = _xlit_engine()
    if engine_class is None:
        return None
    try:
        engine = engine_class(language, beam_width=4, rescore=False)
        words = _WORD.findall(text)
        out = [engine.translit_word(w, topk=1)[language][0] for w in words]
    except Exception:
        return None
    return ' '.join(out)


def to_native(text, language):
    """(native-script text of the Latin words, method) or (None, None) when no backend covers the language."""
    words = _WORD.findall(text or '')
    if not words:
        return None, None
    via_xlit = _indicxlit(text, language)
    if via_xlit:
        return via_xlit, 'indicxlit'
    convert = {'gu': _gujarati_word, 'hi': _hindi_word}.get(language)
    if convert is None:
        return None, None
    converted = [convert(w) for w in words]
    return ' '.join(c for c in converted if c), 'rules'


ENGLISH_STOPWORDS = frozenset('the a an of to and was were is are in on at he she it i my his her they them had have '
                              'has with for from by not did do that this there be been as'.split())
ROMANISED_HINTS = (normalise.GUJARATI_WORDS | normalise.HINDI_WORDS | set(EXCEPTIONS['gu']) | set(EXCEPTIONS['hi'])
                   | {'hato', 'hatee', 'hatun', 'chhun', 'kahyun', 'aapyo', 'hatoo'}) - normalise.ENGLISH_WORDS


def _short_romanised(text):
    """'mul' for a short Latin passage with romanised function words and almost no English ones (romanised_language
    needs five words and a clear Gujarati/Hindi lead; the checks only need to know the text is not English)."""
    if normalise.INDIC.search(text):
        return None
    words = [w.lower() for w in _WORD.findall(text)]
    if len(words) < 3:
        return None
    english = sum(w in ENGLISH_STOPWORDS for w in words)
    hints = sum(w in ROMANISED_HINTS or normalise._plain(w) in ROMANISED_HINTS for w in words)
    return 'mul' if hints and english / len(words) < 0.1 else None


def for_checks(source, language=None):
    """The native-script reading of a romanised source for the L1 checks, or '' when the source is not romanised
    Indic (it has Indic letters already, it reads as English, or no backend covers its language)."""
    text = regex.sub(r'⟦[^⟧]*⟧', ' ', source or '')
    detected = normalise.romanised_language(text) or _short_romanised(text)
    if not detected:
        return ''
    language = detected if detected != 'mul' else (language if language not in (None, 'en', 'mul') else 'gu')
    native, _ = to_native(source, language)
    return native or ''
