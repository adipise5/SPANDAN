import collections
import json
import os
import time
import unicodedata

import regex

from . import decision as decisions
from . import exemplars as exemplar_memory
from . import languages as language_registry
from . import normalise
from .brief import registration_numbers

from .intake import MAX_PASSAGE, script_spans
from .models import (PROMPT_VERSION, Frames, Language, ModelError, ModelOutputLimit, NLIInputTooLong, Review,
                     RoleAnswers, Translation, models_available, single_model)
from .rules import (LEARNED, RULES_VERSION, TOKEN, WORDS, check_anchors, digest, digit_numbers, first_person,
                    party_roles, value_anchors)

# v3.1: placeholder integrity and role binding, identifier preservation, roles not invented, and no copying from a
# neighbouring passage were added to the rule layer (L1). Records written by v2 stay readable and are not re-judged.
VALIDATOR_VERSION = 'typed-validator-v3.3'  # v7: typed-defect repair (k <= 2); romanised sources; look-alike folding
REQUIRED_LAYERS = {'L0', 'L1', 'L2', 'L3'}
LANGUAGE_MINIMUM = 0.85
LANGUAGES = {'en', 'hi', 'gu', 'bn', 'mr', 'pa', 'ur', 'ta', 'te', 'kn', 'ml', 'or',
             'as', 'ks', 'kok', 'ne', 'sa', 'sd', 'mai', 'doi', 'brx', 'mni', 'sat', 'si', 'mul'}

QUESTIONS = {
    'en': {
        'language': 'Which language is this passage written in?',
        'speaker': 'Who made this statement?',
        'evidentiality': 'Did the complainant witness this directly, or did someone tell them? If told, by whom?',
        'polarity': 'Does this passage say the event happened, or that it did not happen?',
        'actor': 'Who performed the action described here?',
        'act': 'What action does the complainant say occurred?',
        'object': 'What person or item was affected?',
        'quantity': 'What is the exact number or amount, and what does it refer to?',
        'certainty': 'Was the complainant certain, estimating, or unsure?',
        'time': 'When did this happen, and was the time exact or approximate?',
        'place': 'Where exactly does the complainant say this happened?',
        'manner': 'How does the complainant say the action happened?',
        'tense': 'Did this already happen, is it happening now, or is it expected later?',
        'statement': 'What exactly did the complainant mean in this passage?',
        'service': 'Can the passage be processed again once the local models are available?',
        'length': 'Can you restate this passage concisely while keeping all material details?',
    },
    'hi': {
        'language': 'यह अंश किस भाषा में लिखा गया है?',
        'speaker': 'यह कथन किसने दिया?',
        'evidentiality': 'क्या शिकायतकर्ता ने यह स्वयं देखा या किसी ने बताया? किसने?',
        'polarity': 'क्या शिकायतकर्ता के अनुसार यह घटना हुई थी या नहीं?',
        'actor': 'यह काम किसने किया?',
        'act': 'शिकायतकर्ता के अनुसार क्या हुआ?',
        'object': 'किस व्यक्ति या वस्तु पर इसका असर पड़ा?',
        'quantity': 'सही संख्या या रकम क्या है, और वह किसकी है?',
        'certainty': 'क्या शिकायतकर्ता को यकीन है, या यह अंदाज़ा है?',
        'time': 'यह कब हुआ, और क्या समय निश्चित है या अनुमानित?',
        'place': 'शिकायतकर्ता के अनुसार यह कहाँ हुआ?',
        'manner': 'शिकायतकर्ता के अनुसार यह किस तरह हुआ?',
        'tense': 'क्या यह हो चुका है, अभी हो रहा है, या आगे होने की बात कही गई है?',
        'statement': 'इस अंश में शिकायतकर्ता का ठीक-ठीक क्या मतलब था?',
        'service': 'स्थानीय मॉडल उपलब्ध होने पर क्या इस अंश की फिर से जाँच की जा सकती है?',
        'length': 'क्या सभी ज़रूरी बातें रखते हुए इस अंश को कम शब्दों में बता सकते हैं?',
    },
    'gu': {
        'language': 'આ અંશ કઈ ભાષામાં લખાયો છે?',
        'speaker': 'આ નિવેદન કોણે આપ્યું?',
        'evidentiality': 'ફરિયાદીએ આ જાતે જોયું કે કોઈએ જણાવ્યું? કોણે?',
        'polarity': 'ફરિયાદી પ્રમાણે આ ઘટના બની હતી કે નહોતી બની?',
        'actor': 'આ કામ કોણે કર્યું?',
        'act': 'ફરિયાદી પ્રમાણે શું થયું?',
        'object': 'કઈ વ્યક્તિ કે વસ્તુ પર તેની અસર થઈ?',
        'quantity': 'ચોક્કસ સંખ્યા કે રકમ કેટલી છે અને તે શેની છે?',
        'certainty': 'ફરિયાદીને ખાતરી છે કે આ માત્ર અંદાજ છે?',
        'time': 'આ ક્યારે બન્યું, અને સમય ચોક્કસ છે કે અંદાજિત?',
        'place': 'ફરિયાદી પ્રમાણે આ ક્યાં બન્યું?',
        'manner': 'ફરિયાદી પ્રમાણે આ કેવી રીતે બન્યું?',
        'tense': 'શું આ બની ગયું છે, અત્યારે બની રહ્યું છે કે પછી બનવાની વાત છે?',
        'statement': 'આ અંશમાં ફરિયાદીનો ચોક્કસ અર્થ શું હતો?',
        'service': 'સ્થાનિક મોડલ ઉપલબ્ધ થાય ત્યારે આ અંશ ફરી ચકાસી શકાય?',
        'length': 'બધી જરૂરી વિગતો રાખીને આ અંશ ટૂંકામાં કહી શકો?',
    },
}

LANGUAGE_PROMPT = (
    'Classify the language of the quoted sentence. Use en for English, hi for Hindi, gu for Gujarati, '
    'mr for Marathi, ne for Nepali, bn for Bengali, or another listed code. '
    'Examples: "I saw it" => en; "मैंने उसे देखा" and "maine usko dekha" => hi; '
    '"મેં તેને જોયો" => gu; "मी त्याला पाहिले" => mr; "मैले उसलाई देखेँ" => ne. '
    'मैंने and को indicate Hindi; मैले and लाई indicate Nepali. Use mul only for distinct languages '
    'mixed in the same passage and und if uncertain. '
    'Use confidence 0.95 when clear or 0.5 when uncertain.'
)
# Police and legal vocabulary common in Gujarat FIRs and chargesheets. The models confused several of these
# in the real-document test (for example પંચો as "five", કલમ as "clause").
POLICE_TERMS = (
    'Police terms: ફરિયાદી/ફરીયાદી = complainant; આરોપી = accused; સાહેદ = witness; પંચ/પંચો = panch witnesses '
    '(independent witnesses, not the number five); પંચનામું = panchnama (spot record); મુદ્દામાલ = seized property; '
    'ગુનો = offence; ગુ.ર.નં. = crime register number; કલમ = section; મુજબ = under/as per; ઇ.પી.કો. = IPC; '
    'બી.એન.એસ. = BNS; પ્રોહી = Prohibition Act; એમ.વી. એક્ટ = Motor Vehicles Act; પો.સ્ટે. = police station; '
    'અ.હે.કો. = armed head constable; હે.કો. = head constable; પો.કો. = police constable; પો.સ.ઇ. = PSI '
    '(sub-inspector); પો.ઇ. = inspector; બ.નં. = buckle number; મો.નં. = mobile number; રજી.નં. = registration number; '
    'મો.સા. = motorcycle; પીધેલ/પિધેલ હાલત = in a drunken state (under the influence of alcohol); પરમીટ = liquor permit; ઇસમ = person; સદરી = the said (person); તા. = date before a date, taluka before a place; '
    'જી. = district; ગામ = village; ધરપકડ = arrest; જામીન = bail; ઇજા = injury; લારી = handcart or roadside stall (not a lorry or truck); ચાની લારી = tea stall; '
    'Hindi: शिकायतकर्ता = complainant; अभियुक्त/आरोपी = accused; गवाह = witness; धारा = section; थाना = police station. '
)
TRANSLATION_PROMPT = (
    'Translate only the source into faithful English. Return the same passage id. '
    'Keep each ⟦TAG1⟧-style token exactly as written, at each occurrence. Do not expand it. '
    'Never add a ⟦…⟧ token that is not in the source. '
    'Transliterate proper names. Preserve speaker, tense, roles, amounts, dates, negation, '
    'reported speech, manner, doubt and ambiguity. Translate quantities into Arabic digits where possible. '
    'Use any neighbor text only to resolve references already clear in the source. Never copy neighbor facts, '
    'interpret what the law says, add explanations or complete gaps. For an ambiguous expression keep it ambiguous. '
    'Translate every word into English; never return Gujarati or Hindi in Latin letters. '
    'Gujarati vocabulary examples: જોયા means saw, લઈ ગયા means took away, સાંભળ્યું means heard. '
    'Hindi vocabulary examples: देखा means saw, सुना means heard, ले गया means took away. '
    + POLICE_TERMS
)
REVIEW_PROMPT = (
    'You independently check a translation of one passage from an Indian police document into English. '
    'Compare meaning, not style or word order. Report an issue only for a material difference: a person, action, '
    'object, number, amount, date, time or place that is changed, missing or added; a lost or added negation; '
    'changed certainty; a change in who said, saw or heard what; swapped roles, meaning the actor and the person '
    'acted on exchanged places, or the complainant, accused, victim or witness confused with one another; '
    'a protected value attached to a different person than in the source; or source text left untranslated. '
    'Tokens like ⟦TAG1⟧ are placeholders for protected values; the glossary gives their meaning. '
    'For each issue give the slot and a short detail. Set faithful to true only when there are no issues. '
    + POLICE_TERMS
)
FRAME_PROMPT = (
    'Extract every atomic material statement from this one passage. Evidence must be an exact continuous '
    'quote from the input passage for each statement. Preserve all clauses, including who said or heard what. '
    'Include any leading ordering words in the quote, such as "Then", "After that" or "Before that". '
    'Keep only the evidence quote in the original language. ALL other text fields must be in English, '
    'even for Hindi or Gujarati evidence. Do not include original-script words or parenthetical glosses in slots. '
    'Use short plain English, without extra articles. Never guess a value. '
    'Use null for every slot that is not explicitly stated. Time is a stated date or time, never verb tense. '
    'Place is a stated location. Manner is an explicit description of how, such as by force. '
    'Certainty is null unless a word expressly signals certainty, approximation or doubt. '
    'Evidentiality is direct for firsthand perception or action (saw, देखा, જોયા), '
    'reported for a fact attributed to someone else (was told, बताया, કહ્યું), '
    'inferred for a conclusion drawn from other facts, or null if the basis is absent. '
    'Use I for the first-person speaker, the base verb for act, and digits for quantities. '
    'A self-introduction (name, age, occupation, address, "state as follows") is a statement too, with act be, '
    'live or work. '
    'In object leave out quantities already in the quantity field. Keep ⟦TAG1⟧-style tokens unchanged. '
    'Example for "I saw three bicycles": {"statements":[{"evidence":"I saw three bicycles",'
    '"speaker":"I","evidentiality":"direct","polarity":"affirmed","tense":"past","actor":"I","act":"see","object":"bicycles",'
    '"quantity":"3","certainty":null,"time":null,"place":null,"manner":null}],"ambiguous":false}. '
    'For Hindi "मैंने लाल गाड़ी देखी" or Gujarati "મેં લાલ ગાડી જોઈ", quote the original text in evidence. '
    'In both cases speaker and actor are I, evidentiality is direct, act is see, object is red car, '
    'tense is past and quantity is null. The Hindi दो and Gujarati બે are quantity "2". '
    'Mark ambiguous true for unresolved factual ambiguity or unreadable wording. A stated uncertainty alone is not ambiguity.'
)


# v8.3: one narrow question to the checker, asked of the SOURCE only, for acts between two people. The answer must
# quote the source; the quotes are compared with the English actor and target on anchors that rules can read (first
# person, party role), so a free-text judgement never decides. Comparing whole statements extracted from both sides
# failed on correct translations in the real-document test; this compares two short quotes per act.
ROLE_PROMPT = (
    'Read only the source passage. For each listed act, find who performed it and who or what it was done to, as '
    'the source says. Copy actor_quote and target_quote exactly from the source, as short as possible (the words '
    'naming the person, including a pronoun or a suffix-bearing word). Use null when the source does not say. Never '
    'translate, guess or use any other text. Return one answer per listed act, in order, with the act as given.'
)


def _compact(text):
    return regex.sub(r'\s+', ' ', text.strip())


def _key(value):
    if value is None:
        return ''
    value = unicodedata.normalize('NFKC', value).casefold().replace('’', "'")
    value = regex.sub(r'^(?:the|a|an)\s+', '', value.strip())
    return _compact(value.strip('.,;:!?'))


def _check(name, ok, detail, slot='statement', **evidence):
    return {'name': name, 'ok': ok, 'detail': detail, 'slot': slot, **evidence}


# v3: a small model sometimes closes its JSON string twice ("...the RC book.”}”,"); drop such a tail so it never reaches the
# checked English. A tail is removed only when it holds a brace or bracket, so a closing quotation mark is kept.
JSON_TAIL = regex.compile(r'''[\s”"',]*[}\]][\s”"'}\],]*$''')


def _tidy(english):
    return JSON_TAIL.sub('', english) if english else english


def _layer(record, layer, *checks):
    record['checks'].extend({'layer': layer, **check} for check in checks)
    return all(check['ok'] for check in checks)


# v7.2 repair loop. A failed check that the writer can fix (a dropped number, a lost negation reported by the
# checker, a placeholder that did not survive) becomes a typed defect; model A translates again with only those
# defects as feedback, and the WHOLE verifier stack runs again (no partial credit). At most REPAIR_ROUNDS per passage
# revision, then the officer is asked. Never repaired: language, length, service failures, the checker's own
# statement extraction (L3), and an officer's chosen English, which only the officer may change.
REPAIR_ROUNDS = 2
NOT_REPAIRABLE_SLOTS = {'language', 'length', 'service', 'transcription'}
REPAIRABLE_REVIEW_CHECKS = {'Independent review', 'Self-review (one model)', 'Cross-translation consistency',
                            'Placeholders restored', 'Source-English NLI', 'Role question'}


def typed_defects(checks):
    """Failed checks as typed defects: {check, slot, detail, plus any value lists the check recorded}."""
    defects = []
    for check in checks:
        if check.get('ok'):
            continue
        defect = {'check': check['name'], 'slot': check.get('slot', 'statement'), 'detail': str(check['detail'])[:300]}
        for key in ('missing', 'added', 'lost', 'expected', 'observed', 'source', 'leftover', 'issues'):
            if check.get(key):
                defect[key] = check[key][:8] if isinstance(check[key], list) else check[key]
        defects.append(defect)
    return defects


def repair_feedback(defects):
    """The writer's repair instruction: the defects only, never a free-form "try again"."""
    lines = [f'{n}. [{d["slot"]}] {d["check"]}: {d["detail"]}' + ''.join(
        f' {key}: {", ".join(map(str, d[key])) if isinstance(d[key], list) else d[key]}.'
        for key in ('missing', 'added', 'lost', 'source') if d.get(key)) + ''.join(
        f' The checker says ({issue.get("slot")}): {issue.get("detail")}.' for issue in d.get('issues') or []
        if isinstance(issue, dict)) for n, d in enumerate(defects, 1)]
    return ('A checker found these defects in your previous English. Fix each one against the source, and keep '
            'everything else as faithful as before: ' + ' '.join(lines))


def _repairable(checks, allowed_names=None):
    failed = [c for c in checks if not c.get('ok')]
    return bool(failed) and all(c.get('slot', 'statement') not in NOT_REPAIRABLE_SLOTS and
                                (allowed_names is None or c['name'] in allowed_names) for c in failed)


def passed_all_layers(result):
    if result.get('verdict') != 'pass' or not result.get('checked_english') or not result.get('attempts'):
        return False
    last = result['attempts'][-1]
    checks = last.get('checks', [])
    return last.get('verdict') == 'pass' and all(check.get('ok') for check in checks) and REQUIRED_LAYERS.issubset(
        {check.get('layer') for check in checks}
    )


CONTRADICTION_LIMIT = 0.8  # NLI contradiction probability that holds a passage
if LEARNED and LEARNED['contradiction_limit'] is not None:  # Phase 2: an applied, accepted threshold proposal
    CONTRADICTION_LIMIT = float(LEARNED['contradiction_limit'])


def _prompt_digest():
    from .prompts import registry_digest
    return registry_digest()


ENGLISH_SENTENCE = regex.compile(r'(?<=[.!?])\s+(?=\S)')


def cross_translation_check(models, first, second, limit=None):
    """L2 second opinion: NLI contradiction between two independent English versions, in both directions.

    Fails closed (Phase 1): if the NLI model is unavailable the check fails with slot 'service', and if the pair is
    too long it is compared sentence by sentence when both versions have the same number of sentences, otherwise it
    fails with slot 'length'. Before Phase 1 both cases passed silently ("the independent review above stands").
    Returns {ok, slot, detail, scores, method}."""
    limit = CONTRADICTION_LIMIT if limit is None else limit
    try:
        scores = models.entailment([(first, second), (second, first)])
        contradiction = min(score['contradiction'] for score in scores)
        ok = contradiction < limit
        return {'ok': ok, 'slot': 'statement', 'scores': scores, 'method': 'whole passage',
                'detail': 'The two independent English versions do not contradict each other.' if ok else
                          'The two independent English versions contradict each other.'}
    except NLIInputTooLong:
        pass
    except ModelError:
        return {'ok': False, 'slot': 'service', 'scores': [], 'method': 'unavailable',
                'detail': 'The NLI model was unavailable; the check did not run, so the passage is held.'}
    left, right = ENGLISH_SENTENCE.split(first.strip()), ENGLISH_SENTENCE.split(second.strip())
    if len(left) != len(right) or len(left) < 2:
        return {'ok': False, 'slot': 'length', 'scores': [], 'method': 'too long, sentences not aligned',
                'detail': 'Too long for the NLI model, and the two versions do not align sentence by sentence; held.'}
    pairs = [pair for a, b in zip(left, right) for pair in ((a, b), (b, a))]
    try:
        scores = models.entailment(pairs)
    except NLIInputTooLong:
        return {'ok': False, 'slot': 'length', 'scores': [], 'method': 'too long per sentence',
                'detail': 'A sentence pair is still too long for the NLI model; held.'}
    except ModelError:
        return {'ok': False, 'slot': 'service', 'scores': [], 'method': 'unavailable',
                'detail': 'The NLI model was unavailable; the check did not run, so the passage is held.'}
    worst = max(min(scores[i]['contradiction'], scores[i + 1]['contradiction']) for i in range(0, len(scores), 2))
    ok = worst < limit
    return {'ok': ok, 'slot': 'statement', 'scores': scores, 'method': 'sentence by sentence',
            'detail': 'Compared sentence by sentence: no aligned pair contradicts.' if ok else
                      'Compared sentence by sentence: an aligned pair contradicts.'}


TERMINAL_MARK = regex.compile(r'[.।॥!?:;,][”’"\']*$')  # a line ending like this is a sentence or a form label
QUOTE_FOLD = str.maketrans({'\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u2013': '-', '\u2014': '-'})


def _fold(text):
    """Case and quote-style folding that keeps every index, so quotes can be matched loosely but located exactly."""
    return ''.join(c.lower() if len(c.lower()) == 1 else c for c in text.translate(QUOTE_FOLD))


# Letter conventions of a written complaint: the address block, subject line, salutation and sign-off.
LETTER_OPEN = regex.compile(r'^(?:to\b|from\b|sub(?:ject)?\s*[:.-]|ref\s*[:.-]|respected\s+(?:sir|madam)|'
                            r'dear\s+(?:sir|madam)|sir\b|madam\b|the\s+(?:police\s+)?(?:inspector|officer|sho|'
                            r'station\s+house\s+officer|commissioner|superintendent)\b|સાહેબ|પ્રતિ|શ્રીમાન|'
                            r'सेवा\s+में|श्रीमान|महोदय)', regex.I)
LETTER_CLOSE = regex.compile(r'^(?:yours\s+(?:faithfully|sincerely|truly)|thank(?:ing)?\s+you|આપનો|આપની|भवदीय|'
                             r'प्रार्थी)', regex.I)


def _plain_title(line):
    return bool(line) and len(line.split()) <= 10 and not TERMINAL_MARK.search(line) and ':' not in line \
        and not regex.search(r'\p{N}', line)


def _heading_lines(text):
    """Leading title or letter-opening lines ('Bicycle complaint', 'To,', 'Subject: ...', 'Respected Sir,').

    They give a passage its context but state no fact, so they need no statement of their own. A 'Label: value'
    line (other than a subject line) and anything with digits is never exempt."""
    lines = text.strip().split('\n')
    heading = []
    for line in lines[:-1]:
        line = line.strip()
        if not line:
            continue
        letter = LETTER_OPEN.match(line) and len(line.split()) <= 14 and not regex.search(r'\p{N}', line)
        if not (letter or _plain_title(line)):
            break
        heading.append(line)
    return heading


def _closing_lines(text):
    """A trailing sign-off: 'Yours faithfully,' and at most two short name lines after it."""
    lines = [line.strip() for line in text.strip().split('\n')]
    for back in range(1, min(4, len(lines))):
        if LETTER_CLOSE.match(lines[-back]) and all(
                len(line.split()) <= 5 and not regex.search(r'\p{N}', line) and ':' not in line
                for line in lines[len(lines) - back + 1:]):
            return lines[len(lines) - back:]
    return []


CONNECTIVES = {'and', 'or', 'also', 'then', 'both', 'as', 'well', 'while', 'that', 'which', 'who', 'the', 'a', 'an',
               'અને', 'તથા', 'और', 'तथा'}


# Formulae that introduce a statement without stating anything ("I ... state as follows").
FORMULA = regex.compile(r'^(?:(?:do\s+)?(?:hereby\s+)?(?:state|declare|say|submit)s?\s+(?:as\s+follows|as\s+under|that)'
                        r'|as\s+follows|as\s+under)$')


def _body(text):
    """The text without its leading title lines, for comparing two translations of the same passage."""
    lines = text.strip().split('\n')
    skip = len(_heading_lines(text))
    kept = [line for line in lines if line.strip()]
    return '\n'.join(kept[skip:]) or text


def _locate(folded, quote):
    """Find a quote; if the model changed only punctuation or spacing (15 -> 1:5), match on letters and digits."""
    start = folded.find(quote)
    if start >= 0:
        return start, start + len(quote)
    keep = [i for i, c in enumerate(folded) if c.isalnum()]
    letters = ''.join(folded[i] for i in keep)
    target = ''.join(c for c in quote if c.isalnum())
    at = letters.find(target) if target else -1
    if at < 0:
        return None
    return keep[at], keep[at + len(target) - 1] + 1


FORM_LABEL = regex.compile(r'\s*(?:brief\s+(?:facts|details|description)(?:\s+of\s+the\s+(?:case|offence|incident))?|'
                           r'summary|short\s+(?:facts|details|description)|facts\s+in\s+brief|in\s+brief)\s*[:\-–]+',
                           regex.I)


def _coverage(text, frames):
    """Which parts of the English no quoted statement accounts for. Returns (ok, uncovered phrases)."""
    compact = _compact(text)
    folded = _fold(compact)
    covered = set()
    for statement in frames.statements:
        quote = _fold(_compact(statement.evidence)).strip(' .,;:!?')
        span = _locate(folded, quote) if quote else None
        if span is None:
            return False, ['(quoted wording not found in the text: "' + statement.evidence[:120] + '")']
        if not _key(statement.act) or _key(statement.polarity) not in ('affirmed', 'negated'):
            return False, ['(a statement has no action: "' + statement.evidence[:120] + '")']
        covered.update(range(*span))
    heading = len(_compact('\n'.join(_heading_lines(text))))
    covered.update(range(heading))
    # v6: the FIR form's label for the brief facts (ટુંકી વિગત :-) comes back as "Summary:" or "Brief facts:". A label
    # with its colon states nothing, so it needs no statement of its own.
    if label := FORM_LABEL.match(compact):
        covered.update(range(label.end()))
    closing = _closing_lines(text)
    if closing:
        covered.update(range(len(compact) - len(_compact('\n'.join(closing))), len(compact)))
    missing, phrase = [], []
    for index, char in enumerate(compact):
        if index not in covered and unicodedata.category(char)[0] in 'LMN':
            phrase.append(index)
        elif phrase and index in covered:
            missing.append(compact[phrase[0]:phrase[-1] + 1])
            phrase = []
    if phrase:
        missing.append(compact[phrase[0]:phrase[-1] + 1])
    # A bare connective left between two quoted statements ("... red helmet and the pillion ...") states nothing.
    missing = [m for m in missing if not set(regex.findall(r'\w+', _fold(m))) <= CONNECTIVES
               and not FORMULA.match(_fold(m).strip(' .,;:'))]
    return not missing, missing


def _grounded(text, frames):
    return _coverage(text, frames)[0]


ROMANIZED = regex.compile(r'\b(?:che|chhe|hatu|hati|hata|hoy|nathi|nahi|tatha|ane|thi|nu|ni|na|ne|ma|par|ke|jyare|'
                           r'hai|tha|thi|aur|ki|ka|ko|se|mein)\b', regex.I)


def _transliterated(text):
    """Romanized Gujarati/Hindi: many diacritic letters (ā, ī, ṇ) or common Indic function words in Latin script."""
    words = regex.findall(r'\p{L}+', text)
    if len(words) < 6:
        return False
    marked = sum(bool(regex.search(r'[āīūṛṇṅñśṣḍṭḥṁēō]', word, regex.I)) for word in words)
    function = len(ROMANIZED.findall(text))
    return marked / len(words) > 0.15 or function / len(words) > 0.2


PERSON_WORDS = regex.compile(r'\b(?:he|she|him|her|they|them|someone|man|men|woman|women|person|persons|people|boy|'
                             r'girl|son|daughter|wife|husband|neighbou?r|brother|sister|father|mother|friend|youth|'
                             r'officer|constable|driver|owner|victim|thief|thieves)\b', regex.I)


def _person_like(text):
    from .entities import english_names
    return bool(first_person(text, 'en') or party_roles(text, english=True) or PERSON_WORDS.search(text)
                or english_names('x ' + text))


def _role_conflict(quote, english, code):
    """Why a source quote and an English actor/target name different people, or None when they agree or the
    anchors cannot tell (a pronoun on either side decides nothing)."""
    src_first, eng_first = first_person(quote, code) > 0, first_person(english, 'en') > 0
    src_roles, eng_roles = party_roles(quote, code), party_roles(english, english=True)
    if src_roles and eng_roles and not src_roles & eng_roles:
        return f'{"/".join(sorted(src_roles))} versus {"/".join(sorted(eng_roles))}'
    if src_first != eng_first and ((src_first and eng_roles) or (eng_first and src_roles)):
        return 'first person versus ' + '/'.join(sorted(src_roles or eng_roles))
    return None


def _police_terms(code):
    """v7.9: the language pack's police glossary as request data, for languages other than Gujarati and Hindi (whose
    terms are in the prompt text). Added only when the pack has one, so Gujarati and Hindi requests are unchanged."""
    lang = language_registry.get(code)
    if code in language_registry.LEGACY or not lang or not lang.police_terms:
        return {}
    return {'police_terms': lang.police_terms}


def _script_language(spans):
    """Decide the language from the script when it is unambiguous; otherwise return None and ask model A."""
    counts = collections.Counter()
    for span in spans:
        if span['script'] not in ('Common', 'Other'):
            counts[span['script']] += span['end'] - span['start']
    total = sum(counts.values())
    if not total:
        return None
    if counts['Gujarati'] / total >= 0.6:
        return Language(language='gu', confidence=0.95)
    if counts['Latin'] / total >= 0.98:
        return Language(language='en', confidence=0.95)
    # v7.9: every other script that one accepted language owns (Tamil, Telugu, Kannada, Malayalam, Odia, Gurmukhi,
    # Ol Chiki, Meetei Mayek, Sinhala). Before v7.9 these always went to model A.
    script, count = max(counts.items(), key=lambda pair: pair[1])
    if script in language_registry.SCRIPT_LANGUAGE and count / total >= 0.6:
        return Language(language=language_registry.SCRIPT_LANGUAGE[script], confidence=0.95)
    return None  # Devanagari, Bengali and Arabic are shared by several languages; mixed text needs a model


def _structure(source, english, candidate_id, passage_id):
    expected = collections.Counter(TOKEN.findall(source))
    actual = collections.Counter(TOKEN.findall(english))
    candidate_text = TOKEN.sub('', english)
    input_length = max(1, len(TOKEN.sub('', source).strip()))
    ratio = len(candidate_text.strip()) / input_length
    return (
        _check('Passage ID and output', candidate_id == passage_id and bool(english.strip()),
               'The expected passage has a non-empty result.'),
        _check('English and length', not regex.search(r'[^\p{Script=Latin}\p{Common}\p{Inherited}]', candidate_text)
               and (input_length < 8 or 0.25 <= ratio <= 5),
               'The candidate uses English script and has a plausible length.', length_ratio=round(ratio, 2)),
        _check('Translated, not transliterated', not _transliterated(candidate_text),
               'The candidate is English rather than romanized Indic text.', 'statement'),
        _check('Protected values', expected == actual, 'Every protected value returns unchanged at each occurrence.',
               'quantity', expected=dict(expected), observed=dict(actual)),
    )


# ---------------------------------------------------------------- v3.1 protective rule checks (layer L1)
# These checks are deterministic and conservative. Each one fails only on a clear, explainable change, and names it, so
# an officer can settle the passage. They never pass a passage on their own: L2 and L3 still run.

ROLE_WORDS = {
    'complainant': ('complainant', 'informant', 'ફરિયાદી', 'ફરીયાદી', 'ફરિયાદ કરનાર', 'शिकायतकर्ता', 'शिकायतकर्त्ता',
                    'फरियादी', 'परिवादी'),
    'accused': ('accused', 'suspect', 'culprit', 'offender', 'defendant', 'આરોપી', 'આરોપિ', 'અરોપી', 'શંકાસ્પદ',
                'તહોમતદાર', 'आरोपी', 'आरोपित', 'अभियुक्त', 'संदिग्ध', 'मुलजिम', 'मुल्ज़िम'),
    'victim': ('victim', 'injured', 'ભોગ બનનાર', 'ભોગબનનાર', 'પીડિત', 'पीड़ित', 'पीडित'),
    'witness': ('witness', 'સાહેદ', 'સાક્ષી', 'गवाह', 'साक्षी'),
}


def _role_pattern(words):
    # Latin words end at a letter boundary; Indic words take case endings (આરોપીએ, आरोपी का), so only their start is bounded.
    parts = [regex.escape(word) + (r'(?!\p{L})' if word.isascii() else '') for word in words]
    return regex.compile(r'(?<![\p{L}\p{M}])(?:' + '|'.join(parts) + ')', regex.I)


ROLE_PATTERNS = {role: _role_pattern(words) for role, words in ROLE_WORDS.items()}
ACCUSED_SOURCE = regex.compile(r'(?<![\p{L}\p{M}])(?:accus|suspect|culprit|offender|defendant|thief|robber|આરોપ|અરોપ|શંકા|'
                               r'તહોમત|ગુનેગાર|ચોર|आरोप|अभियुक्त|संदिग्ध|शंका|मुलजिम|मुल्ज़िम|चोर)', regex.I)
ACCUSED_ENGLISH = regex.compile(r'\b(?:the|an?|this|that|said|alleged|unknown|named|both|other)\s+(?:accused|suspects?)(?!\p{L})',
                                regex.I)
SENTENCE_BREAK = regex.compile(r'[।!?\n]|\.\s+(?=[\p{Lu}])')
TOKEN_LIKE = regex.compile(r'\[\[?(?:ID|EMAIL|PHONE|VEHICLE|ACCOUNT|DOB|TERM)\d+\]?\]|<(?:ID|EMAIL|PHONE|VEHICLE|ACCOUNT|DOB|TERM)\d+>|'
                           r'\{(?:ID|EMAIL|PHONE|VEHICLE|ACCOUNT|DOB|TERM)\d+\}|'
                           r'(?<![\p{L}\p{N}])(?:ID|EMAIL|PHONE|VEHICLE|ACCOUNT|DOB|TERM)\d+(?![\p{L}\p{N}])')
CODE = regex.compile(r'(?<![\p{L}\p{N}])[A-Za-z0-9][A-Za-z0-9\-/]{4,}[A-Za-z0-9](?![\p{L}\p{N}])')


def role_hits(text):
    """Every role word in the text as (start, end, role), in reading order."""
    hits = [(match.start(), match.end(), role) for role, pattern in ROLE_PATTERNS.items()
            for match in pattern.finditer(text)]
    return sorted(hits)


def placeholder_problems(source, english):
    """Damage to the ⟦TAG⟧ placeholders that a plain count would not show: stray half-brackets, or a placeholder
    rewritten as [[PHONE1]], <PHONE1>, {PHONE1} or a bare PHONE1 that the source did not contain."""
    problems = []
    rest = TOKEN.sub('', english)
    if '⟦' in rest or '⟧' in rest:
        problems.append('a damaged placeholder bracket (⟦ or ⟧) is left in the English')
    unexpected = collections.Counter(TOKEN_LIKE.findall(rest)) - collections.Counter(TOKEN_LIKE.findall(TOKEN.sub('', source)))
    if unexpected:
        problems.append('a placeholder was rewritten as ' + ', '.join(f'"{text}"' for text in sorted(unexpected)))
    # A templated insertion such as [Complainant’s Name] is absent from the source.
    # Preserve redactions and bracketed annotations the writer actually supplied.
    brackets = regex.compile(r'\[[^\[\]\n]{1,90}\]')
    insertions = {part for part in brackets.findall(rest) if regex.search(
        r'\b(name|insert|placeholder|redacted|address|number|unknown)\b', part, regex.I)
    } - set(brackets.findall(source))
    if insertions:
        problems.append('the translation added bracketed wording absent from the source: ' + ', '.join(sorted(insertions)))
    return problems


def historical_translation_issue(source, result):
    """Check unmasked legacy English against the effective source before reuse."""
    english = result.get('checked_english')
    if not english or result.get('validator_version') == VALIDATOR_VERSION:
        return False
    return bool(placeholder_problems(source, english)) or registration_numbers(source) != registration_numbers(english)


def placeholder_roles(text):
    """For each placeholder occurrence, the role word it is attached to: the nearest one before it in the same
    clause (up to 60 characters, not crossing the previous placeholder), else the nearest one just after it.

    Returns {token: [role or None, ...]} in reading order. 'The accused's mobile ⟦PHONE1⟧' binds PHONE1 to accused."""
    hits = role_hits(text)
    occurrences = list(TOKEN.finditer(text))
    bound = {}
    for index, match in enumerate(occurrences):
        floor = occurrences[index - 1].end() if index else 0
        breaks = [m.end() for m in SENTENCE_BREAK.finditer(text, floor, match.start())]
        floor = max([floor, match.start() - 60, *breaks])
        before = [role for start, end, role in hits if start >= floor and end <= match.start()]
        ceiling = occurrences[index + 1].start() if index + 1 < len(occurrences) else len(text)
        stop = SENTENCE_BREAK.search(text, match.end(), min(ceiling, match.end() + 30))
        ceiling = min(ceiling, match.end() + 30, stop.start() if stop else len(text))
        after = [role for start, end, role in hits if start >= match.end() and end <= ceiling]
        role = before[-1] if before else after[0] if after else None
        bound.setdefault(match[0], []).append(role)
    return bound


def _identifier_codes(text):
    """Latin letter-and-digit codes such as PAN, IFSC or voter-ID numbers. Ordinals and plain words are not codes."""
    codes = []
    for match in CODE.finditer(TOKEN.sub(' ', text)):
        code = match[0]
        letters, digits = sum(c.isalpha() for c in code), sum(c.isdigit() for c in code)
        if letters >= 2 and digits >= 3 and not regex.fullmatch(r'\d+(?:st|nd|rd|th)(?:[/\-]\d+(?:st|nd|rd|th))*', code, regex.I):
            codes.append(regex.sub(r'[^A-Za-z0-9]', '', code).casefold())
    return collections.Counter(codes)


def protective_checks(source, english, context=None):
    """Checks that protect identifiers, placeholders, relationships and passage boundaries. Returns check records
    for layer L1; a check with ok=False names exactly what changed."""
    context = context or []
    checks = []

    original_plates = registration_numbers(source)
    translated_plates = registration_numbers(english)
    if original_plates or translated_plates:
        checks.append(_check('Vehicle registrations', original_plates == translated_plates,
                             'Compare normalized registrations with the source.', 'quantity',
                             source=sorted(original_plates), english=sorted(translated_plates)))

    problems = placeholder_problems(source, english)
    checks.append(_check('Placeholder integrity', not problems,
                         'Protected values keep their exact placeholder form.' if not problems else
                         'The English damaged a protected value: ' + '; '.join(problems) + '.', 'quantity',
                         problems=problems))

    expected, observed = placeholder_roles(source), placeholder_roles(english)
    swapped = []
    for token, source_roles in expected.items():
        wanted, found = {r for r in source_roles if r}, {r for r in observed.get(token, []) if r}
        if wanted and found and not wanted & found:
            swapped.append({'placeholder': token, 'source_role': sorted(wanted), 'english_role': sorted(found)})
    checks.append(_check('Placeholder relationships', not swapped,
                         'Each protected value stays attached to the same party.' if not swapped else
                         'A protected value moved to a different party: ' + '; '.join(
                             f'{s["placeholder"]} belongs to the {"/".join(s["source_role"])} in the source but the '
                             f'{"/".join(s["english_role"])} in the English' for s in swapped) + '.',
                         'actor', swapped=swapped))

    lost = _identifier_codes(source) - _identifier_codes(english)
    english_flat = regex.sub(r'[^A-Za-z0-9]', '', TOKEN.sub(' ', english)).casefold()
    lost = [code for code in lost if code not in english_flat]
    checks.append(_check('Identifier codes kept', not lost,
                         'Every letter-and-digit code in the source appears unchanged in the English.' if not lost else
                         'A code in the source was changed or dropped: ' + ', '.join(sorted(lost)) + '.',
                         'quantity', missing=sorted(lost)))

    # An accusation is never inferred: the English may name "the accused" or "a suspect" only where the source speaks of
    # an accused, a suspect, an allegation or a thief. The source side uses word stems (आरोप covers आरोपी and आरोप लगाया),
    # and the English side needs a determiner, so "I suspect" and "he accused me" are not mistaken for a named party.
    from .transliterate import for_checks  # v8.5: a romanised 'aaropee' names an accused too
    invented = (ACCUSED_ENGLISH.search(TOKEN.sub(' ', english))
                and not ACCUSED_SOURCE.search(TOKEN.sub(' ', source) + ' ' + for_checks(source)))
    checks.append(_check('Roles not invented', not invented,
                         'The English names no accused party that the source does not.' if not invented else
                         'The English calls someone accused or a suspect, but the source does not.', 'actor'))

    # Facts of a neighbouring passage must not leak into this one (the prompt allows neighbours only for references).
    neighbours = collections.Counter()
    neighbour_tokens = collections.Counter()
    for item in context:
        neighbours += digit_numbers(item.get('source', ''))
        neighbour_tokens += collections.Counter(TOKEN.findall(item.get('source', '')))
    added = digit_numbers(english) - digit_numbers(source)
    copied = sorted(number for number in added if number in neighbours and number not in digit_numbers(source))
    copied_tokens = sorted((collections.Counter(TOKEN.findall(english)) - collections.Counter(TOKEN.findall(source)))
                           .keys() & neighbour_tokens.keys())
    checks.append(_check('Neighbouring passage not copied', not copied and not copied_tokens,
                         'Nothing in the English comes only from a neighbouring passage.'
                         if not (copied or copied_tokens) else
                         'The English contains values found only in a neighbouring passage: '
                         + ', '.join(copied + copied_tokens) + '.', 'statement', copied=copied + copied_tokens))
    return checks


def _gujarati_hint(source):
    """Transliterate a masked romanised source, leaving the protected-value tokens untouched. (hint, round_trip_ok)."""
    pieces, tokens = TOKEN.split(source), TOKEN.findall(source)
    converted = [normalise.gujarati_from_roman(piece) for piece in pieces]
    out = converted[0][0] + ''.join(token + text for token, (text, _) in zip(tokens, converted[1:]))
    return out, all(ok for _, ok in converted)


def _queued_repair(result):
    """The repair state of a passage the checker sent back to the writer (stored result with verdict 'repair')."""
    if not result:
        return None
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    return result.get('repair') if result.get('verdict') == 'repair' and result.get('repair') else None


def _repair_step(number, stage, item):
    english = (item.get('translations') or {}).get('A')
    return {'round': number, 'stage': stage, 'defects': [d['check'] for d in item.get('repair_defects', [])],
            'slots': sorted({d['slot'] for d in item.get('repair_defects', [])}),
            'english_sha256': digest(english) if english else None}


class Validator:
    def __init__(self, models, exemplar_set=False):
        self.models = models
        # v7.8: the applied exemplar set (spandan/exemplars.json), or a candidate set for the benchmark; None = none.
        self.exemplars = exemplar_memory.active() if exemplar_set is False else exemplar_set

    def run(self, passage, masker, context, officer_language):
        """Phase A (model A, the writer): language, translation, then the rule checks L0 and L1.

        A passage that clears phase A gets verdict 'review' and waits for review() (model B, the checker)."""
        original = passage['effective_source']
        source = masker.mask(original)
        record = {
            'validator_version': VALIDATOR_VERSION, 'rules_version': RULES_VERSION,
            'prompt_version': PROMPT_VERSION, 'prompt_digest': _prompt_digest(), 'evidence': {'passage': passage['id'],
                'start': passage['start'], 'end': passage['end'], 'page': passage['page'],
                **({'source_method': 'officer_checked_transcription', 'offset_basis': 'ocr_draft'}
                   if passage.get('ocr') else {}),
                'source_hash': digest(original), 'document_hash': passage['document_hash'],
                'masked_hash': digest(source), 'context_ids': [item['id'] for item in context]},
            'masked_source': source, 'context': context,
            'glossary': {token: masker.glossary[token] for token in TOKEN.findall(source) if token in masker.glossary},
            'vault': {token: masker.vault[token] for token in TOKEN.findall(source)
                                               if token in masker.vault},
            'script_spans': script_spans(original), 'language': None, 'attempts': [],
        }
        prior = passage.get('repair_state') or _queued_repair(passage.get('result'))
        repair = {'rounds': prior['rounds'], 'history': list(prior['history'])} if prior else None
        started = time.monotonic()
        feedback = repair_feedback(prior['defects']) if prior else None
        for attempt in range(1, 3):
            item = {'number': attempt, 'checks': [], 'calls': [], 'translations': {}, 'frames': {}}
            record['attempts'].append(item)
            rounds = repair['rounds'] if repair else 0
            try:
                verdict, slot, reason = self._write(passage, source, context, item, record, feedback, masker,
                                                    can_repair=attempt == 1 and rounds < REPAIR_ROUNDS)
            except ModelOutputLimit:
                verdict, slot, reason = 'clarify', 'length', 'The model could not finish the passage at a safe sentence boundary.'
                _layer(item, 'Runtime', _check('Translation length', False, reason, slot))
            except ModelError as error:
                verdict, slot, reason = 'retry', 'service', str(error)
                _layer(item, 'Runtime', _check('Local inference', False, reason, slot))
            if verdict == 'retry' and attempt == 2:
                verdict = 'clarify'
            item.update(verdict=verdict, reason=reason)
            if verdict != 'retry':
                break
            if item.get('repair_defects'):
                repair = repair or {'rounds': 0, 'history': []}
                repair['rounds'] += 1
                repair['history'].append(_repair_step(repair['rounds'], 'rules', item))
            feedback = reason
        if repair:
            record['repair'] = {**repair, 'defects': []}
        record.update(verdict=verdict, reason=reason, slot=slot,
                      machine_ms=round(1000 * (time.monotonic() - started)),
                      question=QUESTIONS[officer_language][slot] if verdict == 'clarify' else None)
        if verdict == 'review':
            record['officer_language'] = officer_language
        record['decision'] = decisions.translation(record)  # v7.1: record only, no verdict changes
        return record

    def check(self, passage, masker, context, officer_language):
        """Run one passage through both phases, including any repair rounds the checker asks for."""
        record = self.run(passage, masker, context, officer_language)
        self.review([record])
        while record['verdict'] == 'repair':
            record = self.run({**passage, 'repair_state': record['repair']}, masker, context, officer_language)
            self.review([record])
        return record

    def review(self, records):
        """Phase B (model B, the checker): L3 source comparison and L2 independent review.

        Called once for a whole batch so an 8 GB GPU loads model B once rather than once per passage."""
        inventory, languages = None, {}
        for record in records:
            if record['verdict'] != 'review':
                continue
            inventory = inventory or self.models.inventory()
            item = record['attempts'][-1]
            started = time.monotonic()
            try:
                failure = (self._officer_choice_failure(record, item)
                           if item.get('translation_method') == 'officer_choice' else None)
                if failure:
                    verdict, slot, reason = 'clarify', failure['slot'], f'{failure["name"]}: {failure["detail"]}'
                else:
                    verdict, slot, reason = self._check(record, item, inventory)
            except ModelError as error:
                _layer(item, 'Runtime', _check('Local inference', False, str(error), 'service'))
                verdict, slot, reason = 'clarify', 'service', str(error)
            item.update(verdict=verdict, reason=reason)
            officer_language = record.pop('officer_language', 'en')
            languages[id(record)] = officer_language
            record.update(verdict=verdict, slot=slot, reason=reason,
                          machine_ms=record['machine_ms'] + round(1000 * (time.monotonic() - started)),
                          question=QUESTIONS[officer_language][slot] if verdict == 'clarify' else None)
            if verdict == 'pass':
                restore = {**record['vault'], **record['glossary']}
                restored = TOKEN.sub(lambda m: restore.get(m[0], m[0]), item['translations']['A'])
                # Round trip: every protected value goes back in, and no placeholder text reaches the handoff.
                leftover = TOKEN.findall(restored) + [c for c in ('⟦', '⟧') if c in restored]
                missing = [value for token, value in record['vault'].items()
                           if token in item['translations']['A'] and value not in restored]
                if not _layer(item, 'L1', _check('Placeholders restored', not leftover and not missing,
                                                 'Every protected value was restored exactly once into the checked English.'
                                                 if not (leftover or missing) else
                                                 'A protected value could not be restored into the checked English.',
                                                 'quantity', leftover=leftover, missing=missing)):
                    reason = 'Placeholders restored: a protected value could not be restored into the English.'
                    item.update(verdict='clarify', reason=reason)
                    record.update(verdict='clarify', slot='quantity', reason=reason,
                                  question=QUESTIONS[officer_language]['quantity'])
                    continue
                record['checked_english'] = restored
        for record in records:
            self._schedule_repair(record)
            record['decision'] = decisions.translation(record)
            if record['verdict'] == 'pass' and record['decision']['decision'] == 'ask':
                # v7.5: every rule passed, but the calibrated confidence is below the certified threshold.
                record.pop('checked_english', None)
                # v7.5: below the certified threshold; v7.9: or a language without reviewed rule words.
                reason = record['decision'].get('reason') or (
                    f"Calibrated confidence {record['decision']['p_ok']} is below the certified threshold "
                    f"{record['decision']['threshold']}.")
                record.update(verdict='clarify', slot='statement', reason=reason,
                              question=QUESTIONS[languages.get(id(record), 'en')]['statement'])
                record['attempts'][-1].update(verdict='clarify', reason=reason)
                record['decision'] = decisions.translation(record)
        return records

    @staticmethod
    def _schedule_repair(record):
        """v7.2: a checker failure the writer can fix goes back to model A (verdict 'repair') instead of the officer."""
        if record['verdict'] != 'clarify' or not record.get('attempts'):
            return
        item = record['attempts'][-1]
        rounds = (record.get('repair') or {}).get('rounds', 0)
        if (rounds >= REPAIR_ROUNDS or item.get('translation_method') in (None, 'officer_choice')
                or item['translation_method'].startswith('English source')
                or not _repairable(item['checks'], REPAIRABLE_REVIEW_CHECKS)):
            return
        defects = typed_defects(item['checks'])
        history = list((record.get('repair') or {}).get('history', []))
        history.append(_repair_step(rounds + 1, 'checker', {**item, 'repair_defects': defects}))
        record['repair'] = {'rounds': rounds + 1, 'history': history, 'defects': defects}
        record.pop('checked_english', None)
        record.update(verdict='repair', question=None,
                      reason=f'Repair round {rounds + 1}: the translation goes back to the writer with '
                             f'{len(defects)} typed defect(s), then every check runs again.')
        item.update(verdict='repair', reason=record['reason'])

    @staticmethod
    def _officer_choice_failure(record, item):
        source, english = record['masked_source'], item['translations']['A']
        # Store.review attaches the chosen English to the passage identified by this record.
        passage_id = record['evidence']['passage']
        structure = [{**check, 'name': f'Officer choice · {check["name"]}'}
                     for check in _structure(source, english, passage_id, passage_id)]
        if not _layer(item, 'L0', *structure):
            return next(check for check in structure if not check['ok'])

        # Numbers stay strict. The officer can confirm a disputed marker, and the independent review still
        # checks its meaning.
        anchors = [{**check, 'name': f'Officer choice · {check["name"]}',
                    **({'ok': True, 'officer_confirmed': True,
                        'detail': check['detail'] + ' Held by the word rule; confirmed by the officer.'}
                       if check['name'] == 'Meaning markers' and not check['ok'] else {})}
                   for check in check_anchors(source, english, (record.get('language') or {}).get('language'))]
        # The officer's chosen English gets the same protections as a model translation: a confirmed word-rule marker
        # does not excuse a damaged placeholder, a moved party, a changed code or a copied neighbour value.
        anchors += [{**check, 'name': f'Officer choice · {check["name"]}'}
                    for check in protective_checks(source, english, record.get('context'))]
        _layer(item, 'L1', *anchors)
        return next((check for check in anchors if not check['ok']), None)

    def _check(self, record, item, inventory):
        def chat(model, role, instruction, data, schema, budget=700):
            return self.models.chat(self.models.b, role, instruction, data, schema, item['calls'], inventory, budget)

        source, english = record['masked_source'], item['translations']['A']
        code = record['language']['language']
        glossary = record['glossary']
        # L3: model B breaks the checked English into statements, each tied to an exact quote. The claims stage
        # uses these statements. (Comparing statements extracted separately from Gujarati and English, slot by
        # slot, failed on correct translations in the real-document test; L2 judges source fidelity instead.)
        missing = None
        for frame_attempt in range(2):  # one retry if the statements miss part of the text
            # v2: the retry names the words the first answer missed. In v1 the retry repeated the identical request,
            # and at temperature 0 with a fixed seed that returns the identical answer: a second slow call for nothing.
            english_frames = self._frames(chat, 'A', english, 'en', glossary, item, missing)
            covered, missing = _coverage(english, english_frames)
            if covered or frame_attempt:
                break
        if not _layer(item, 'L3', _check('English statement coverage', covered,
                                         'Every part of the English is covered by an exactly quoted statement.',
                                         uncovered=missing)):
            return 'clarify', 'statement', ('The checker could not match this wording to any statement: '
                                            + '; '.join('"' + phrase + '"' for phrase in missing[:3])
                                            + '. Rewrite it as a full sentence, or remove it if it is not part of '
                                              'the complaint (for example a title).')
        if not _layer(item, 'L3', _check('Factual ambiguity', not english_frames.ambiguous,
                                         'The checker found no unresolved ambiguity.')):
            return 'clarify', 'statement', ('The checker found this passage ambiguous. Confirm with the person what '
                                            'happened and record it in plain words, or leave it open.')

        if code == 'en':
            _layer(item, 'L2', _check('Independent review', True, 'English source is carried through unchanged.'))
            return 'pass', 'statement', 'Every required layer passed.'
        single = single_model(self.models)
        language = language_registry.name(code)
        self._mt_candidate(record, item, source, english, code)
        # With one model the review is a self-review: weaker, so the check name says so.
        reviewer = 'Self-review (one model)' if single else 'Independent review'
        result = chat(None, 'Independent review', REVIEW_PROMPT,
                      {'language': language, 'source': source, 'english': english, 'glossary': glossary,
                       **_police_terms(code)}, Review, 500)
        issues = [issue.model_dump() for issue in result.issues]
        ok = result.faithful and not issues
        slot = issues[0]['slot'] if issues else 'statement'
        _layer(item, 'L2', _check(reviewer, ok,
                                  ('Model B, from a different model family, found the English faithful.' if not single
                                   else 'The single configured model re-read the source and found the English faithful.')
                                  if ok else 'The reviewer found a material difference from the source.', slot,
                                  issues=issues))
        if not ok:
            return 'clarify', slot, 'Independent review: ' + (issues[0]['detail'] if issues else 'the English is not faithful.')
        held = self._source_english_check(item, source, english)
        if held:
            return held
        held = self._role_question(chat, item, source, english_frames, code)
        if held:
            return held
        if single:
            return 'pass', 'statement', 'Every required layer passed.'
        # Second opinion that does not rest on one yes/no judgement: model B writes its own English and the NLI model
        # looks for a contradiction between the two versions in either direction (swapped roles, flipped meaning).
        # Only contradiction counts, so a correct paraphrase is not held.
        alternative = chat(None, 'Translation B', TRANSLATION_PROMPT,
                           {'id': record['evidence']['passage'], 'source': source, 'language': language,
                            'language_code': code, 'retry_feedback': None}, Translation, 900)
        item['translations']['B'] = _tidy(alternative.english)
        first, second = _body(english), _body(alternative.english)
        outcome = cross_translation_check(self.models, first, second)
        if not _layer(item, 'L2', _check('Cross-translation consistency', outcome['ok'], outcome['detail'],
                                         outcome['slot'], scores=outcome['scores'], method=outcome['method'])):
            if outcome['slot'] == 'service':
                return 'clarify', 'service', ('The NLI check could not run, so the two translations were not compared. '
                                              'Recheck this passage once the local NLI model is available.')
            if outcome['slot'] == 'length':
                return 'clarify', 'length', ('This passage is too long for the NLI model to compare the two '
                                             'translations sentence by sentence. Split or restate it.')
            return 'clarify', 'statement', ('The two models translated this passage with different meanings. Compare '
                                            '"' + english[:200] + '" with "' + alternative.english[:200] + '" and '
                                            'record what the person actually said.')
        return 'pass', 'statement', 'Every required layer passed.'

    @staticmethod
    def _role_question(chat, item, source, english_frames, code):
        """v8.3: for acts between two people, model B names actor and target from the source (exact quotes); a
        quote whose first person or party role contradicts the English holds the passage. Returns a hold or None."""
        if os.environ.get('SPANDAN_ROLE_QUESTION', '1') == '0':
            return None
        statements = [s for s in english_frames.statements
                      if s.actor and s.object and _person_like(s.actor) and _person_like(s.object)][:5]
        if not statements:
            return None
        result = chat(None, 'Role question', ROLE_PROMPT,
                      {'source': source, 'acts': [s.act for s in statements]}, RoleAnswers, 400)
        plain = _compact(unicodedata.normalize('NFC', source)).casefold()
        conflicts, compared = [], 0
        for statement, answer in zip(statements, result.answers):
            for side, english_side, quote in (('actor', statement.actor, answer.actor_quote),
                                              ('target', statement.object, answer.target_quote)):
                if not quote or _compact(unicodedata.normalize('NFC', quote)).casefold() not in plain:
                    continue  # not a quote from the source: not used, either way
                compared += 1
                why = _role_conflict(quote, english_side, code)
                if why:
                    conflicts.append(f'{statement.act}: the source names "{quote}" as the {side}, '
                                     f'the English "{english_side}" ({why})')
        ok = not conflicts
        detail = (f'The {compared} actor/target quote(s) from the source agree with the English.' if ok
                  else 'The source and the English disagree on who did what: ' + '; '.join(conflicts[:3]) + '.')
        if _layer(item, 'L2', _check('Role question', ok, detail, 'actor', acts=len(statements), compared=compared,
                                     answers=[a.model_dump() for a in result.answers])):
            return None
        return 'clarify', 'actor', 'Role question: ' + detail

    def _source_english_check(self, item, source, english):
        """v7.7: with the optional cross-lingual NLI model installed, the original passage must not contradict the
        English (either direction). Fails closed when the model cannot run. Returns a hold, or None."""
        xnli = getattr(self.models, 'xnli', None)
        if xnli is None:
            return None
        try:
            scores = xnli.entailment([(source, english), (english, source)])
            worst = max(score['contradiction'] for score in scores)
            ok, slot, detail = worst < CONTRADICTION_LIMIT, 'statement', (
                f'The original and the English do not contradict each other (worst {worst:.2f}).' if worst <
                CONTRADICTION_LIMIT else f'The original and the English contradict each other ({worst:.2f}).')
        except NLIInputTooLong:
            scores, ok, slot, detail = [], False, 'length', 'The passage is too long for the source-English NLI check.'
        except ModelError as error:
            scores, ok, slot, detail = [], False, 'service', f'The source-English NLI check could not run: {error}'
        if _layer(item, 'L2', _check('Source-English NLI', ok, detail, slot, scores=scores)):
            return None
        return 'clarify', slot, 'Source-English NLI: ' + detail

    def _mt_candidate(self, record, item, source, english, code):
        """v7.7: the optional dedicated translation model writes a reference English (C). It is shown to the
        officer and its agreement with model A is a calibration signal; it never passes or holds a passage."""
        mt = getattr(self.models, 'mt', None)
        if mt is None:
            return
        try:
            candidate = _tidy(mt.translate(source, code))
            agreement = self.models.entailment([(english, candidate), (candidate, english)])
            item['mt'] = {'english': candidate, 'contradiction': round(min(s['contradiction'] for s in agreement), 4)}
        except (ModelError, NLIInputTooLong) as error:
            item['mt'] = {'error': str(error)[:200]}

    def _write(self, passage, source, context, item, record, feedback, masker, can_repair=False):
        if len(passage['effective_source']) > MAX_PASSAGE:
            return 'clarify', 'length', 'The passage exceeds the supported verification window.'
        if TOKEN.search(passage['effective_source']):
            return 'clarify', 'statement', 'The original contains a reserved placeholder pattern.'
        models = self.models.inventory()
        trace = item['calls']

        # v7.4: romanised Gujarati/Hindi is Latin script but not English; before v7 it was carried through untranslated.
        romanised = None if passage['language_override'] else normalise.romanised_language(TOKEN.sub(' ', source))
        if passage['language_override']:
            language = Language(language=passage['language_override'], confidence=1.0)
        elif romanised and romanised != 'mul':
            language = Language(language=romanised, confidence=0.9)
        else:
            language = (None if romanised else _script_language(record['script_spans'])) or self.models.chat(
                self.models.a, 'Language identification', LANGUAGE_PROMPT,
                {'passage': source, 'scripts': sorted({span['script'] for span in record['script_spans']
                                                       if span['script'] != 'Common'})}, Language, trace, models, 100)
        record['language'] = {**language.model_dump(), 'confirmed': bool(passage['language_override']),
                              **({'romanised': True, 'method': normalise.NORMALISE_VERSION} if romanised else {}),
                              'coverage': language_registry.coverage(language.language)}  # v7.9
        valid_language = language.language in LANGUAGES and language.confidence >= LANGUAGE_MINIMUM
        if language.language == 'en' and regex.search(r'[^\p{Script=Latin}\p{Common}\p{Inherited}]', TOKEN.sub('', source)):
            valid_language = False
        if not _layer(item, 'Intake', _check('Source language', valid_language,
                                             'The language is identified with sufficient confidence.', 'language')):
            return 'clarify', 'language', 'The source language needs confirmation.'

        if language.language == 'en':
            translation = Translation(id=passage['id'], english=source)
            item['translation_method'] = 'English source carried through verbatim'
        else:
            # Verify model IDs as well as names so a local alias cannot impersonate independence.
            if not models_available(self.models, models):
                raise ModelError('The configured local models are unavailable, or model B duplicates model A.')
            label = language_registry.name(language.language)  # v7.9: a name for every language, not only gu/hi/mr
            data = {'id': passage['id'], 'source': source, 'language': label,
                    'language_code': language.language, 'retry_feedback': feedback, **_police_terms(language.language)}
            chosen = exemplar_memory.select(self.exemplars, source, language.language)
            if chosen:  # v7.8: de-identified, officer-corrected examples; added only when an exemplar set is applied
                data['examples'] = [{'source': e['source'], 'english': e['english']} for e in chosen]
                item['exemplars'] = {'set': self.exemplars['digest'][:16], 'ids': [e['id'] for e in chosen]}
            if romanised:  # v7.4: say so; added only for romanised sources, so other cached requests are unchanged
                data['source_form'] = f'{label} written in Latin letters (romanised), not English'
                if language.language == 'gu' and normalise.transliteration_enabled():
                    hint, ok = _gujarati_hint(source)
                    if ok:
                        data['gujarati_script_hint'] = hint
                        item['transliteration_hint'] = True
            try:
                translation = self.models.chat(self.models.a, 'Translation A', TRANSLATION_PROMPT, data,
                                               Translation, trace, models, 900)
                item['translation_method'] = 'Model A'
            except ModelOutputLimit:
                original = passage['effective_source']
                boundaries = [m.end() for m in regex.finditer(r'(?<=[।!?])\s+', original)
                              if 30 <= m.end() <= len(original) - 30]
                if not boundaries:
                    raise
                split = min(boundaries, key=lambda offset: abs(offset - len(original) / 2))
                parts = [masker.mask(original[:split]), masker.mask(original[split:])]
                if ''.join(parts) != source:
                    raise
                translated = [self.models.chat(self.models.a, 'Translation A', TRANSLATION_PROMPT,
                                               {**data, 'source': part}, Translation, trace, models, 900)
                              for part in parts]
                if any(part.id != passage['id'] for part in translated):
                    return 'clarify', 'statement', 'A translation part could not be matched to the original passage.'
                translation = Translation(id=passage['id'], english=' '.join(part.english for part in translated))
                item['translation_method'] = 'Model A with sentence split after output limit'
                item['effective_source_spans'] = [[0, split], [split, len(original)]]

        folded, changed = normalise.fold_homoglyphs(translation.english)
        if changed:  # v7.4: look-alike Cyrillic/Greek letters would blind the spelling-based rules below
            translation = Translation(id=translation.id, english=folded)
            _layer(item, 'L0', _check('Look-alike characters folded', True,
                                      f'{changed} Cyrillic or Greek look-alike letter(s) were replaced by Latin ones '
                                      'before the rule checks.', folded=changed))
        item['translations'] = {'A': _tidy(translation.english)}
        if item['translations']['A'] != translation.english:
            # Phase 1: the repair is recorded, not silent. It removes only a stray JSON tail (see JSON_TAIL).
            _layer(item, 'L0', _check('Normaliser repair', True, 'A stray JSON tail was removed from the model output.',
                                      removed=translation.english[len(item['translations']['A']):][:80]))
        l0 = [_check(f'Path A · {check["name"]}', check['ok'], check['detail'], check['slot'],
                     **{k: v for k, v in check.items() if k not in ('name', 'ok', 'detail', 'slot')})
              for check in _structure(source, translation.english, translation.id, passage['id'])]
        if not _layer(item, 'L0', *l0):
            failure = next(check for check in l0 if not check['ok'])
            return 'retry', failure['slot'], f'{failure["name"]}: {failure["detail"]}'

        l1 = [{**check, 'name': f'Path A · {check["name"]}'}
              for check in (*check_anchors(source, translation.english, language.language),
                            *protective_checks(source, translation.english, context))]
        if not _layer(item, 'L1', *l1):
            failure = next(check for check in l1 if not check['ok'])
            if language.language != 'en' and can_repair and _repairable(l1):
                # v7.2: every rule failure is a typed defect for the writer (before v7 only vehicle registrations
                # and placeholder integrity were retried); the whole stack runs again on the repaired English.
                defects = typed_defects(l1)
                item['repair_defects'] = defects
                hints = [repair_feedback(defects)]
                plates = next((c for c in l1 if not c['ok'] and c['name'] == 'Path A · Vehicle registrations'), None)
                if plates and plates.get('source'):
                    hints.append('Copy these exact registrations: ' + ', '.join(plates['source']) + '.')
                return 'retry', failure['slot'], ' '.join(hints)
            return 'clarify', failure['slot'], f'{failure["name"]}: {failure["detail"]}'
        return 'review', 'statement', 'Waiting for the independent check.'

    @staticmethod
    def _frames(chat, label, text, language, glossary, item, missed=None):
        language_name = language_registry.name(language)
        data = {'passage': text, 'language': language_name,
                'glossary': {t: glossary[t] for t in TOKEN.findall(text) if t in glossary}}
        if missed:
            data['previous_attempt_missed'] = [phrase[:200] for phrase in missed[:5]]
            data['instruction'] = ('Your previous answer left these words without a statement. Include statements '
                                   'whose evidence quotes cover them exactly.')
        frames = chat(None, f'Frame {label}', FRAME_PROMPT, data, Frames, 2600)  # a 750-character form can hold 15+ short statements
        item['frames'][label] = frames.model_dump()
        return frames
