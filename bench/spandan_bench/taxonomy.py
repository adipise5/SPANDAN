"""Error taxonomy for released English (O2). A *critical* error changes who did what, whether it happened, how it
is known, how much, or to whom; any one of them can change a legal reading. Everything else is minor.

An error is counted per released sentence (a sentence of checked English shown to the officer as checked). A released
sentence with two critical errors counts once for the escape rate and once per type for the per-type breakdown."""

CRITICAL = {
    'polarity': 'An event that happened is said not to have happened, or the reverse (lost or added negation).',
    'speaker': 'The statement is attributed to a different person (complainant, accused, witness, officer swapped).',
    'evidentiality': 'Firsthand turned into hearsay or the reverse; a suspicion or inference stated as fact.',
    'quantity': 'A number, amount, count, date, time or age is changed, dropped or invented.',
    'entity': 'A person, vehicle, phone, place or object is changed, swapped between parties, or invented.',
}
MINOR = {
    'fluency': 'Grammar or word choice that does not change any of the above.',
    'omission_minor': 'A detail is missing that does not touch a critical slot (for example an adjective).',
    'transliteration': 'A proper name spelled differently but the same referent.',
    'other': 'Any other difference an annotator flags as not critical.',
}
TYPES = tuple(CRITICAL) + tuple(MINOR)


def is_critical(error_type):
    return error_type in CRITICAL
