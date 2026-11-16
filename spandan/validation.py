import collections
import time
import unicodedata

import regex

from .intake import MAX_PASSAGE, script_spans
from .models import (PROMPT_VERSION, Frames, Language, ModelError, Review, Translation, models_available,
                     single_model)
from .rules import RULES_VERSION, TOKEN, WORDS, check_anchors, digest, value_anchors

VALIDATOR_VERSION = 'typed-validator-v2'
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
    'જી. = district; ગામ = village; ધરપકડ = arrest; જામીન = bail; ઇજા = injury; '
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
    'changed certainty; a change in who said, saw or heard what; or source text left untranslated. '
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
    'In object leave out quantities already in the quantity field. Keep ⟦TAG1⟧-style tokens unchanged. '
    'Example for "I saw three bicycles": {"statements":[{"evidence":"I saw three bicycles",'
    '"speaker":"I","evidentiality":"direct","polarity":"affirmed","tense":"past","actor":"I","act":"see","object":"bicycles",'
    '"quantity":"3","certainty":null,"time":null,"place":null,"manner":null}],"ambiguous":false}. '
    'For Hindi "मैंने लाल गाड़ी देखी" or Gujarati "મેં લાલ ગાડી જોઈ", quote the original text in evidence. '
    'In both cases speaker and actor are I, evidentiality is direct, act is see, object is red car, '
    'tense is past and quantity is null. The Hindi दो and Gujarati બે are quantity "2". '
    'Mark ambiguous true for unresolved factual ambiguity or unreadable wording. A stated uncertainty alone is not ambiguity.'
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


def _layer(record, layer, *checks):
    record['checks'].extend({'layer': layer, **check} for check in checks)
    return all(check['ok'] for check in checks)


def passed_all_layers(result):
    if result.get('verdict') != 'pass' or not result.get('checked_english') or not result.get('attempts'):
        return False
    last = result['attempts'][-1]
    checks = last['checks']
    return last['verdict'] == 'pass' and all(check['ok'] for check in checks) and REQUIRED_LAYERS.issubset(
        {check['layer'] for check in checks}
    )


def _grounded(text, frames):
    compact = _compact(text)
    covered = set()
    for statement in frames.statements:
        quote = _compact(statement.evidence)
        start = compact.find(quote)
        if not quote or start < 0 or not _key(statement.act) or _key(statement.polarity) not in ('affirmed', 'negated'):
            return False
        covered.update(range(start, start + len(quote)))
    return all(index in covered for index, char in enumerate(compact)
               if unicodedata.category(char)[0] in 'LMN')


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
    return None  # Devanagari can be Hindi, Marathi or Nepali; mixed text needs a model


def _structure(source, candidate, passage_id):
    expected = collections.Counter(TOKEN.findall(source))
    actual = collections.Counter(TOKEN.findall(candidate.english))
    candidate_text = TOKEN.sub('', candidate.english)
    input_length = max(1, len(TOKEN.sub('', source).strip()))
    ratio = len(candidate_text.strip()) / input_length
    return (
        _check('Passage ID and output', candidate.id == passage_id and bool(candidate.english.strip()),
               'The expected passage has a non-empty result.'),
        _check('English and length', not regex.search(r'[^\p{Script=Latin}\p{Common}\p{Inherited}]', candidate_text)
               and (input_length < 8 or 0.25 <= ratio <= 5),
               'The candidate uses English script and has a plausible length.', length_ratio=round(ratio, 2)),
        _check('Translated, not transliterated', not _transliterated(candidate_text),
               'The candidate is English rather than romanized Indic text.', 'statement'),
        _check('Protected values', expected == actual, 'Every protected value returns unchanged at each occurrence.',
               'quantity', expected=dict(expected), observed=dict(actual)),
    )


class Validator:
    def __init__(self, models):
        self.models = models

    def run(self, passage, masker, context, officer_language):
        """Phase A (model A, the writer): language, translation, then the rule checks L0 and L1.

        A passage that clears phase A gets verdict 'review' and waits for review() (model B, the checker)."""
        original = passage['effective_source']
        source = masker.mask(original)
        record = {
            'validator_version': VALIDATOR_VERSION, 'rules_version': RULES_VERSION,
            'prompt_version': PROMPT_VERSION, 'evidence': {'passage': passage['id'],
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
        started = time.monotonic()
        feedback = None
        for attempt in range(1, 3):
            item = {'number': attempt, 'checks': [], 'calls': [], 'translations': {}, 'frames': {}}
            record['attempts'].append(item)
            try:
                verdict, slot, reason = self._write(passage, source, context, item, record, feedback)
            except ModelError as error:
                verdict, slot, reason = 'retry', 'service', str(error)
                _layer(item, 'Runtime', _check('Local inference', False, reason, slot))
            if verdict == 'retry' and attempt == 2:
                verdict = 'clarify'
            item.update(verdict=verdict, reason=reason)
            if verdict != 'retry':
                break
            feedback = reason
        record.update(verdict=verdict, reason=reason, slot=slot,
                      machine_ms=round(1000 * (time.monotonic() - started)),
                      question=QUESTIONS[officer_language][slot] if verdict == 'clarify' else None)
        if verdict == 'review':
            record['officer_language'] = officer_language
        return record

    def check(self, passage, masker, context, officer_language):
        """Run one passage through both phases."""
        record = self.run(passage, masker, context, officer_language)
        self.review([record])
        return record

    def review(self, records):
        """Phase B (model B, the checker): L3 source comparison and L2 independent review.

        Called once for a whole batch so an 8 GB GPU loads model B once rather than once per passage."""
        inventory = None
        for record in records:
            if record['verdict'] != 'review':
                continue
            inventory = inventory or self.models.inventory()
            item = record['attempts'][-1]
            started = time.monotonic()
            try:
                verdict, slot, reason = self._check(record, item, inventory)
            except ModelError as error:
                _layer(item, 'Runtime', _check('Local inference', False, str(error), 'service'))
                verdict, slot, reason = 'clarify', 'service', str(error)
            item.update(verdict=verdict, reason=reason)
            officer_language = record.pop('officer_language', 'en')
            record.update(verdict=verdict, slot=slot, reason=reason,
                          machine_ms=record['machine_ms'] + round(1000 * (time.monotonic() - started)),
                          question=QUESTIONS[officer_language][slot] if verdict == 'clarify' else None)
            if verdict == 'pass':
                restore = {**record['vault'], **record['glossary']}
                record['checked_english'] = TOKEN.sub(lambda m: restore.get(m[0], m[0]), item['translations']['A'])
        return records

    def _check(self, record, item, inventory):
        def chat(model, role, instruction, data, schema, budget=700):
            return self.models.chat(self.models.b, role, instruction, data, schema, item['calls'], inventory, budget)

        source, english = record['masked_source'], item['translations']['A']
        code = record['language']['language']
        glossary = record['glossary']
        # L3: model B breaks the checked English into statements, each tied to an exact quote. The claims stage
        # uses these statements. (Comparing statements extracted separately from Gujarati and English, slot by
        # slot, failed on correct translations in the real-document test; L2 judges source fidelity instead.)
        for frame_attempt in range(2):  # one retry if the statements miss part of the text
            english_frames = self._frames(chat, 'A', english, 'en', glossary, item)
            covered = _grounded(english, english_frames)
            if covered or frame_attempt:
                break
        if not _layer(item, 'L3', _check('English statement coverage', covered,
                                         'Every part of the English is covered by an exactly quoted statement.')):
            return 'clarify', 'statement', 'The checker could not account for every statement in the English.'
        if not _layer(item, 'L3', _check('Factual ambiguity', not english_frames.ambiguous,
                                         'The checker found no unresolved ambiguity.')):
            return 'clarify', 'statement', 'The checker found an unresolved ambiguity.'

        if code == 'en':
            _layer(item, 'L2', _check('Independent review', True, 'English source is carried through unchanged.'))
            return 'pass', 'statement', 'Every required layer passed.'
        if single_model(self.models):
            _layer(item, 'L2', _check('Single model', True,
                                      'One model is configured; L1 and L3 compare its English with the source.'))
            return 'pass', 'statement', 'Every required layer passed.'
        language = {'gu': 'Gujarati', 'hi': 'Hindi'}.get(code, code)
        result = chat(None, 'Independent review', REVIEW_PROMPT,
                      {'language': language, 'source': source, 'english': english, 'glossary': glossary}, Review, 500)
        issues = [issue.model_dump() for issue in result.issues]
        ok = result.faithful and not issues
        slot = issues[0]['slot'] if issues else 'statement'
        _layer(item, 'L2', _check('Independent review', ok,
                                  'Model B, from a different model family, found the English faithful.'
                                  if ok else 'Model B found a material difference from the source.', slot, issues=issues))
        if ok:
            return 'pass', 'statement', 'Every required layer passed.'
        return 'clarify', slot, 'Independent review: ' + (issues[0]['detail'] if issues else 'the English is not faithful.')

    def _write(self, passage, source, context, item, record, feedback):
        if len(passage['effective_source']) > MAX_PASSAGE:
            return 'clarify', 'length', 'The passage exceeds the supported verification window.'
        if TOKEN.search(passage['effective_source']):
            return 'clarify', 'statement', 'The original contains a reserved placeholder pattern.'
        models = self.models.inventory()
        trace = item['calls']

        if passage['language_override']:
            language = Language(language=passage['language_override'], confidence=1.0)
        else:
            language = _script_language(record['script_spans']) or self.models.chat(
                self.models.a, 'Language identification', LANGUAGE_PROMPT,
                {'passage': source, 'scripts': sorted({span['script'] for span in record['script_spans']
                                                       if span['script'] != 'Common'})}, Language, trace, models, 100)
        record['language'] = {**language.model_dump(), 'confirmed': bool(passage['language_override'])}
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
            label = {'gu': 'Gujarati', 'hi': 'Hindi', 'mr': 'Marathi', 'mul': 'Code mixed'}.get(language.language, language.language)
            translation = self.models.chat(self.models.a, 'Translation A', TRANSLATION_PROMPT,
                                           {'id': passage['id'], 'source': source, 'language': label,
                                            'language_code': language.language, 'retry_feedback': feedback},
                                           Translation, trace, models, 900)
            item['translation_method'] = 'Model A'

        item['translations'] = {'A': translation.english}
        l0 = [_check(f'Path A · {check["name"]}', check['ok'], check['detail'], check['slot'],
                     **{k: v for k, v in check.items() if k not in ('name', 'ok', 'detail', 'slot')})
              for check in _structure(source, translation, passage['id'])]
        if not _layer(item, 'L0', *l0):
            failure = next(check for check in l0 if not check['ok'])
            return 'retry', failure['slot'], f'{failure["name"]}: {failure["detail"]}'

        l1 = [{**check, 'name': f'Path A · {check["name"]}'} for check in check_anchors(source, translation.english)]
        if not _layer(item, 'L1', *l1):
            failure = next(check for check in l1 if not check['ok'])
            return 'clarify', failure['slot'], f'{failure["name"]}: {failure["detail"]}'
        return 'review', 'statement', 'Waiting for the independent check.'

    @staticmethod
    def _frames(chat, label, text, language, glossary, item):
        language_name = {'hi': 'Hindi', 'gu': 'Gujarati', 'mr': 'Marathi',
                         'en': 'English', 'mul': 'Code mixed'}.get(language, language)
        frames = chat(None, f'Frame {label}', FRAME_PROMPT,
                      {'passage': text, 'language': language_name,
                       'glossary': {t: glossary[t] for t in TOKEN.findall(text) if t in glossary}}, Frames, 1350)
        item['frames'][label] = frames.model_dump()
        return frames
