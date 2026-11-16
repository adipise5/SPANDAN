"""Propose section boundaries for an Act from its extracted, page-marked text.

The output is an `import-statute` manifest: section spans that skip printing artefacts (page numbers, the
Gazette header, margin notes, chapter headings), with titles taken from each page's margin notes.
A reviewer checks the report before importing. Usage:

    python -m spandan.kb.parse_act kb SRC-BNS-2023 BNS 2024-07-01 out.json
"""

import hashlib
import itertools
import json
import re
import sys
from pathlib import Path

PAGE = re.compile(r'(?m)^--- PAGE (\d+) ---$')
SECTION = re.compile(r'(?m)^(\d{1,3})([A-Z]?)\.\s*(?:(?=[(A-Z“"\'])|$)')
HEADER = re.compile(r'^(?:\d{1,4}|THE GAZETTE OF INDIA EXTRAORDINARY|\[Part II\s*—.*|SEC\. ?1\]|_+|\s*)$', re.I)
CITATION = re.compile(r'^\d{1,3} of \d{4}\.?$')  # margin references to other Acts, e.g. "37 of 1967."
CHAPTER = re.compile(r'^CHAPTER\s+[IVXLC]+$')
SUBHEADING = re.compile(r'^(?:Of|OF) [^.]{2,70}$')
MARGIN = 26  # margin-note lines are short


def _lines(text, start, end):
    position = start
    for line in text[start:end].split('\n'):
        yield position, position + len(line), line
        position += len(line) + 1


def _words(value):
    """Crude stems (first five letters) so 'insult' matches 'insults' and 'provoke' matches 'provocation'."""
    stop = {'with', 'from', 'that', 'this', 'which', 'shall', 'other', 'than', 'such', 'person', 'whoever', 'section'}
    return [w[:5] for w in re.findall(r'[a-z]{4,}', value.lower()) if w not in stop]


def _clean_title(value):
    """Undo PDF kerning gaps such as 'V oluntarily' and 'house- breaking'."""
    value = re.sub(r'\b([B-HJ-Z]) (?=[a-z]{3,})', r'\1', value)  # not 'A' or 'I', which are words
    return re.sub(r'(\w)- (\w)', r'\1-\2', value)


def parse(text, effective_from, act):
    pages = [(int(m[1]), m.end() + 1) for m in PAGE.finditer(text)]
    # The Act ends at a rule ('—————') followed by the signature and the printer's imprint.
    rules = list(re.finditer(r'(?m)^\s*—{3,}\s*$', text))
    text_end = rules[0].start() if rules else len(text)  # the Act ends at its first closing rule
    schedule = re.search(r'(?m)^THE FIRST SCHEDULE\s*$', text)  # sections end where the schedules begin
    if schedule:
        text_end = min(text_end, schedule.start())
    page_ranges = [(number, start, pages[i + 1][1] - len(f'--- PAGE {pages[i + 1][0]} ---') - 1
                    if i + 1 < len(pages) else len(text)) for i, (number, start) in enumerate(pages)]
    junk = set()  # line start offsets to skip
    titles, page_notes = {}, []
    expected = 1
    starts = []
    for number, start, end in page_ranges:
        if start >= text_end:
            break
        lines = list(_lines(text, start, end))
        page_starts = []
        for line_start, _, line in lines:
            match = SECTION.match(line)
            if match and int(match[1]) == expected and not match[2]:
                page_starts.append((expected, line_start, number))
                expected += 1
            if HEADER.match(line) or CHAPTER.match(line.strip()) or SUBHEADING.match(line.strip()) or CITATION.match(line.strip()):
                junk.add(line_start)
        # Margin notes: the run of short lines at the end of the page, before the running header.
        tail = []
        for line_start, _, line in reversed(lines):
            if line_start >= text_end or HEADER.match(line) or CITATION.match(line.strip()):
                junk.add(line_start)
                continue
            if len(line.strip()) <= MARGIN and line.strip():
                tail.append((line_start, line.strip()))
                continue
            break
        tail.reverse()
        groups, current = [], []
        for line_start, line in tail:
            current.append((line_start, line))
            if line.endswith('.'):
                groups.append(current)
                current = []
        notes = groups[-len(page_starts):] if page_starts and len(groups) >= len(page_starts) else []
        for group in notes:
            junk.update(line_start for line_start, _ in group)
        page_notes.append(([section for section, _, _ in page_starts],
                           [re.sub(r'\s+', ' ', ' '.join(line for _, line in group)).rstrip('.') for group in notes]))
        starts.extend(page_starts)
        # Uppercase chapter titles directly after a CHAPTER line are headings too.
        for index, (line_start, _, line) in enumerate(lines):
            if CHAPTER.match(line.strip()) and index + 1 < len(lines) and lines[index + 1][2].isupper():
                junk.add(lines[index + 1][0])

    # Margin notes are not always extracted in section order, so pair each note with the section on the
    # same page whose wording it shares most.
    offsets = {section: start for section, start, _ in starts}
    following = {section: (starts[i + 1][1] if i + 1 < len(starts) else len(text)) for i, (section, _, _) in enumerate(starts)}
    for sections, notes in page_notes:
        if not notes:
            continue
        # Compare against each section's opening words, where its subject is named.
        opening = {s: set(_words(text[offsets[s]:min(following[s], offsets[s] + 400)])) for s in sections}

        def fit(note, section):
            note_words = set(_words(note))
            return len(note_words & opening[section]) / max(1, len(note_words))

        best = max(itertools.permutations(sections, len(notes)) if len(sections) <= 7 else [tuple(sections)],
                   key=lambda order: sum(fit(n, s) for n, s in zip(notes, order))
                   + 0.05 * sum(a == b for a, b in zip(order, sections)))  # prefer printed order on ties
        for note, section in zip(notes, best):
            titles[section] = _clean_title(note)

    provisions, report = [], {'sections': len(starts), 'untitled': []}
    for index, (section, start, page) in enumerate(starts):
        end = starts[index + 1][1] if index + 1 < len(starts) else text_end
        chapter = re.search(r'(?m)^CHAPTER\s+[IVXLC]+$', text[start:end])
        if chapter:
            end = start + chapter.start()
        spans, current = [], None
        for line_start, line_end, line in _lines(text, start, end):
            if line_start in junk or PAGE.match(line) or not line.strip():
                if current:
                    spans.append(current)
                    current = None
                continue
            current = [current[0] if current else line_start, line_end]
        if current:
            spans.append(current)
        # Merge spans separated only by blank lines; keep real breaks (page artefacts) as separate pieces.
        merged = []
        for span in spans:
            if merged and not text[merged[-1][1]:span[0]].strip():
                merged[-1][1] = span[1]
            else:
                merged.append(span)
        body_text = ' '.join(' '.join(text[a:b] for a, b in merged).split())
        title = titles.get(section)
        if not title:
            report['untitled'].append(section)
            title = f'Section {section}'
        kind = 'definition' if section == 2 else 'offence' if 'shall be punished' in body_text else 'provision'
        body = [{'start': a, 'end': b} for a, b in merged]
        provisions.append({
            'id': f'{act}:{section}', 'section': str(section), 'title': title, 'kind': kind,
            'locator': f'Section {section}, printed page {page}', 'effective_from': effective_from,
            'body': body[0] if len(body) == 1 else body,
        })
    return provisions, report


def main(argv):
    root, source_id, act, effective_from, out = argv
    path = Path(root) / 'sources' / 'extracted' / f'{source_id}.txt'
    raw = path.read_bytes()
    provisions, report = parse(raw.decode('utf-8'), effective_from, act)
    Path(out).write_text(json.dumps({'source_id': source_id, 'act': act,
                                     'extracted_sha256': hashlib.sha256(raw).hexdigest(),
                                     'provisions': provisions}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({**report, 'untitled_count': len(report['untitled'])}))



TOC_LINE = re.compile(r'^(\d{1,3}(?:-?[A-Z]{1,2})?)\.\s+(\S.*?)\s+\d{1,3}\s*$')
FOOTNOTE = re.compile(r'^\s*\d{1,2}\.\s+(?:These|This|That|For |Subs|Ins|Omitted|Added|See |The (?:words?|brackets|figures|letters|clause|section|proviso)|Clause|Sub-|Section \d|Rep|Renumbered|In section)', re.I)


def parse_toc_act(text, effective_from, act):
    """For Acts printed with an arrangement of sections (State prints): titles come from the arrangement table,
    and each section is located in the body in arrangement order, skipping footnote lines."""
    lines = text.split('\n')
    toc, body_from = [], 0
    for index, line in enumerate(lines):
        match = TOC_LINE.match(' '.join(line.split()))
        if match:
            toc.append((match[1], match[2].rstrip('.')))
            body_from = index + 1
        elif toc and index - body_from > 40:
            break  # the arrangement table has ended
    offsets, position = [], 0
    for index, line in enumerate(lines):
        offsets.append(position)
        position += len(line) + 1
    starts, cursor = [], body_from
    for section, title in toc:
        pattern = re.compile(r'^\s*(?:\d{1,2}\[)?' + re.escape(section) + r'\.\s*(?:\d{1,2}\[)?(?:\(|[A-Z“"\[])')
        for index in range(cursor, len(lines)):
            if pattern.match(lines[index]) and not FOOTNOTE.match(lines[index]):
                starts.append((section, title, index))
                cursor = index + 1
                break
    provisions, missing = [], [s for s, _ in toc if s not in {s for s, _, _ in starts}]
    for i, (section, title, line_index) in enumerate(starts):
        end_line = starts[i + 1][2] if i + 1 < len(starts) else len(lines)
        spans, current = [], None
        for j in range(line_index, end_line):
            line = lines[j]
            junk = (not line.strip() or FOOTNOTE.match(line) or HEADER.match(line.strip()) or PAGE.match(line)
                    or CHAPTER.match(' '.join(line.split()).rstrip('.').upper()))
            if junk:
                if current:
                    spans.append(current)
                    current = None
                continue
            start, end = offsets[j], offsets[j] + len(line)
            current = [current[0] if current else start, end]
        if current:
            spans.append(current)
        merged = []
        for span in spans:
            if merged and not text[merged[-1][1]:span[0]].strip():
                merged[-1][1] = span[1]
            else:
                merged.append(span)
        body_text = ' '.join(' '.join(text[a:b] for a, b in merged).split())
        kind = 'offence' if re.search(r'shall,? (?:on conviction, )?be punish', body_text) else 'provision'
        body = [{'start': a, 'end': b} for a, b in merged]
        provisions.append({'id': f'{act}:{section}', 'section': section, 'title': ' '.join(title.split()),
                           'kind': kind, 'locator': f'Section {section}', 'effective_from': effective_from,
                           'body': body[0] if len(body) == 1 else body})
    return provisions, {'sections': len(starts), 'arrangement': len(toc), 'not_found': missing}


def main_toc(argv):
    root, source_id, act, effective_from, out = argv
    raw = (Path(root) / 'sources' / 'extracted' / f'{source_id}.txt').read_bytes()
    provisions, report = parse_toc_act(raw.decode('utf-8'), effective_from, act)
    Path(out).write_text(json.dumps({'source_id': source_id, 'act': act,
                                     'extracted_sha256': hashlib.sha256(raw).hexdigest(),
                                     'provisions': provisions}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    (main_toc if '--toc' in sys.argv else main)([a for a in sys.argv[1:] if a != '--toc'])
