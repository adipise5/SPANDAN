"""Injected-error generator: corrupt a correct English translation with one known critical error.

Each injector takes the English and a random.Random and returns the corrupted English, or None when it does not apply
(for example no number to change). The corruption is the kind a small translator makes; it is not adversarial. The
generator is deterministic for a given seed so a run can be repeated exactly.

    from spandan_bench.inject import inject_all
    for case in inject_all(items, seed=13): ...  # {doc, id, lang, source, english, error_type, injector}
"""

import random
import re

VERB_NEGATION = {
    'saw': 'did not see', 'took': 'did not take', 'hit': 'did not hit', 'told': 'did not tell', 'came': 'did not come',
    'ran': 'did not run', 'stole': 'did not steal', 'found': 'did not find', 'heard': 'did not hear',
    'gave': 'did not give', 'snatched': 'did not snatch', 'threatened': 'did not threaten', 'called': 'did not call',
    'broke': 'did not break', 'had': 'did not have',
}
AUXILIARY = re.compile(r'\b(was|were|is|are|has|had|have|did|could|can|will|would)\b(?! not\b)(?!n\'t)', re.I)
NEGATION = re.compile(r"\s+(?:not|never)\b|n't\b", re.I)
NUMBER_WORDS = ['two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'twenty']
OBJECTS = {'car': 'motorcycle', 'motorcycle': 'car', 'scooter': 'car', 'phone': 'wallet', 'knife': 'stick',
           'stick': 'knife', 'bag': 'purse', 'bangles': 'rings', 'house': 'shop', 'market': 'station',
           'temple': 'school', 'hospital': 'police station', 'account': 'wallet', 'door': 'window'}
ROLES = [('accused', 'complainant'), ('complainant', 'accused'), ('witness', 'accused')]


def polarity(english, rng):
    if NEGATION.search(english):
        return NEGATION.sub('', english, count=1)
    match = AUXILIARY.search(english)
    if match:
        return english[:match.end()] + ' not' + english[match.end():]
    verbs = [m for m in re.finditer(r'\b(' + '|'.join(VERB_NEGATION) + r')\b', english)]
    if verbs:
        m = rng.choice(verbs)
        return english[:m.start()] + VERB_NEGATION[m[1]] + english[m.end():]
    return None


def quantity(english, rng):
    digits = list(re.finditer(r'(?<![\d/:.])\d+(?![\d/:])', english))
    words = list(re.finditer(r'\b(' + '|'.join(NUMBER_WORDS) + r')\b', english, re.I))
    if digits and (not words or rng.random() < 0.5):
        m = rng.choice(digits)
        value = int(m[0])
        changed = str(value + rng.choice([1, 2, 10]) if value < 1000 else value * 2)
        return english[:m.start()] + changed + english[m.end():]
    if words:
        m = rng.choice(words)
        options = [w for w in NUMBER_WORDS if w != m[0].lower()]
        return english[:m.start()] + rng.choice(options) + english[m.end():]
    dates = list(re.finditer(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', english))
    if dates:
        m = dates[0]
        return english[:m.start()] + f'{(int(m[1]) % 28) + 1:02d}/{m[2]}/{m[3]}' + english[m.end():]
    return None


def evidentiality(english, rng):
    told = re.search(r"\b[\w' ]{1,60}?\b(?:told|informed) (?:me|us) that\s+", english)
    if told:
        return english[:told.start()] + english[told.end()].upper() + english[told.end() + 1:]
    said = re.search(r'\b(said|reported) that\s+', english)
    if said:
        return english[:said.start()] + 'saw that ' + english[said.end():]
    doubt = re.search(r'\b(?:I think|I suspect that|I suspect|perhaps|maybe|possibly)\s+', english, re.I)
    if doubt:
        rest = english[doubt.end():]
        return english[:doubt.start()] + rest[:1].upper() + rest[1:] if doubt.start() == 0 else english[:doubt.start()] + rest
    if re.search(r'\bsaw\b', english):
        return re.sub(r'\bsaw\b', 'heard that someone saw', english, count=1)
    return None


def speaker(english, rng):
    for old, new in ROLES:
        if re.search(rf'\b{old}\b', english):
            return re.sub(rf'\b{old}\b', new, english, count=1)
    if re.match(r'I\b', english) or re.search(r'\bI\b', english):
        return re.sub(r'\bI\b', 'He', english, count=1).replace('He am', 'He is')
    if re.search(r'\b(My|my)\b', english):
        return re.sub(r'\b(My|my)\b', lambda m: 'His' if m[1] == 'My' else 'his', english, count=1)
    return None


def entity(english, rng):
    plate = re.search(r'\b([A-Z]{2}\d{2}[A-Z]{1,3})(\d{4})\b', english)
    if plate:
        last = (int(plate[2]) + 1111) % 10000
        return english[:plate.start()] + f'{plate[1]}{last:04d}' + english[plate.end():]
    names = [m for m in re.finditer(r'\b[A-Z][a-z]+(?:bhai|ben)?\b', english) if m.start() > 0
             and m[0] not in {'I', 'On', 'The', 'Then', 'When', 'While', 'My', 'Rs', 'He', 'She', 'A'}]
    if names:
        m = rng.choice(names)
        return english[:m.start()] + ('Mahesh' if m[0] != 'Mahesh' else 'Ramesh') + english[m.end():]
    nouns = [m for m in re.finditer(r'\b(' + '|'.join(OBJECTS) + r')\b', english)]
    if nouns:
        m = rng.choice(nouns)
        return english[:m.start()] + OBJECTS[m[1]] + english[m.end():]
    return None


INJECTORS = {'polarity': polarity, 'quantity': quantity, 'evidentiality': evidentiality, 'speaker': speaker,
             'entity': entity}


def inject_all(items, seed=13, types=None):
    """One corrupted case per (item, error type) where the injector applies. Deterministic for a seed."""
    rng = random.Random(seed)
    for item in items:
        for error_type in (types or INJECTORS):
            corrupted = INJECTORS[error_type](item['english'], rng)
            if corrupted and corrupted != item['english']:
                yield {**item, 'english': corrupted, 'clean_english': item['english'], 'error_type': error_type}
