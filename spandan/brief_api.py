"""Case brief storage and API: the brief node's record, cross-case links, and sending a form line to the models."""

import json

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .accounts import can_open_case

from .brief import BRIEF_VERSION, build_brief, link_keys
from .component3_api import get_record, save
from .store import encode

router = APIRouter(prefix='/api/cases/{case_id}')


def make_brief(store, case_id, kb=None, *, preview=False, previous_id=None):
    """Build and save the brief for a case's complaint, and mark the passages it captures as form lines."""
    try:
        tables = kb() if kb else {}
    except Exception:
        tables = {}  # no KB or a KB that failed validation: the brief still reads the form
    with store.connection() as conn:
        conn.execute('BEGIN' if preview else 'BEGIN IMMEDIATE')
        previous = get_record(conn, case_id, 'case_brief')
        if previous_id is not None and (not previous or previous['id'] != previous_id):
            raise HTTPException(409, 'The brief changed. Preview the current brief again.')
        doc = conn.execute('SELECT filename, source_text FROM documents WHERE id=?', (case_id,)).fetchone()
        if doc is None:
            raise HTTPException(404, 'Document not found.')
        passages = [dict(row) for row in conn.execute(
            'SELECT id, start, end, source, status FROM passages WHERE document_id=? ORDER BY ordinal', (case_id,))]
        brief = build_brief(doc['source_text'], doc['filename'], passages, tables)
        status = {p['id']: p['status'] for p in passages}
        skip = {pid: reason for pid, reason in brief['skip'].items() if status[pid] in ('queued', 'form')}
        reopened = [pid for pid, state in status.items() if state == 'form' and pid not in skip]
        brief['skip'] = skip
        brief['field_count'] = sum(1 for key, value in brief['fields'].items()
                                   if value and key not in ('kind', 'header_end'))
        brief['links'] = link_keys(brief)
        if preview:
            return {'previous_id': previous['id'] if previous else None, 'reopen': reopened,
                    'form': [pid for pid in skip if status[pid] == 'queued'], 'brief': brief}
        for pid, reason in skip.items():
            conn.execute("UPDATE passages SET status='form', result=? WHERE document_id=? AND id=? AND status='queued'",
                         (encode({'verdict': 'form', 'reason': reason, 'attempts': []}), case_id, pid))
        for pid in reopened:
            conn.execute("UPDATE passages SET status='queued', result=NULL WHERE document_id=? AND id=? AND status='form'",
                         (case_id, pid))
        return save(conn, case_id, 'case_brief', brief)


class BriefRevision(BaseModel):
    previous_id: str = Field(min_length=32, max_length=32)


@router.get('/brief/preview')
def preview_brief(request: Request, case_id: str):
    state = request.app.state
    return make_brief(state.store, case_id, state.pipeline.context.kb, preview=True)


@router.post('/brief/rebuild', status_code=201)
def rebuild_brief(request: Request, case_id: str, body: BriefRevision):
    state = request.app.state
    return make_brief(state.store, case_id, state.pipeline.context.kb, previous_id=body.previous_id)


def _vehicle_passages(brief):
    return {v['value']: v.get('passage') for v in brief.get('fields', {}).get('vehicles', [])}


def linked_cases(conn, case_id, brief, principal=None):
    """Other cases that share a vehicle, chassis, engine or mobile number, or a person's name.

    v3: in pilot mode only cases the viewer may open are matched, counted or described (a shared identifier must
    not disclose a restricted case). Each shared vehicle carries the passage it is written in, in both cases, and the
    officer's latest relevance decision for the pair."""
    mine = {tuple(key) for key in brief.get('links', [])}
    if not mine:
        return []
    found = {}
    rows = conn.execute('''
        SELECT b.case_id, b.body, d.filename, d.case_ref FROM guidance_records b JOIN documents d ON d.id=b.case_id
        WHERE b.kind='case_brief' AND b.case_id != ? AND b.rowid IN (
            SELECT MAX(rowid) FROM guidance_records WHERE kind='case_brief' GROUP BY case_id)
    ''', (case_id,)).fetchall()
    here = _vehicle_passages(brief)
    for row in rows:
        if principal is not None and not can_open_case(conn, row['case_id'], principal):
            continue  # filtered before anything about the other case is read into the answer
        other = json.loads(row['body'])
        shared = mine & {tuple(key) for key in other.get('links', [])}
        # A complainant who is a police officer appears in many cases; a shared officer name alone is not a link.
        shared = {(kind, value) for kind, value in shared if kind != 'complainant_name'}
        if shared:
            fields = other.get('fields', {})
            there = _vehicle_passages(other)
            decision = conn.execute(
                "SELECT id, body, created_at FROM guidance_records WHERE case_id=? AND kind='link_decision' AND "
                "json_extract(body, '$.other_case')=? ORDER BY rowid DESC LIMIT 1", (case_id, row['case_id'])).fetchone()
            found[row['case_id']] = {
                'case_id': row['case_id'], 'title': row['case_ref'] or (fields.get('crime_number') or {}).get('value')
                or row['filename'], 'sections': [s['label'] for s in other.get('sections', [])],
                'shared': [{'kind': kind, 'value': value,
                            'match': 'exact normalised identifier' if kind in ('vehicle', 'chassis', 'engine', 'mobile')
                            else 'same written name',
                            'here': here.get(value) if kind == 'vehicle' else None,
                            'there': there.get(value) if kind == 'vehicle' else None,
                            'quote_here': next((v['quote'] for v in brief['fields'].get('vehicles', []) if v['value'] == value), None),
                            'quote_there': next((v['quote'] for v in fields.get('vehicles', []) if v['value'] == value), None)}
                           for kind, value in sorted(shared)],
                'decision': {**json.loads(decision['body']), 'id': decision['id'],
                             'created_at': decision['created_at']} if decision else None}
    return list(found.values())


class LinkDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    other_case: str = Field(min_length=32, max_length=32)
    officer: str = Field(min_length=1, max_length=100)
    relevance: Literal['follow_up', 'not_relevant', 'undecided']
    reason: str = Field(min_length=1, max_length=1000)
    previous_id: str | None = Field(default=None, min_length=32, max_length=32)


@router.post('/links', status_code=201)
def decide_link(request: Request, case_id: str, body: LinkDecision):
    """v3: the officer records whether a shared identifier warrants follow-up. A match proves the identifier is the
    same, not who used it; the decision and its reason stay attributable and can be changed later."""
    principal = request.state.principal if request.app.state.pilot else None
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if principal is not None and not can_open_case(conn, body.other_case, principal):
            raise HTTPException(404, 'Linked case not found.')
        brief = get_record(conn, case_id, 'case_brief')
        match = next((link for link in linked_cases(conn, case_id, brief or {}, principal)
                      if link['case_id'] == body.other_case), None)
        if not match:
            raise HTTPException(404, 'These cases do not share an identifier.')
        if (match['decision'] or {}).get('id') != body.previous_id:
            raise HTTPException(409, 'The link decision changed. Reopen the brief before recording another decision.')
        return save(conn, case_id, 'link_decision', {**body.model_dump(),
                    'officer': principal['id'] if principal else body.officer})


@router.get('/brief')
def get_brief(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        brief = get_record(conn, case_id, 'case_brief')
        if brief is None:
            raise HTTPException(404, 'The case brief is not ready yet.')
    brief['can_rebuild'] = brief.get('version') != BRIEF_VERSION
    if brief['kind'] not in ('fir', 'chargesheet'):
        brief['missing'] = []
    with request.app.state.store.connection() as conn:
        principal = request.state.principal if request.app.state.pilot else None
        brief['linked'] = linked_cases(conn, case_id, brief, principal)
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
