"""v8.4 held-out speaker and entity errors, written AFTER the v8.1/v8.2 rules were frozen.

The v8.1/v8.2 rules were written while the dev injectors (inject.py) were visible, so their fictional-dev numbers are
development numbers. These injectors make the same KINDS of error in different ways (other pronouns, other role
pairs, sound-alike names, objects outside the v8.2 lexicon). The rules must not be tuned on their results; a rule
change after reading them needs a new held-out set.

    python bench/evaluate_symbolic.py --injectors heldout --out <file>   [--repo <worktree of another version>]
"""
import random
import re

PRONOUNS = [(r'\bme\b', 'him'), (r'\bour\b', 'their'), (r'\bOur\b', 'Their'), (r'\bwe\b', 'they'),
            (r'\bWe\b', 'They'), (r'\bmy\b', 'her'), (r'\bMy\b', 'Her'), (r'\bI\b', 'She')]
ROLES = [('witness', 'complainant'), ('complainant', 'witness'), ('accused', 'witness')]
SOUND_ALIKE = {'Ramesh': 'Rajesh', 'Rameshbhai': 'Rajeshbhai', 'Suresh': 'Naresh', 'Mahesh': 'Mukesh',
               'Maheshbhai': 'Mukeshbhai', 'Patel': 'Shah'}
OTHER_OBJECTS = {'gold': 'silver', 'wall': 'fence', 'government': 'private', 'bank': 'post office',
                 'faces': 'hands', 'head': 'leg', 'OTP': 'PIN', 'evening': 'morning', 'neighbour': 'cousin',
                 'wife': 'sister', 'daughter': 'niece', 'rupees': 'dollars', 'patrol': 'leave', 'temple': 'mosque',
                 'mobile phone': 'tablet', 'motorcycle': 'tractor', 'scooter': 'bicycle', 'knife': 'sword'}


def speaker(english, rng):
    for old, new in ROLES:
        if re.search(rf'\b{old}\b', english):
            return re.sub(rf'\b{old}\b', new, english, count=1)
    for pattern, new in PRONOUNS:
        if re.search(pattern, english):
            return re.sub(pattern, new, english, count=1).replace('She am', 'She is').replace('She was', 'She was')
    return None


def entity(english, rng):
    names = [m for m in re.finditer(r'\b(' + '|'.join(SOUND_ALIKE) + r')\b', english)]
    if names:
        m = rng.choice(names)
        return english[:m.start()] + SOUND_ALIKE[m[1]] + english[m.end():]
    objects = [m for m in re.finditer(r'\b(' + '|'.join(sorted(OTHER_OBJECTS, key=len, reverse=True)) + r')\b', english)]
    if objects:
        m = rng.choice(objects)
        return english[:m.start()] + OTHER_OBJECTS[m[1]] + english[m.end():]
    return None


INJECTORS = {'speaker': speaker, 'entity': entity}


def inject_all(items, seed=29, types=None):
    rng = random.Random(seed)
    for item in items:
        for error_type in (types or INJECTORS):
            corrupted = INJECTORS[error_type](item['english'], rng)
            if corrupted and corrupted != item['english']:
                yield {**item, 'english': corrupted, 'clean_english': item['english'], 'error_type': error_type,
                       'injector': 'heldout'}
