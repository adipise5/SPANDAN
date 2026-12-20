"""v8.6 native-speaker review kit for a language pack (spandan/languages.py).

    python bench/review_kit.py export --language ta --out-dir <folder>
        -> ta_words.csv        every word the checks use, one row each, with a decision column
           ta_test_pairs.csv   50 empty rows for test passages (source, correct English)
           ta_README.txt       what to do, in plain words
    python bench/review_kit.py import-words --language ta --sheet <reviewed ta_words.csv> [--write]
        -> shows the changes; with --write saves spandan/language_packs/ta.json (the reviewed pack)
    python bench/learn.py review-language --language ta --reviewer "<name>" --ledger <ledger.jsonl>
    python -m spandan.learning apply --seq <N>                # the gate opens for that pack's digest only
    python bench/review_kit.py import-pairs --language ta --sheet <filled ta_test_pairs.csv> --out <pairs.jsonl>
    python bench/evaluate_symbolic.py --pairs <pairs.jsonl> --out <file>         # misses and false alarms for ta

The sheets are CSV in UTF-8 with a byte-order mark, so Excel, LibreOffice and Google Sheets open the scripts
correctly. Decisions: keep, fix (write the corrected word/value), remove, add (a new row with a new word).
Test passages must be written for the review (fictional or de-identified), never copied from a real FIR.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from spandan import languages  # noqa: E402

COLUMNS = ['field', 'category', 'term', 'value', 'meaning', 'decision', 'corrected_term', 'corrected_value', 'notes']
PAIR_COLUMNS = ['doc', 'id', 'source', 'correct_english', 'notes']
MEANING = {'numbers': 'number word', 'months': 'month name', 'first_person': 'I / me / my / we / our',
           'police_terms': 'police glossary given to the translator', 'romanised': 'common word typed in Latin letters'}
CATEGORY_MEANING = {'polarity': 'negation (not, never, without)', 'approximation': 'about, roughly',
                    'uncertainty': 'maybe, I think', 'reported speech': 'said, told, heard, according to',
                    'accused': 'the accused', 'complainant': 'the complainant', 'witness': 'a witness'}
README = """Review of the {name} word list for SPANDAN

SPANDAN checks a machine translation of a police complaint against the original. For {name} it looks for the
words in {code}_words.csv: if the original says "not" and the English does not, the passage goes to an officer.
A wrong word in this list either hides a mistake or raises false alarms, so every word needs a native speaker.

1. Open {code}_words.csv. For each row, write in "decision":
     keep    the word is right for this meaning
     fix     the word is wrong or misspelled: write the right one in corrected_term (and corrected_value for numbers)
     remove  the word should not be here (for example it also means something else, so it would raise false alarms)
   Add missing words as new rows with decision "add" (fill field, category, corrected_term, corrected_value).
   Words starting or ending with "-" match the start or end of a longer word (a suffix or a stem).
2. Open {code}_test_pairs.csv and write up to 50 short complaint sentences in {name} with their correct English.
   Write your own sentences; never copy a real complaint. Cover negation, numbers, who did what, names and objects.
3. Send both files back. Your name is recorded with the review.
"""


def rows_for(lang):
    pack = lang.pack()
    rows = []
    for word, value in sorted(pack['numbers'].items(), key=lambda kv: (kv[1], kv[0])):
        rows.append({'field': 'numbers', 'term': word, 'value': value, 'meaning': f'the number {value}'})
    for i, month in enumerate(pack['months'], 1):
        rows.append({'field': 'months', 'category': i, 'term': month, 'meaning': f'month {i}'})
    for category, terms in pack['markers'].items():
        rows += [{'field': 'markers', 'category': category, 'term': t, 'meaning': CATEGORY_MEANING.get(category)}
                 for t in terms]
    rows += [{'field': 'first_person', 'term': t, 'meaning': MEANING['first_person']}
             for t in pack.get('first_person', [])]
    for role, terms in pack.get('roles', {}).items():
        rows += [{'field': 'roles', 'category': role, 'term': t, 'meaning': CATEGORY_MEANING[role]} for t in terms]
    rows += [{'field': 'romanised', 'term': t, 'meaning': MEANING['romanised']} for t in pack['romanised']]
    if pack['police_terms']:
        rows.append({'field': 'police_terms', 'term': pack['police_terms'], 'meaning': MEANING['police_terms']})
    return [{c: r.get(c, '') for c in COLUMNS} for r in rows]


def export(code, folder):
    lang = languages.get(code)
    if not lang or code in languages.LEGACY:
        raise SystemExit(f'{code}: not a pack language (Gujarati, Hindi and English lists live in rules.py)')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = rows_for(lang)
    with (folder / f'{code}_words.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with (folder / f'{code}_test_pairs.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, PAIR_COLUMNS)
        writer.writeheader()
        writer.writerows({'doc': f'REV-{code}-{1 + i // 5:02d}', 'id': f'P{1 + i % 5}', 'source': '',
                          'correct_english': '', 'notes': ''} for i in range(50))
    (folder / f'{code}_README.txt').write_text(README.format(name=lang.name, code=code), encoding='utf-8')
    return {'language': code, 'words': len(rows), 'digest': lang.digest()[:16],
            'files': [f'{code}_words.csv', f'{code}_test_pairs.csv', f'{code}_README.txt']}


def _read(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def reviewed_pack(code, sheet):
    """(pack dict, changes, problems) from a reviewed words sheet."""
    pack = {'numbers': {}, 'months': [''] * 12, 'markers': {}, 'police_terms': '', 'romanised': [],
            'first_person': [], 'roles': {}}
    changes, problems = [], []
    for number, row in enumerate(_read(sheet), 2):
        decision = (row.get('decision') or '').strip().lower()
        field, category = (row.get('field') or '').strip(), (row.get('category') or '').strip()
        term = (row.get('corrected_term') or '').strip() if decision in ('fix', 'add') else (row.get('term') or '').strip()
        value = (row.get('corrected_value') or row.get('value') or '').strip()
        if decision not in ('keep', 'fix', 'remove', 'add'):
            problems.append(f'row {number}: decision must be keep, fix, remove or add (got "{decision}")')
            continue
        if decision != 'keep':
            changes.append(f'{decision} {field}{"/" + category if category else ""}: '
                           f'{row.get("term") or ""} -> {term if decision != "remove" else "(removed)"}')
        if decision == 'remove':
            continue
        if not term:
            problems.append(f'row {number}: no word')
            continue
        if field == 'numbers':
            if not value.isdigit():
                problems.append(f'row {number}: a number word needs a number value')
                continue
            pack['numbers'][term] = int(value)
        elif field == 'months':
            if not category.isdigit() or not 1 <= int(category) <= 12:
                problems.append(f'row {number}: month category must be 1-12')
                continue
            pack['months'][int(category) - 1] = term
        elif field == 'markers' and category in languages.MARKER_CATEGORIES:
            pack['markers'].setdefault(category, []).append(term)
        elif field == 'roles' and category in ('accused', 'complainant', 'witness'):
            pack['roles'].setdefault(category, []).append(term)
        elif field in ('first_person', 'romanised'):
            pack[field].append(term)
        elif field == 'police_terms':
            pack['police_terms'] = term
        else:
            problems.append(f'row {number}: unknown field/category {field}/{category}')
    months = pack['months']
    pack['months'] = months if all(months) else []
    if any(months) and not all(months):
        problems.append('months: either all 12 or none (a partial list would misread dates)')
    pack['romanised'] = sorted(set(pack['romanised']))
    return pack, changes, problems


def import_words(code, sheet, write=False):
    lang = languages.get(code)
    if not lang or code in languages.LEGACY:
        raise SystemExit(f'{code}: not a pack language')
    pack, changes, problems = reviewed_pack(code, sheet)
    report = {'language': code, 'changes': changes, 'problems': problems}
    if problems:
        report['written'] = None
        return report
    target = languages.PACK_DIR / f'{code}.json'
    if write:
        languages.PACK_DIR.mkdir(exist_ok=True)
        target.write_text(json.dumps(pack, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    reviewed = languages._with_pack(lang, target) if write else None
    report['written'] = str(target) if write else None
    report['digest'] = reviewed.digest() if reviewed else None
    report['next'] = (f'python bench/learn.py review-language --language {code} --reviewer "<name>" '
                      '--ledger <ledger.jsonl>  (in a new process, so the saved pack is loaded)') if write else None
    return report


def import_pairs(code, sheet, out):
    lang = languages.get(code)
    rows, problems = [], []
    for number, row in enumerate(_read(sheet), 2):
        source, english = (row.get('source') or '').strip(), (row.get('correct_english') or '').strip()
        if not source and not english:
            continue
        if not source or not english:
            problems.append(f'row {number}: needs both source and correct_english')
            continue
        script = languages.main_script(source)
        if lang and script and script not in lang.scripts:
            problems.append(f'row {number}: the source is in {script} script, not {", ".join(lang.scripts)}')
            continue
        rows.append({'doc': row.get('doc') or f'REV-{code}', 'id': row.get('id') or f'P{number}', 'lang': code,
                     'source': source, 'english': english})
    if not problems:
        Path(out).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
    return {'language': code, 'pairs': len(rows), 'problems': problems, 'written': None if problems else str(out)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    e = sub.add_parser('export')
    e.add_argument('--language', required=True)
    e.add_argument('--out-dir', required=True)
    w = sub.add_parser('import-words')
    w.add_argument('--language', required=True)
    w.add_argument('--sheet', required=True)
    w.add_argument('--write', action='store_true')
    p = sub.add_parser('import-pairs')
    p.add_argument('--language', required=True)
    p.add_argument('--sheet', required=True)
    p.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    if args.command == 'export':
        result = export(args.language, args.out_dir)
    elif args.command == 'import-words':
        result = import_words(args.language, args.sheet, args.write)
    else:
        result = import_pairs(args.language, args.sheet, args.out)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return result


if __name__ == '__main__':
    main()
