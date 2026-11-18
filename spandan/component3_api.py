"""Versioned officer workflow for Component 3."""

import json
import os
from subprocess import SubprocessError
from hmac import compare_digest
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .claim_graph import build
from .claim_store import case_rows
from .component3 import POSSIBLE, analyze, cleared, draft, load_release
from .rules import digest
from .store import encode, now

router = APIRouter(prefix='/api/cases/{case_id}/guidance')


def install(conn, pilot=False):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS guidance_records (
            id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES documents(id),
            kind TEXT NOT NULL, created_at TEXT NOT NULL, body TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS guidance_case ON guidance_records(case_id, kind);
        CREATE UNIQUE INDEX IF NOT EXISTS guidance_registration
            ON guidance_records(case_id) WHERE kind = 'registration';
    """)
    conn.execute('CREATE TABLE IF NOT EXISTS workspace_mode (mode TEXT PRIMARY KEY)')
    row = conn.execute('SELECT mode FROM workspace_mode').fetchone()
    mode = 'pilot' if pilot else 'demo'
    if row and row['mode'] != mode:
        raise ValueError('Use a separate data folder for the pilot and demo workspaces.')
    if not row:
        if pilot and conn.execute('SELECT 1 FROM documents LIMIT 1').fetchone():
            raise ValueError('Start the pilot with a new data folder.')
        conn.execute('INSERT INTO workspace_mode VALUES (?)', (mode,))


def snapshot(conn, case_id):
    data = case_rows(conn, case_id)
    if data is None:
        raise HTTPException(404, 'Complaint not found.')
    return build(data)


def get_record(conn, case_id, kind, identifier=None):
    sql = 'SELECT * FROM guidance_records WHERE case_id=? AND kind=?'
    params = [case_id, kind]
    if identifier:
        sql += ' AND id=?'
        params.append(identifier)
    row = conn.execute(sql + ' ORDER BY rowid DESC LIMIT 1', params).fetchone()
    return {**json.loads(row['body']), 'id': row['id'], 'created_at': row['created_at']} if row else None


def save(conn, case_id, kind, value):
    identifier = uuid4().hex
    timestamp = now()
    body = jsonable_encoder(value)
    conn.execute('INSERT INTO guidance_records VALUES (?, ?, ?, ?, ?)',
                 (identifier, case_id, kind, timestamp, encode(body)))
    return {**body, 'id': identifier, 'created_at': timestamp}


def kb_release(state):
    if state.kb_dir is None:
        raise HTTPException(503, 'No legal KB is loaded. Restart SPANDAN with SPANDAN_KB_DIR=kb.')
    try:
        return load_release(state.kb_dir, state.pilot)
    except (OSError, ValueError, SubprocessError):
        raise HTTPException(503, 'The legal KB failed validation. Run python -m spandan.kb validate kb to see why.') from None


def release(request):
    return kb_release(request.app.state)


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Run(Input):
    offence_date: date | None = None
    officer: str = Field(min_length=1, max_length=100)
    exact_sections: list[str] = Field(default_factory=list, max_length=20)
    jurisdiction: Literal['inside', 'outside', 'unknown'] = 'unknown'
    anchor_event: str | None = Field(default=None, max_length=64)
    incident_claims: list[str] = Field(default_factory=list, max_length=24)
    incident_reason: str = Field(default='', max_length=2000)


class Review(Input):
    run_id: str = Field(min_length=32, max_length=32)
    officer: str = Field(min_length=1, max_length=100)
    accepted: list[str] = Field(default_factory=list, max_length=100)
    rejected: dict[str, str] = Field(default_factory=dict, max_length=100)
    added: dict[str, str] = Field(default_factory=dict, max_length=20)
    fields: dict[str, str] = Field(default_factory=dict, max_length=100)


class Approve(Input):
    draft_id: str = Field(min_length=32, max_length=32)
    officer: str = Field(min_length=1, max_length=100)


class Register(Approve):
    fir_number: str = Field(min_length=1, max_length=100)
    registered_at: datetime


class RegistrationFeedback(Input):
    officer: str = Field(min_length=1, max_length=100)
    kind: Literal['read_back_confirmed', 'read_back_objection', 'discrepancy', 'section_alteration_note']
    detail: str = Field(min_length=1, max_length=2000)


class ExpertReview(Input):
    run_id: str = Field(min_length=32, max_length=32)
    reviewer: str = Field(min_length=1, max_length=100)
    kind: Literal['wrong_section', 'missed_section', 'wrong_element', 'wrong_classification']
    detail: str = Field(min_length=1, max_length=2000)


def require_expert(request):
    if request.app.state.pilot:
        require_approver(request)
        return
    token = os.environ.get('SPANDAN_EXPERT_TOKEN')
    if not token:
        raise HTTPException(503, 'Expert audit access has not been configured.')
    supplied = request.headers.get('authorization', '').encode()
    if not compare_digest(supplied, ('Bearer ' + token).encode()):
        raise HTTPException(401, 'Expert credentials required.', headers={'WWW-Authenticate': 'Bearer'})


def assert_current(graph, record, kb_digest):
    if record['graph_version'] != graph['version'] or record['kb_digest'] != kb_digest:
        raise HTTPException(409, 'Case evidence or the KB changed. Run the checks again.')


def actor(request, supplied):
    return request.state.principal['id'] if request.app.state.pilot else supplied


def require_approver(request):
    if request.app.state.pilot and request.state.principal['role'] not in ('approver', 'legal'):
        raise HTTPException(403, 'A pilot approver must authorize this action.')


def bind_incident(graph, body, officer):
    claims = cleared(graph)
    ids = list(dict.fromkeys(body.incident_claims))
    anchor = next((event for event in graph['events'] if event['id'] == body.anchor_event), None)
    if (not anchor or anchor['claim_id'] not in ids or anchor['polarity'] != 'affirmed'
            or not set(ids) <= claims.keys() or not body.incident_reason):
        raise HTTPException(422, 'Select an affirmative anchor event and its cleared claims, and explain their linkage.')
    anchor_claim = claims[anchor['claim_id']]
    if anchor_claim['evidentiality'] != 'direct' or anchor_claim['certainty'] == 'uncertain':
        raise HTTPException(422, 'The pilot anchor requires a direct, non-uncertain account.')
    if body.offence_date:
        for event in graph['events']:
            time = event.get('time')
            if event['claim_id'] in ids and event['polarity'] == 'affirmed' and time and time.get('start') and time.get('end'):
                if not time['start'][:10] <= body.offence_date.isoformat() <= time['end'][:10]:
                    raise HTTPException(422, 'The confirmed date conflicts with a selected event. Reconcile the source first.')
    return {'anchor_event': anchor['id'], 'claim_ids': ids, 'reason': body.incident_reason, 'officer': officer}


def assert_unregistered(conn, case_id):
    if get_record(conn, case_id, 'registration'):
        raise HTTPException(409, 'The registered FIR is frozen.')


@router.get('')
def view(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        records = {kind: get_record(conn, case_id, kind)
                   for kind in ('analysis', 'review', 'draft', 'approval', 'registration')}
        if request.app.state.pilot and records['analysis']:
            records['legal_reviews'] = [
                review for row in conn.execute(
                    "SELECT body FROM guidance_records WHERE case_id=? AND kind='expert_review' ORDER BY rowid DESC",
                    (case_id,))
                if (review := json.loads(row['body']))['run_id'] == records['analysis']['id']
            ][:20]
        from .fir_prefill import suggestions
        incident = (records['analysis'] or {}).get('incident')
        records['fir_suggestions'] = suggestions(conn, case_id, graph, incident, pilot=bool(request.app.state.pilot))
        if records['draft']:
            from .chargesheet import pinned_matrix
            records['report_checklist_gaps'] = [key for key, rows in pinned_matrix(records['draft']).items() if not rows]
    records['graph_version'] = graph['version']
    records['pending'] = graph['pending']
    records['kb_configured'] = request.app.state.kb_dir is not None
    records['mode'] = 'pilot' if request.app.state.pilot else 'demo'
    if request.app.state.pilot:
        records['principal'] = request.state.principal
        claims = cleared(graph)
        records['incident_claims'] = [{'id': key, 'quote': value['quote']} for key, value in claims.items()]
        records['incident_events'] = [{'id': e['id'], 'claim_id': e['claim_id'], 'description': e['description']}
                                      for e in graph['events'] if e['claim_id'] in claims and e['polarity'] == 'affirmed']
    return records


@router.post('/registration-feedback', status_code=201)
def registration_feedback(request: Request, case_id: str, body: RegistrationFeedback):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        snapshot(conn, case_id)
        frozen = get_record(conn, case_id, 'registration')
        if not frozen:
            raise HTTPException(409, 'Record registration before adding this note.')
        return save(conn, case_id, 'registration_feedback', {**body.model_dump(),
                    'officer': actor(request, body.officer), 'registration_id': frozen['id']})


@router.get('/expert-audit')
def audit(request: Request, case_id: str):
    require_expert(request)
    with request.app.state.store.connection() as conn:
        snapshot(conn, case_id)
        rows = conn.execute('SELECT id, kind, created_at, body FROM guidance_records WHERE case_id=? ORDER BY rowid',
                            (case_id,))
        return [{'id': row['id'], 'kind': row['kind'], 'created_at': row['created_at'],
                 'record': json.loads(row['body'])} for row in rows]


@router.post('/expert-audit', status_code=201)
def expert_review(request: Request, case_id: str, body: ExpertReview):
    require_expert(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not get_record(conn, case_id, 'analysis', body.run_id):
            raise HTTPException(404, 'Analysis version not found.')
        return save(conn, case_id, 'expert_review', {**body.model_dump(), 'reviewer': actor(request, body.reviewer)})


@router.post('/analyze', status_code=201)
def run(request: Request, case_id: str, body: Run):
    """Ask the case pipeline to run its analyze_sections node with the officer's incident selection."""
    pipeline = request.app.state.pipeline
    with request.app.state.store.connection() as conn:
        graph = snapshot(conn, case_id)
    if 'Idempotency-Key' in request.headers:
        from .case_commands import enqueue
        return enqueue(request, case_id, 'analyze', graph['version'], body=body.model_dump(mode='json'),
                       officer=actor(request, body.officer))
    outcome = pipeline.act(pipeline.root(case_id), 'analyze', body=body.model_dump(mode='json'),
                           officer=actor(request, body.officer), target=case_id)
    if 'error' in outcome:
        raise HTTPException(outcome['error']['status'], outcome['error']['detail'])
    with request.app.state.store.connection() as conn:
        return get_record(conn, case_id, 'analysis', outcome['record_id'])


def run_analysis(state, case_id, request):
    """The analyze_sections pipeline node: retrieve and verify BNS sections for the selected incident."""
    from .case_commands import check_current, finish
    case_id = request.get('target', case_id)
    body, officer, store = Run(**request['body']), request['officer'], state.store
    with store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        check_current(conn, state, request, graph['version'])
        registered = bool(get_record(conn, case_id, 'registration'))
    incident = bind_incident(graph, body, officer) if state.pilot else None
    result = analyze(graph, kb_release(state), state.models, body.offence_date,
                     body.exact_sections, body.jurisdiction, incident)
    with store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        version = snapshot(conn, case_id)['version']
        check_current(conn, state, request, version)
        if version != graph['version']:
            raise HTTPException(409, 'Case evidence changed during analysis. Run the checks again.')
        previous = get_record(conn, case_id, 'registration')
        if previous and not registered:
            raise HTTPException(409, 'An FIR was registered during analysis.')
        record = save(conn, case_id, 'analysis', {
            **result, 'officer': officer, 'mode': 'pilot' if incident else 'demo',
            'registered_version': previous['draft_id'] if previous else None,
        })
        finish(conn, request.get('id'), {'request_id': request.get('id'), 'record_id': record['id']})
        return record


@router.post('/draft', status_code=201)
def make_draft(request: Request, case_id: str, body: Review):
    from .component3 import active, routing

    _, kb_digest, tables = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        graph = snapshot(conn, case_id)
        assert_unregistered(conn, case_id)
        run = get_record(conn, case_id, 'analysis')
        if not run or run['id'] != body.run_id or run['law_gate']['status'] != 'in_scope':
            raise HTTPException(409, 'Run an in-scope section analysis first.')
        assert_current(graph, run, kb_digest)
        if request.app.state.pilot and (run.get('mode') != 'pilot' or not run.get('incident') or body.added):
            raise HTTPException(409, 'Pilot drafts require a current incident analysis and evidence-checked sections.')
        findings = {f['provision']['id']: f for f in run['findings']}
        if set(body.accepted) & (body.added.keys() | body.rejected.keys()) or body.added.keys() & body.rejected.keys():
            raise HTTPException(422, 'Give each section only one decision.')
        if any(not reason.strip() or len(reason) > 1500 for reason in (*body.rejected.values(), *body.added.values())):
            raise HTTPException(422, 'Record a reason for every rejection or addition.')
        if any(key not in findings or findings[key]['outcome'] not in POSSIBLE for key in body.accepted):
            raise HTTPException(422, 'Only possible findings can be accepted as system suggestions.')
        if not body.rejected.keys() <= findings.keys():
            raise HTTPException(422, 'Reject only sections present in the analysis.')
        day = date.fromisoformat(run['law_gate']['offence_date'])
        allowed = {p['id']: p for p in tables['law/provisions.jsonl'] if p['act'] == 'BNS' and active(p, day)}
        schedules = tables['law/schedule.jsonl']
        selected = []
        for key in dict.fromkeys([*body.accepted, *body.added]):
            schedule = [s for s in schedules if s['provision'] == key and active(s, day)]
            if key not in allowed or len(schedule) != 1:
                raise HTTPException(422, 'Selected sections must have an effective KB provision and schedule.')
            selected.append({'provision': allowed[key], 'schedule': schedule[0],
                             'basis': 'officer_added' if key in body.added else 'accepted_suggestion'})
        procedures = [r for r in tables['procedure/procedure_rules.jsonl'] if active(r, day)]
        routes = routing([{**item, 'outcome': 'possible'} for item in selected], procedures, run['jurisdiction'])
        review = save(conn, case_id, 'review', {'run_id': run['id'], 'officer': actor(request, body.officer),
                      'accepted': body.accepted, 'rejected': body.rejected, 'added': body.added, 'routes': routes})
        if not any(item['schedule']['cognizable'] for item in selected) or not run['fir_fields']:
            return {'review': review, 'draft': None,
                    'reason': 'FIR drafting requires a cognizable selection and an approved KB template.'}
        if not run['drafting_rules']:
            return {'review': review, 'draft': None, 'reason': 'FIR drafting requires approved drafting rules.'}
        if any(key not in {row['id'] for row in run['fir_fields']} or len(value) > 2000
               for key, value in body.fields.items()):
            raise HTTPException(422, 'Use template field IDs and keep entries under 2,000 characters.')
        try:
            value = draft(graph, run, selected, {k: v.strip() for k, v in body.fields.items()})
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        record = save(conn, case_id, 'draft', {**value, 'review_id': review['id'], 'run_id': run['id'],
                      'mode': run.get('mode', 'demo'), 'incident': run.get('incident'),
                      'kb_digest': kb_digest, 'kb_version': run['kb_version'], 'graph_version': graph['version'],
                      'section_review': review,
                      'section_evidence': [findings[key] for key in dict.fromkeys([*body.accepted, *body.added])
                                           if key in findings],
                      'claims': [{k: c[k] for k in ('id', 'quote', 'reporter', 'evidentiality', 'polarity',
                                  'certainty', 'kind', 'evidence', 'document_id', 'passage_id')}
                                 for c in graph['claims'] if c['id'] in {i for row in value['narrative'] for i in row['claim_ids']}]})
        return {'review': review, 'draft': record}


def approvable(conn, case_id, body, kb_digest, pilot=False):
    graph = snapshot(conn, case_id)
    assert_unregistered(conn, case_id)
    value = get_record(conn, case_id, 'draft')
    analysis = get_record(conn, case_id, 'analysis')
    review = get_record(conn, case_id, 'review')
    if (not value or value['id'] != body.draft_id or not analysis or value['run_id'] != analysis['id']
            or not review or value['review_id'] != review['id']):
        raise HTTPException(409, 'Select the latest draft from the latest review.')
    assert_current(graph, value, kb_digest)
    if pilot and (value.get('mode') != 'pilot' or not value.get('incident')):
        raise HTTPException(409, 'Create an incident-linked pilot draft first.')
    blocking = [p for p in graph['pending'] if pilot or p['status'] != 'unresolved']
    # Demo mode accepts claims the officer decided to leave open; pilot mode requires every claim to be cleared.
    if blocking or any(not c['handoff'] and c.get('disposition') != 'other_account_preserved'
                       and (pilot or (c['status'] == 'escalated' and not c.get('decision')))
                       for c in graph['claims']) or any(not i['decision'] or
                       (pilot and i['decision']['action'] == 'unresolved') for i in graph['issues']):
        raise HTTPException(409, 'Resolve outstanding intake and claim reviews first.')
    if value['missing']:
        raise HTTPException(409, 'Fill the required FIR fields first.')
    if pilot:
        from .chargesheet import pinned_matrix
        gaps = [key for key, rows in pinned_matrix(value).items() if not rows]
        if gaps:
            raise HTTPException(409, 'Save an assessed checklist for each selected section before approval: ' +
                                ', '.join(gaps))
    return value


@router.post('/approve', status_code=201)
def approve(request: Request, case_id: str, body: Approve):
    require_approver(request)
    _, kb_digest, _ = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        value = approvable(conn, case_id, body, kb_digest, bool(request.app.state.pilot))
        return save(conn, case_id, 'approval', {'draft_id': value['id'], 'draft_digest': digest(value),
                    'mode': value.get('mode', 'demo'), 'officer': actor(request, body.officer)})


@router.post('/register', status_code=201)
def register(request: Request, case_id: str, body: Register):
    if request.app.state.pilot and request.state.principal['role'] not in ('officer', 'approver'):
        raise HTTPException(403, 'An assigned officer must record registration.')
    if body.registered_at.utcoffset() is None:
        raise HTTPException(422, 'Registration time must include a time zone.')
    _, kb_digest, _ = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        value = approvable(conn, case_id, body, kb_digest, bool(request.app.state.pilot))
        approval = get_record(conn, case_id, 'approval')
        if not approval or approval['draft_id'] != value['id'] or (request.app.state.pilot and (
            approval.get('mode') != 'pilot' or approval.get('draft_digest') != digest(value)
        )):
            raise HTTPException(409, 'Approve this exact draft before recording registration.')
        return save(conn, case_id, 'registration', {**body.model_dump(), 'approval_id': approval['id'],
                     'officer': actor(request, body.officer), 'mode': value.get('mode', 'demo'),
                     'frozen_draft': value})


@router.get('/export')
def export(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        frozen = get_record(conn, case_id, 'registration')
        if frozen:
            if request.app.state.pilot and frozen.get('mode') != 'pilot':
                raise HTTPException(409, 'This record was registered in demo mode.')
            return frozen
        approval = get_record(conn, case_id, 'approval')
        if not approval:
            raise HTTPException(409, 'Approve the working draft before exporting.')
        body = Approve(draft_id=approval['draft_id'], officer=approval['officer'])
        _, kb_digest, _ = release(request)
        value = approvable(conn, case_id, body, kb_digest, bool(request.app.state.pilot))
        if request.app.state.pilot and (approval.get('mode') != 'pilot' or approval.get('draft_digest') != digest(value)):
            raise HTTPException(409, 'The exact pilot draft requires authenticated approval.')
        assert_current(graph, value, kb_digest)
        return {'approval': approval, 'approved_draft': value}


@router.get('/examples/{example_id}/{file_index}')
def example(request: Request, case_id: str, example_id: str, file_index: int):
    _, kb_digest, tables = release(request)
    root = Path(request.app.state.kb_dir).resolve()
    if request.app.state.pilot:
        raise HTTPException(404, 'Historical file download is unavailable in the pilot workspace.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        snapshot(conn, case_id)
        run = get_record(conn, case_id, 'analysis')
        if not run or run['kb_digest'] != kb_digest or not any(
            item['case_id'] == example_id for item in run['similar_cases']
        ):
            raise HTTPException(404, 'Example is unavailable.')
        item = next(row for row in tables['cases/historical_cases.jsonl'] if row['case_id'] == example_id)
        if not item['de_identified'] or not 0 <= file_index < len(item['documents']):
            raise HTTPException(404, 'Example is unavailable.')
        path = (root / item['documents'][file_index]).resolve()
        if not path.is_relative_to(root / 'cases' / 'files') or not path.is_file():
            raise HTTPException(404, 'Example file is unavailable.')
        save(conn, case_id, 'example_view', {'run_id': run['id'], 'case_id': example_id, 'file_index': file_index})
        return FileResponse(path, filename=path.name, media_type='application/octet-stream')
