"""Versioned officer workflow for Component 3."""

import json
import os
import re
from subprocess import SubprocessError
from hmac import compare_digest
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .claim_graph import build
from .claim_store import case_rows
from .claim_time import IST
from .component3 import (DRAFT_SCHEMA, POSSIBLE, active, analyze, cleared, draft, effective_fields, load_release,
                         police_receipt, untrusted_fields)
from .rules import digest
from .store import classification, encode, now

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


def all_records(conn, case_id, kind):
    """Every record of one kind for the case, oldest first."""
    return [{**json.loads(row['body']), 'id': row['id'], 'created_at': row['created_at']}
            for row in conn.execute('SELECT id, created_at, body FROM guidance_records WHERE case_id=? AND kind=? '
                                    'ORDER BY rowid', (case_id, kind))]


def evidence_facts(conn, case_id):
    """Facts from the evidence module (kind, value, source, document_id, passage_id, status), or None while that
    module is disabled. None keeps the earlier cleared-claim behaviour; an empty list means "no accepted facts"."""
    from . import evidence
    if not evidence.ENABLED:
        return None
    return evidence.case_facts(conn, case_id)


def imported_form(brief, declared=None):
    """The already-registered FIR an imported form shows (its crime number is printed on it), else None."""
    if declared != 'registered_fir' or not brief or brief.get('kind') != 'fir':
        return None
    fields = brief.get('fields') or {}
    number = fields.get('crime_number') or {}
    if not number.get('value'):
        return None
    return {'crime_number': number['value'], 'quote': number.get('quote'),
            'police_station': (fields.get('police_station') or {}).get('value'),
            'sections': brief.get('sections') or [], 'police_receipt': police_receipt(brief)}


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


class ConfirmImported(Input):
    """Confirm that the already-registered FIR printed on the imported form is the one under investigation."""
    review_id: str = Field(min_length=32, max_length=32)
    officer: str = Field(min_length=1, max_length=100)
    fir_number: str = Field(min_length=1, max_length=100)
    registered_at: datetime | None = None


class Correction(Input):
    value: str = Field(min_length=1, max_length=2000)
    source: str = Field(min_length=1, max_length=500)


class RegistrationSupplement(Input):
    """A discrepancy found in a frozen registration, or a sourced supplement to it. The registration is not edited."""
    officer: str = Field(min_length=1, max_length=100)
    kind: Literal['discrepancy', 'supplement']
    detail: str = Field(min_length=1, max_length=2000)
    corrections: dict[str, Correction] = Field(default_factory=dict, max_length=20)

    @model_validator(mode='after')
    def _corrections_need_supplement(self):
        if bool(self.corrections) != (self.kind == 'supplement'):
            raise ValueError('A supplement carries sourced corrections; a discrepancy note does not.')
        return self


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


AUTO_OFFICER = 'SPANDAN (automatic)'


def auto_analysis_request(state, case_id):
    """v7.6: the section analysis the officer used to start by hand, requested automatically once the accounts are
    settled (demo mode only; in pilot mode the officer binds the incident, which is a legal choice). Returns a
    pipeline request, or None when nothing should run. The officer still accepts, rejects or adds every section."""
    from uuid import uuid4
    if state.pilot or os.environ.get('SPANDAN_AUTO_SECTIONS', '1') == '0' or not state.kb_dir:
        return None
    with state.store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        if get_record(conn, case_id, 'registration'):
            return None
        previous = get_record(conn, case_id, 'analysis')
    if previous and previous.get('graph_version') == graph['version']:
        return None
    try:
        assert_cleared(graph, False)
    except HTTPException:
        return None
    return {'id': uuid4().hex, 'action': 'analyze', 'body': {'officer': AUTO_OFFICER}, 'officer': AUTO_OFFICER,
            'target': case_id, 'version': graph['version'], 'automatic': True}


def assert_cleared(graph, pilot):
    """Refuse while intake, claim or conflict reviews are outstanding."""
    blocking = [p for p in graph['pending'] if pilot or p['status'] != 'unresolved']
    # Demo mode accepts claims the officer decided to leave open; pilot mode requires every claim to be cleared.
    if blocking or any(not c['handoff'] and c.get('disposition') != 'other_account_preserved'
                       and (pilot or (c['status'] == 'escalated' and not c.get('decision')))
                       for c in graph['claims']) or any(not i['decision'] or
                       (pilot and i['decision']['action'] == 'unresolved') for i in graph['issues']):
        raise HTTPException(409, 'Resolve outstanding intake and claim reviews first.')


def select_sections(tables, run, accepted, added):
    """The KB provision and schedule for each section the officer used (accepted suggestions, then additions)."""
    day = date.fromisoformat(run['law_gate']['offence_date'])
    allowed = {p['id']: p for p in tables['law/provisions.jsonl'] if p['act'] == 'BNS' and active(p, day)}
    schedules = tables['law/schedule.jsonl']
    selected = []
    for key in dict.fromkeys([*accepted, *added]):
        schedule = [s for s in schedules if s['provision'] == key and active(s, day)]
        if key not in allowed or len(schedule) != 1:
            raise HTTPException(422, 'Selected sections must have an effective KB provision and schedule.')
        selected.append({'provision': allowed[key], 'schedule': schedule[0],
                         'basis': 'officer_added' if key in added else 'accepted_suggestion'})
    return selected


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
        brief = get_record(conn, case_id, 'case_brief')
        frozen = (records['registration'] or {}).get('frozen_draft')
        supplements = all_records(conn, case_id, 'registration_supplement')
        # A draft FIR is worked on here; an imported form already carries a registered FIR that is only confirmed.
        records['document_kind'] = (brief or {}).get('kind')
        records['imported_fir'] = None if records['registration'] else imported_form(brief, classification(conn, case_id)['status'])
        records['registration_supplements'] = supplements
        records['registration_untrusted'] = untrusted_fields(frozen)
        records['registration_effective'] = effective_fields(frozen, supplements) if frozen else None
        if records['draft'] and (records['draft'].get('draft_schema') or 0) < DRAFT_SCHEMA:
            records['draft_legacy'] = True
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


@router.post('/registration-supplement', status_code=201)
def registration_supplement(request: Request, case_id: str, body: RegistrationSupplement):
    """Record a discrepancy or sourced supplement against the frozen registration. Nothing in it is rewritten."""
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        snapshot(conn, case_id)
        frozen = get_record(conn, case_id, 'registration')
        if not frozen:
            raise HTTPException(409, 'Record registration before adding a discrepancy or supplement.')
        draft_fields = frozen['frozen_draft'].get('fields', [])
        run = get_record(conn, case_id, 'analysis', frozen['frozen_draft'].get('run_id')) \
            if frozen['frozen_draft'].get('run_id') else None
        known = {f['rule']['id'] for f in draft_fields} | {r['id'] for r in (run or {}).get('fir_fields', [])}
        if set(body.corrections) - known:
            raise HTTPException(422, 'Correct only FIR fields that exist in the registered template.')
        return save(conn, case_id, 'registration_supplement', {
            **body.model_dump(), 'officer': actor(request, body.officer), 'registration_id': frozen['id']})


@router.post('/confirm-registration', status_code=201)
def confirm_registration(request: Request, case_id: str, body: ConfirmImported):
    """Confirm the existing registration an imported FIR form shows, linked to the officer's section review.

    This does not register a new FIR: no draft is approved, and the number must be the one printed on the form."""
    pilot = bool(request.app.state.pilot)
    if pilot and request.state.principal['role'] not in ('officer', 'approver'):
        raise HTTPException(403, 'An assigned officer must confirm the registration.')
    if body.registered_at is not None and body.registered_at.utcoffset() is None:
        raise HTTPException(422, 'Registration time must include a time zone.')
    _, kb_digest, tables = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        graph = snapshot(conn, case_id)
        assert_unregistered(conn, case_id)
        brief = get_record(conn, case_id, 'case_brief')
        form = imported_form(brief, classification(conn, case_id)['status'])
        if not form:
            raise HTTPException(409, 'This case has no imported registered FIR with a printed crime number. '
                                     'Prepare and approve an FIR draft instead.')
        run, review = get_record(conn, case_id, 'analysis'), get_record(conn, case_id, 'review')
        if (not run or not review or review['id'] != body.review_id or review['run_id'] != run['id']
                or run['law_gate']['status'] != 'in_scope'):
            raise HTTPException(409, 'Save a section review for the current analysis first.')
        assert_current(graph, run, kb_digest)
        if pilot and (run.get('mode') != 'pilot' or not run.get('incident')):
            raise HTTPException(409, 'Pilot confirmation needs a current incident analysis.')
        assert_cleared(graph, pilot)
        if re.sub(r'\s+', '', body.fir_number) != form['crime_number']:
            raise HTTPException(422, f"The FIR number must match the number printed on the form ({form['crime_number']}).")
        selected = select_sections(tables, run, review['accepted'], review['added'])
        if not selected:
            raise HTTPException(422, 'Use at least one section in the review before confirming the registration.')
        receipt = form['police_receipt']
        discrepancies = []
        if body.registered_at is not None:
            registered, basis = body.registered_at, 'officer_entered'
            if receipt and receipt.get('date') and registered.astimezone(IST).date().isoformat() != receipt['date']:
                discrepancies.append({'kind': 'registration_time_differs_from_receipt',
                                      'detail': f"The form's receipt date is {receipt['date']}."})
        else:
            raise HTTPException(422, 'The form does not state when the FIR was registered. '
                                     'Enter the registration time from the station record.')
        on_form = {(s['act'], s['section']) for s in form['sections']}
        chosen = {(item['provision']['act'], item['provision']['section']) for item in selected}
        discrepancies += [{'kind': 'section_not_on_form', 'section': item['provision']['id']}
                          for item in selected if (item['provision']['act'], item['provision']['section']) not in on_form]
        discrepancies += [{'kind': 'form_section_not_reviewed', 'section': s['label']}
                          for s in form['sections'] if s['act'] == 'BNS' and (s['act'], s['section']) not in chosen]
        findings = {f['provision']['id']: f for f in run['findings']}
        frozen = {
            'kind': 'imported_registration', 'draft_schema': DRAFT_SCHEMA, 'sections': selected, 'fields': [],
            'narrative': [], 'missing': [], 'review_id': review['id'], 'run_id': run['id'],
            'mode': run.get('mode', 'demo'), 'incident': run.get('incident'), 'kb_digest': kb_digest,
            'kb_version': run['kb_version'], 'graph_version': graph['version'], 'section_review': review,
            'section_evidence': [findings[item['provision']['id']] for item in selected
                                 if item['provision']['id'] in findings],
            'claims': [], 'imported_from': {'document_id': case_id, **{k: form[k] for k in (
                'crime_number', 'quote', 'police_station')}},
        }
        return save(conn, case_id, 'registration', {
            'fir_number': form['crime_number'], 'registered_at': registered.isoformat(),
            'officer': actor(request, body.officer), 'mode': run.get('mode', 'demo'),
            'source': 'imported_registered_fir', 'draft_id': None, 'approval_id': None,
            'review_id': review['id'], 'registered_time_basis': basis, 'police_receipt': receipt,
            'source_quote': form['quote'], 'discrepancies': discrepancies, 'frozen_draft': frozen})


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
            'registered_version': (previous.get('draft_id') or previous['id']) if previous else None,
        })
        finish(conn, request.get('id'), {'request_id': request.get('id'), 'record_id': record['id']})
        return record


@router.post('/draft', status_code=201)
def make_draft(request: Request, case_id: str, body: Review):
    from .component3 import routing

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
        selected = select_sections(tables, run, body.accepted, body.added)
        procedures = [r for r in tables['procedure/procedure_rules.jsonl'] if active(r, day)]
        routes = routing([{**item, 'outcome': 'possible'} for item in selected], procedures, run['jurisdiction'])
        review = save(conn, case_id, 'review', {'run_id': run['id'], 'officer': actor(request, body.officer),
                      'accepted': body.accepted, 'rejected': body.rejected, 'added': body.added, 'routes': routes})
        brief = get_record(conn, case_id, 'case_brief')
        if imported_form(brief, classification(conn, case_id)['status']):
            # The form already carries a registered FIR. Drafting another would register it anew.
            return {'review': review, 'draft': None, 'imported_fir': True,
                    'reason': 'This case has an imported registered FIR. Confirm that registration for the '
                              'investigation instead of drafting a new FIR.'}
        if not any(item['schedule']['cognizable'] for item in selected) or not run['fir_fields']:
            return {'review': review, 'draft': None,
                    'reason': 'FIR drafting requires a cognizable selection and an approved KB template.'}
        if not run['drafting_rules']:
            return {'review': review, 'draft': None, 'reason': 'FIR drafting requires approved drafting rules.'}
        if any(key not in {row['id'] for row in run['fir_fields']} or len(value) > 2000
               for key, value in body.fields.items()):
            raise HTTPException(422, 'Use template field IDs and keep entries under 2,000 characters.')
        facts = evidence_facts(conn, case_id)
        try:
            value = draft(graph, run, selected, {k: v.strip() for k, v in body.fields.items()},
                          brief=brief, facts=facts)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        from .component3 import verify_draft
        value['verification'] = verify_draft(value, graph, facts)  # v7.6: every system sentence traced to evidence
        if not value['verification']['ok']:
            value['missing'].append('Some system-written draft text is not supported by checked evidence. Correct the '
                                    'case facts and draft again before approval.')
        from .evidence import current_revision
        record = save(conn, case_id, 'draft', {**value, 'review_id': review['id'], 'run_id': run['id'],
                      'evidence_revision': current_revision(conn, case_id),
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
    from .evidence import ENABLED, case_evidence, current_revision
    if value.get('evidence_revision') != current_revision(conn, case_id):
        raise HTTPException(409, 'The evidence changed. Prepare a new draft before approval.')
    if ENABLED and case_evidence(conn, case_id)['status'] in ('pending', 'failed'):
        raise HTTPException(409, 'Finish or retry evidence extraction before approving the FIR.')
    if (value.get('draft_schema') or 0) < DRAFT_SCHEMA:
        # Older drafts took the receipt time from the upload time and reduced the occurrence interval to one date.
        raise HTTPException(409, 'This draft was prepared by an earlier version and cannot be approved. '
                                 'Save the section review again to prepare a new draft.')
    if pilot and (value.get('mode') != 'pilot' or not value.get('incident')):
        raise HTTPException(409, 'Create an incident-linked pilot draft first.')
    assert_cleared(graph, pilot)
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
