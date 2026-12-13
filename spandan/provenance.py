"""Sentence-level provenance (Phase 2, O1): from each released English sentence and each FIR narrative line back to
the exact characters of the uploaded document it came from.

    python -m spandan.provenance --data <data folder> --case <case id> [--text]

For a passage that passed every check, each English sentence gets the document, passage and character span of its
source. Passages are cut at source sentence ends (spandan.intake.segment), so the span is usually one source
sentence ('passage' granularity). When the English and the source have the same number of sentences, sentence i is
mapped to source sentence i ('sentence' granularity); that alignment is by position, not by meaning, and says so.
Every span is checked against the stored document text and the passage's recorded source hash: 'offsets_ok' is
False when they disagree, which means the record cannot be trusted as evidence of where the English came from.

For the latest FIR draft, every narrative line is traced through its fact to the passage, and its quote is located
in the original document text (exact character span). A quote that cannot be found is reported, never guessed.
Output holds ids, offsets and sha256 values; --text adds the text itself (for the officer's own machine).
"""

import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from .rules import digest

ENGLISH_END = re.compile(r'(?<=[.!?])\s+(?=\S)')
SOURCE_END = re.compile(r'(?<=[।॥.!?])\s+(?=\S)')


def sha256(text):
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def _sentences(text, pattern):
    """[(start, end)] of the sentences of text, offsets into text."""
    spans, start = [], 0
    for match in pattern.finditer(text):
        spans.append((start, match.start()))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def passage_provenance(document_text, row, result, include_text=False):
    """Provenance records for one passed passage. row: passages row (document_id, id, start, end, effective_source)."""
    english = (result or {}).get('checked_english') or ''
    source = row['effective_source'] or ''
    start, end = row['start'], row['end']
    stored = document_text[start:end]
    recorded = ((result or {}).get('evidence') or {}).get('source_hash')
    offsets_ok = stored == source or (recorded is not None and digest(stored) == recorded)
    hash_ok = recorded is None or recorded == digest(source)
    english_spans = _sentences(english, ENGLISH_END)
    source_spans = _sentences(source, SOURCE_END)
    aligned = len(english_spans) == len(source_spans) and len(english_spans) > 1
    out = []
    for i, (es, ee) in enumerate(english_spans):
        ss, se = (source_spans[i] if aligned else (0, len(source)))
        record = {'document_id': row['document_id'], 'passage_id': row['id'], 'sentence': i,
                  'english_sha256': sha256(english[es:ee]), 'source_start': start + ss, 'source_end': start + se,
                  'source_sha256': sha256(source[ss:se]), 'granularity': 'sentence' if aligned else 'passage',
                  'alignment': 'by position' if aligned else 'whole passage',
                  'offsets_ok': offsets_ok, 'source_hash_ok': hash_ok}
        if include_text:
            record.update(english=english[es:ee], source=source[ss:se])
        out.append(record)
    return out


def _case_documents(conn, case_id):
    ids = [case_id] + [r[0] for r in conn.execute('SELECT document_id FROM witness_statements WHERE case_id=?',
                                                  (case_id,))]
    return {doc_id: conn.execute('SELECT source_text FROM documents WHERE id=?', (doc_id,)).fetchone()[0]
            for doc_id in ids}


def english_provenance(conn, case_id, include_text=False):
    documents = _case_documents(conn, case_id)
    out = []
    for doc_id, text in documents.items():
        for row in conn.execute("SELECT document_id, id, start, end, effective_source, status, result FROM passages "
                                "WHERE document_id=? ORDER BY ordinal", (doc_id,)):
            if row[5] != 'pass' or not row[6]:
                continue
            keys = ('document_id', 'id', 'start', 'end', 'effective_source')
            out += passage_provenance(text, dict(zip(keys, row[:5])), json.loads(row[6]), include_text)
    return out


def _locate(text, quote):
    """(start, end) of quote in text: exact, then with collapsed whitespace; None if absent."""
    if not quote:
        return None
    at = text.find(quote)
    if at >= 0:
        return at, at + len(quote)
    pattern = r'\s+'.join(re.escape(part) for part in quote.split())
    match = re.search(pattern, text) if pattern else None
    return (match.start(), match.end()) if match else None


def fir_provenance(conn, case_id, include_text=False):
    row = conn.execute("SELECT id, body FROM guidance_records WHERE case_id=? AND kind='draft' ORDER BY rowid DESC "
                       'LIMIT 1', (case_id,)).fetchone() if _has_table(conn, 'guidance_records') else None
    if not row:
        return None
    draft = json.loads(row[1])
    documents = _case_documents(conn, case_id)
    lines = []
    for n, item in enumerate(draft.get('narrative') or []):
        if not isinstance(item, dict):
            continue
        text = documents.get(item.get('document_id')) or ''
        span = _locate(text, item.get('quote'))
        record = {'line': n, 'document_id': item.get('document_id'), 'passage_id': item.get('passage_id'),
                  'claim_ids': item.get('claim_ids', []), 'fact_kind': item.get('fact_kind'),
                  'line_sha256': sha256(item.get('text')), 'quote_found': span is not None,
                  'source_start': span[0] if span else None, 'source_end': span[1] if span else None}
        if include_text:
            record.update(line=item.get('text'), source=text[span[0]:span[1]] if span else None)
        lines.append(record)
    return {'draft_id': row[0], 'narrative': lines,
            'fields': [{'id': (f.get('rule') or {}).get('id'), 'basis': f.get('basis'),
                        'filled_from': (f.get('rule') or {}).get('filled_from')}
                       for f in draft.get('fields') or [] if isinstance(f, dict) and f.get('value')]}


def _has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def case_provenance(conn, case_id, include_text=False):
    english = english_provenance(conn, case_id, include_text)
    fir = fir_provenance(conn, case_id, include_text)
    return {'case_id': case_id, 'english': english, 'fir': fir,
            'summary': {'english_sentences': len(english),
                        'sentence_granularity': sum(r['granularity'] == 'sentence' for r in english),
                        'offset_problems': sum(not (r['offsets_ok'] and r['source_hash_ok']) for r in english),
                        'fir_lines': len(fir['narrative']) if fir else 0,
                        'fir_quotes_not_found': sum(not r['quote_found'] for r in fir['narrative']) if fir else 0}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', default='data')
    parser.add_argument('--case', required=True)
    parser.add_argument('--text', action='store_true', help='include the sentences themselves (stay on this machine)')
    args = parser.parse_args(argv)
    conn = sqlite3.connect(Path(args.data) / 'complaints.sqlite3')
    print(json.dumps(case_provenance(conn, args.case, args.text), indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
