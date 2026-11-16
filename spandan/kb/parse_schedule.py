"""Propose BNS schedule rows (cognizable, bailable, court, punishment) from the BNSS First Schedule.

The extracted table interleaves its columns line by line, so each row is read as a whole and the
classification is taken from its fixed phrases. Rows that only say "according as offence abetted" are
skipped. Where a section has several rows (for example theft of property worth less than 5,000 rupees),
the first is the main entry and the others are kept in its notes for legal review. Usage:

    python -m spandan.kb.parse_schedule kb SRC-BNSS-2023 2024-07-01 out.jsonl
"""

import json
import re
import sys
from pathlib import Path

ROW = re.compile(r'^(\d{1,3})(?:\s*\(\s*([0-9a-z]+)\s*\))?(?:\s*\(\s*([0-9a-z]+)\s*\))?\s+(?=\S)')
COURT = re.compile(r'(Court of\s+Session|Magistrate of the\s+first|Any\s+Magistrate|Special Court|'
                   r'Court by which offence)', re.I)
NOISE = re.compile(r'^(?:\d{1,4}|THE GAZETTE OF INDIA EXTRAORDINARY|\[Part II\s*—.*|SEC\. ?1\]|_+|\s*|--- PAGE \d+ ---)$',
                   re.I)
WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'ten': 10, 'fourteen': 14,
         'twenty': 20}


def _rows(text):
    start = text.index('I.—OFFENCES UNDER THE BHARATIYA NYAYA SANHITA')
    end = text.index('II.—CLASSIFICATION OF OFFENCES AGAINST OTHER LAWS')
    rows, current, expected_min = [], None, 1
    for line in text[start:end].splitlines():
        if NOISE.match(line.strip()):
            continue
        match = ROW.match(line)
        if match and int(match[1]) >= expected_min and int(match[1]) <= 358:
            current = {'section': match[1], 'sub': [s for s in (match[2], match[3]) if s], 'lines': [line[match.end():]]}
            rows.append(current)
            expected_min = int(match[1])
        elif current is not None:
            current['lines'].append(line)
    return rows


CLASS = re.compile(r'\b(?:Non-\s?cognizable|Cognizable|Non-\s?bailable|Bailable|According as|Court of|Any\s+Magistrate|'
                   r'Magistrate of)\b')
PUNISHMENT_START = re.compile(r'\b(?:Rigorous|Simple|Imprisonment|Imprisonmen|Death|Fine|Same as|Community|Upon return)\b')
CONTINUATION = set('years year months month or and fine both life extend extending term which may to not less than '
                   'description either of for with the be shall rupees thousand lakh community service '
                   'imprisonment rigorous simple'.split())


def _punishment_column(lines):
    """Rebuild the punishment column from interleaved lines: on each line it sits between the offence
    text and the classification phrases."""
    column, started = [], False
    for line in lines:
        left = CLASS.split(line, maxsplit=1)[0]
        match = PUNISHMENT_START.search(left)
        if match:
            column.append(left[match.start():])
            started = True
        elif started:
            words = left.split()
            tail = []
            for word in reversed(words):
                bare = word.strip('.,;()').lower()
                if bare.isdigit() or bare in CONTINUATION:
                    tail.append(word)
                else:
                    break
            column.append(' '.join(reversed(tail)))
    return ' '.join(' '.join(column).split())


def _years(column):
    if re.search(r'\bDeath\b|\bdeath\b(?=,? or imprisonment)', column):
        return None, 'death'
    if re.search(r'imprisonment for\s+life', column, re.I):
        return None, 'life'
    values = [float(n) for n in re.findall(r'(\d+(?:\.\d+)?)\s*years?', column)]
    values += [WORDS[w] for w in re.findall(r'\b(' + '|'.join(WORDS) + r')\s+years?', column.lower())]
    values += [round(int(n) / 12, 2) for n in re.findall(r'(\d+)\s*months?', column)]
    return (max(values) if values else None), None


def parse(text):
    entries = {}
    for row in _rows(text):
        body = ' '.join(' '.join(row['lines']).split())
        cognizable = re.search(r'\b(Non-\s?cognizable|Cognizable)\b', body)
        bailable = re.search(r'\b(Non-\s?bailable|Bailable)\b', body)
        court = COURT.search(body)
        if not (cognizable and bailable and court) or court[1].lower().startswith('court by which'):
            continue  # abetment-style rows that depend on the abetted offence
        column = _punishment_column(row['lines'])
        max_years, extreme = _years(column)
        fine = 'fine' in column.lower()
        if extreme == 'death':
            punishment = 'Death or imprisonment for life' + (', and fine' if fine else '')
        elif extreme == 'life':
            punishment = 'Imprisonment for life or a term' + (f' up to {max_years:g} years' if max_years else '') + (
                ', and fine' if fine else '')
        elif max_years is not None:
            punishment = f'Imprisonment up to {max_years:g} years' + (', and/or fine' if fine else '')
        elif 'community service' in column.lower():
            punishment = 'Community service'
        else:
            punishment = 'Fine' if fine else 'See the Schedule entry'
        entry = {
            'sub': '(' + ')('.join(row['sub']) + ')' if row['sub'] else '',
            'cognizable': not cognizable[1].lower().startswith('non'),
            'bailable': not bailable[1].lower().startswith('non'),
            'triable_by': {'magistrate of the first': 'Magistrate of the first class'}.get(
                ' '.join(court[1].split()).lower(), ' '.join(court[1].split())),
            'punishment': punishment,
            'max_years': None if extreme else max_years,
            'row_text': body[:400], 'punishment_column': column[:300],
        }
        entries.setdefault(row['section'], []).append(entry)
    return entries


NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9,
                'ten': 10, 'eleven': 11, 'twelve': 12, 'fourteen': 14, 'twenty': 20}


def statute_punishment(text):
    """The first 'shall be punished with ...' clause of a BNS section, quoted, and its maximum term in years."""
    match = re.search(r'shall be punished with (.+?)(?:\.\s|\.$|;|\(\d+\)|$)', ' '.join(text.split()))
    if not match:
        return None, None
    clause = match[1].strip()
    lower = clause.lower()
    if 'death' in lower:
        return clause, None
    if 'imprisonment for life' in lower:
        return clause, None
    years = [NUMBER_WORDS.get(w, 0) for w in re.findall(r'\b(\w+) years?\b', lower)]
    years += [NUMBER_WORDS.get(w, 0) / 12 for w in re.findall(r'\b(\w+) months?\b', lower)]
    years = [y for y in years if y]
    return clause, (round(max(years), 2) if years else None)


def rows_for(entries, titles, effective_from, texts=None):
    out = []
    for section, variants in sorted(entries.items(), key=lambda item: int(item[0])):
        main, others = variants[0], variants[1:]
        punishment = statute_punishment((texts or {}).get(f'BNS:{section}', ''))
        notes = ['Draft: classification from the BNSS First Schedule; punishment quoted from the BNS section; '
                 'needs legal review.']
        if others:
            notes.append('Other Schedule entries for this section: ' + '; '.join(
                f"{v['sub'] or 'variant'}: {'cognizable' if v['cognizable'] else 'non-cognizable'}, "
                f"{'bailable' if v['bailable'] else 'non-bailable'}, {v['triable_by']}, {v['punishment']}"
                for v in others))
        out.append({
            'id': f'SCH:BNS:{section}', 'version': 1, 'effective_from': effective_from, 'effective_to': None,
            'sources': [{'source_id': 'SRC-BNSS-2023',
                         'locator': f'First Schedule, Part I, entry for section {section}{main["sub"]}'}],
            'authority_tier': 1, 'status': 'draft', 'tier': 'B', 'drafted_by': 'spandan.kb.parse_schedule',
            'notes': ' '.join(notes)[:4000],
            'provision': f'BNS:{section}', 'checklist_provisions': [],
            'offence': titles.get(f'BNS:{section}', f'Section {section}'),
            'punishment': (punishment[0] if punishment[0] else main['punishment'])[:1000],
            'max_years': punishment[1] if punishment[0] else main['max_years'],
            'cognizable': main['cognizable'], 'bailable': main['bailable'],
            'compoundable': 'See BNSS section 359', 'triable_by': main['triable_by'],
        })
    return out


def main(argv):
    root, source_id, effective_from, out = argv
    text = (Path(root) / 'sources' / 'extracted' / f'{source_id}.txt').read_text(encoding='utf-8')
    provisions = [json.loads(line) for line in
                  (Path(root) / 'law' / 'provisions.jsonl').read_text(encoding='utf-8').splitlines() if line]
    titles = {row['id']: row['title'] for row in provisions}
    texts = {row['id']: row['text'] for row in provisions}
    rows = rows_for(parse(text), titles, effective_from, texts)
    Path(out).write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
    print(json.dumps({'schedule_rows': len(rows),
                      'with_variants': sum('Other Schedule entries' in r['notes'] for r in rows)}))


if __name__ == '__main__':
    main(sys.argv[1:])
