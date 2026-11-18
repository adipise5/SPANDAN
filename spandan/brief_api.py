"""Case brief storage and API: the brief node's record, cross-case links, and sending a form line to the models."""

import json

from fastapi import APIRouter, HTTPException, Request

from .brief import build_brief, link_keys
from .component3_api import get_record, save
from .store import encode

router = APIRouter(prefix='/api/cases/{case_id}')


def make_brief(store, case_id, kb=None):
    """Build and save the brief for a case's complaint, and mark the passages it captures as form lines."""
    try:
        tables = kb() if kb else {}
    except Exception:
        tables = {}  # no KB or a KB that failed validation: the brief still reads the form
    with store.connection() as conn:
        doc = conn.execute('SELECT filename, source_text FROM documents WHERE id=?', (case_id,)).fetchone()
        passages = [dict(row) for row in conn.execute(
            'SELECT id, start, end, source, status FROM passages WHERE document_id=? ORDER BY ordinal', (case_id,))]
        brief = build_brief(doc['source_text'], doc['filename'], passages, tables)
        skip = {pid: reason for pid, reason in brief['skip'].items()
                if any(p['id'] == pid and p['status'] == 'queued' for p in passages)}
        brief['skip'] = skip
        for pid, reason in skip.items():
            conn.execute("UPDATE passages SET status='form', result=? WHERE document_id=? AND id=? AND status='queued'",
                         (encode({'verdict': 'form', 'reason': reason, 'attempts': []}), case_id, pid))
        brief['field_count'] = sum(1 for key, value in brief['fields'].items()
                                   if value and key not in ('kind', 'header_end'))
        brief['links'] = link_keys(brief)
        return save(conn, case_id, 'case_brief', brief)


def linked_cases(conn, case_id, brief):
    """Other cases that share a vehicle, chassis, engine or mobile number, or a person's name."""
    mine = {tuple(key) for key in brief.get('links', [])}
    if not mine:
        return []
    found = {}
    rows = conn.execute('''
        SELECT b.case_id, b.body, d.filename, d.case_ref FROM guidance_records b JOIN documents d ON d.id=b.case_id
        WHERE b.kind='case_brief' AND b.case_id != ? AND b.rowid IN (
            SELECT MAX(rowid) FROM guidance_records WHERE kind='case_brief' GROUP BY case_id)
    ''', (case_id,)).fetchall()
    for row in rows:
        other = json.loads(row['body'])
        shared = mine & {tuple(key) for key in other.get('links', [])}
        # A complainant who is a police officer appears in many cases; a shared officer name alone is not a link.
        shared = {(kind, value) for kind, value in shared if kind != 'complainant_name'}
        if shared:
            fields = other.get('fields', {})
            found[row['case_id']] = {
                'case_id': row['case_id'], 'title': row['case_ref'] or (fields.get('crime_number') or {}).get('value')
                or row['filename'], 'sections': [s['label'] for s in other.get('sections', [])],
                'shared': [{'kind': kind, 'value': value} for kind, value in sorted(shared)]}
    return list(found.values())


@router.get('/brief')
def get_brief(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        brief = get_record(conn, case_id, 'case_brief')
        if brief is None:
            raise HTTPException(404, 'The case brief is not ready yet.')
        brief['linked'] = linked_cases(conn, case_id, brief)
        # The brief facts in checked English, once that passage has cleared every check.
        facts_passage = brief.get('passages', {}).get('brief_facts')
        if facts_passage:
            row = conn.execute('SELECT status, result FROM passages WHERE document_id=? AND id=?',
                               (case_id, facts_passage)).fetchone()
            if row and row['status'] == 'pass':
                brief['brief_facts_english'] = json.loads(row['result']).get('checked_english')
        progress = conn.execute('''
            SELECT status, COUNT(*) AS n, AVG(json_extract(result, '$.machine_ms')) AS ms FROM passages
            WHERE document_id=? OR document_id IN (SELECT document_id FROM witness_statements WHERE case_id=?)
            GROUP BY status''', (case_id, case_id)).fetchall()
        counts = {row['status']: row['n'] for row in progress}
        done_ms = [row['ms'] for row in progress if row['ms'] and row['status'] in ('pass', 'clarify', 'review')]
        remaining = counts.get('queued', 0) + counts.get('running', 0) + counts.get('review', 0)
        per = (sum(done_ms) / len(done_ms)) if done_ms else None
        brief['progress'] = {'counts': counts, 'remaining': remaining,
                             'eta_seconds': round(remaining * per / 1000) if per and remaining else None}
    return brief


@router.post('/passages/{passage_id}/include', status_code=202)
def include_passage(request: Request, case_id: str, passage_id: str):
    """The officer wants a form line translated and checked after all."""
    with request.app.state.store.connection() as conn:
        updated = conn.execute("UPDATE passages SET status='queued', result=NULL WHERE document_id=? AND id=? "
                               "AND status='form'", (case_id, passage_id)).rowcount
    if not updated:
        raise HTTPException(409, 'This section is not a skipped form line.')
    return {'status': 'queued'}
