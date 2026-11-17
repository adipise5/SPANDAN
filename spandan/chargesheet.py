"""Officer-reviewed police report preparation and immutable approval snapshots."""

import hashlib
import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import Field

from .claim_time import IST
from .component3 import active, cleared
from .component3_api import Input, get_record, release, require_approver, save, snapshot
from .impact import records
from .investigation import applicability, check_values, current_plan, evidence_for_plan, history, user
from .rules import digest
from .supervision import report_records, require_review, review_for

# Pilot mode loads approved rows only (component3.load_release). Demo mode also uses draft rows so the
# whole workflow can be shown; the workspace labels them as not legally reviewed.
USABLE = ('approved', 'draft', 'ready_for_review')

router = APIRouter(prefix='/api/cases/{case_id}/chargesheet')


class Subject(Input):
    reference: str = Field(min_length=1, max_length=120)
    section: str = Field(min_length=1, max_length=180)
    incident_claims: list[str] = Field(min_length=1, max_length=50)
    linkage: str = Field(min_length=1, max_length=1500)


class ElementReview(Input):
    subject: str
    section: str
    element: str
    status: Literal['supported', 'contradicted', 'unresolved']
    supporting: list[str] = Field(default_factory=list, max_length=50)
    contrary: list[str] = Field(default_factory=list, max_length=50)
    exhibits: list[str] = Field(default_factory=list, max_length=30)
    note: str = Field(min_length=1, max_length=2000)


class Draft(Input):
    previous_id: str | None = Field(default=None, max_length=32)
    context_version: str = Field(min_length=64, max_length=64)
    disposition: Literal['charge_sheet', 'insufficient_evidence']
    subjects: list[Subject] = Field(min_length=1, max_length=30)
    elements: list[ElementReview] = Field(default_factory=list, max_length=250)
    annexures: list[str] = Field(default_factory=list, max_length=100)
    requirement_exhibits: dict[str, list[str]] = Field(default_factory=dict, max_length=100)
    requirement_exceptions: dict[str, str] = Field(default_factory=dict, max_length=100)
    fields: dict[str, str] = Field(default_factory=dict, max_length=50)
    conclusion: str = Field(min_length=1, max_length=4000)
    impact_dispositions: dict[str, str] = Field(default_factory=dict, max_length=100)


class Approval(Input):
    draft_id: str = Field(min_length=32, max_length=32)


def context(conn, case_id):
    graph = snapshot(conn, case_id)
    registered = get_record(conn, case_id, 'registration')
    plan = current_plan(conn, case_id)
    steps, evidence = [], []
    if plan:
        updates = history(conn, case_id, plan['id'])
        steps = [{**step, 'applicability': applicability(conn, case_id, plan['id'], step),
                  'latest': updates.get(step['id'], [None])[-1]} for step in plan['steps']]
        evidence = evidence_for_plan(conn, case_id, plan['id'])
    updates = []
    for item in records(conn, case_id):
        impact = get_record(conn, case_id, 'update_impact:' + item['id'])
        updates.append({'id': item['id'], 'kind': item['kind'], 'impact': impact})
    follow_up = [item for item in report_records(conn, case_id, 'court_event')
                 if item['kind'] != 'filing_recorded']
    version_parts = [graph['version'], registered['id'] if registered else None,
                     plan['id'] if plan else None, steps, evidence,
                     [(item['id'], item['impact']['id'] if item['impact'] else None) for item in updates]]
    if follow_up:
        version_parts.append([item['id'] for item in follow_up])
    version = digest(version_parts)
    return {'graph': graph, 'registration': registered, 'plan': plan, 'steps': steps,
            'evidence': evidence, 'updates': updates, 'court_follow_up': follow_up, 'version': version}


def config(state, kb):
    registration = state['registration']
    if not registration:
        raise HTTPException(409, 'Record FIR registration first.')
    _, fingerprint, tables = kb
    if registration['frozen_draft']['kb_digest'] != fingerprint:
        raise HTTPException(409, 'Load the reviewed KB used by the registered FIR.')
    day = datetime.fromisoformat(registration['registered_at']).astimezone(IST).date()
    jurisdiction = (state['plan'] or {}).get('jurisdiction')
    templates = [row for row in tables['procedure/procedure_rules.jsonl'] if row.get('report_template')
                 and row['status'] in USABLE and active(row, day)
                 and row['report_template']['jurisdiction'] in (None, jurisdiction)]
    # An approved template always wins; a draft one is used only when no approved template exists (demo KB).
    templates = [row for row in templates if row['status'] == 'approved'] or templates
    specific = [row for row in templates if jurisdiction and row['report_template']['jurisdiction'] == jurisdiction]
    candidates = specific or templates
    if len(candidates) != 1:
        raise HTTPException(409, 'Configure one approved police-report template for this jurisdiction.')
    sections = registration['frozen_draft']['sections']
    # The filed baseline supplies the approved section list. Impact findings do not silently add sections.
    matrix = {}
    for section in sections:
        key = section['provision']['id']
        checklist = {key, *section['schedule'].get('checklist_provisions', [])}
        # The legal section evidence saved with the FIR pins the checklist used for that offence.
        findings = {f['provision']['id']: f for f in registration['frozen_draft'].get('section_evidence', [])}
        matrix[key] = [entry['rule'] for entry in findings.get(key, {}).get('elements', [])
                       if entry['rule']['provision'] in checklist]
    element_ids = {row['id'] for rows in matrix.values() for row in rows}
    requirements = [row for row in tables['procedure/evidence_requirements.jsonl']
                    if row['status'] == 'approved' and active(row, day)
                    and element_ids.intersection(row['applies_to_elements'])]
    return {'template': candidates[0], 'sections': sections, 'matrix': matrix, 'requirements': requirements}


def readiness(state, rules, body):
    claims = cleared(state['graph'])
    all_claims = {item['id']: item for item in state['graph']['claims']}
    evidence = {item['id']: item for item in state['evidence']}
    annexures = set(body.annexures)
    if annexures - evidence.keys():
        raise HTTPException(422, 'Select exhibits from this case’s evidence register.')
    subjects = {(s.reference, s.section): s for s in body.subjects}
    if len(subjects) != len(body.subjects):
        raise HTTPException(422, 'Each subject and section pair must be unique.')
    if any(s.section not in rules['matrix'] or not set(s.incident_claims) <= claims.keys() for s in body.subjects):
        raise HTTPException(422, 'Use registered sections and current cleared incident claims.')
    expected = {(s.reference, s.section, row['id']) for s in body.subjects for row in rules['matrix'][s.section]}
    supplied = {(r.subject, r.section, r.element): r for r in body.elements}
    if len(supplied) != len(body.elements) or supplied.keys() - expected:
        raise HTTPException(422, 'Element reviews must match the selected subject and section checklist.')
    for key, row in supplied.items():
        incident = set(subjects[key[:2]].incident_claims)
        contrary = set(row.contrary)
        supporting = set(row.supporting)
        if not supporting <= incident or not contrary <= all_claims.keys() or supporting & contrary:
            raise HTTPException(422, 'Use incident-linked supporting claims and identifiable contrary claims.')
        if any(claims[i]['polarity'] != 'affirmed' or claims[i]['evidentiality'] != 'direct'
               or claims[i]['certainty'] == 'uncertain' for i in supporting):
            raise HTTPException(422, 'Supporting claims must be direct and affirmative.')
        if not set(row.exhibits) <= annexures:
            raise HTTPException(422, 'Add referenced exhibits to the annexure index first.')
        if row.status == 'supported' and not (supporting or row.exhibits):
            raise HTTPException(422, 'A supported element needs a source or exhibit.')
        if row.status == 'contradicted' and not (contrary or row.exhibits):
            raise HTTPException(422, 'A contradicted element needs contrary material.')
    check_values(rules['template']['report_template']['fields'], body.fields, False)
    investigation = []
    if not state['plan']:
        investigation.append('Create the investigation plan.')
    for step in state['steps']:
        if step['rule']['mandatory'] and step['applicability'] != 'does_not_apply' and (
                step['applicability'] != 'applies' or (step['latest'] or {}).get('status') != 'complete'):
            investigation.append('Resolve mandatory step: ' + step['rule']['step'])
    if state['graph']['pending'] or any(not c['handoff'] and c.get('disposition') != 'other_account_preserved'
                                      for c in state['graph']['claims']) or any(
        not i.get('decision') or i['decision']['action'] == 'unresolved' for i in state['graph']['issues']
    ):
        investigation.append('Resolve outstanding intake and claim review.')
    known_updates = {item['id'] for item in state['updates']}
    if body.impact_dispositions.keys() - known_updates:
        raise HTTPException(422, 'Impact notes must refer to case updates.')
    if any(len(note) > 2000 for note in body.impact_dispositions.values()):
        raise HTTPException(422, 'Keep update disposition notes under 2,000 characters.')
    for item in state['updates']:
        impact = item['impact']
        if not impact or impact['status'] == 'verification_pending' or (
                item['kind'] == 'statement' and impact['graph_version'] != state['graph']['version']):
            investigation.append('Check current impact for update ' + item['id'])
        elif impact['action'] in ('section_alteration_review', 'review_narrative', 'review_incident_link') and not (
                body.impact_dispositions.get(item['id'], '').strip()):
            investigation.append('Record how the report accounts for update ' + item['id'])
    package = ['Fill ' + f['label'] for f in rules['template']['report_template']['fields']
               if f['required'] and not body.fields.get(f['id'], '').strip()]
    applicable = {r['id']: r for r in rules['requirements'] if
                  set(r['applies_to_elements']).intersection(k[2] for k in expected)}
    if (body.requirement_exhibits.keys() | body.requirement_exceptions.keys()) - applicable.keys():
        raise HTTPException(422, 'Annexure mappings must refer to applicable requirements.')
    for key, rule in applicable.items():
        mapped = body.requirement_exhibits.get(key, [])
        if len(mapped) > 100:
            raise HTTPException(422, 'Use at most 100 exhibits per requirement.')
        if not set(mapped) <= annexures:
            raise HTTPException(422, 'Requirement exhibits must be included in the annexure index.')
        exception = body.requirement_exceptions.get(key, '').strip()
        if exception and (len(exception) > 2000 or mapped):
            raise HTTPException(422, 'Record either mapped exhibits or a reason the requirement does not apply.')
        if exception:
            continue
        if rule['annexure_kind'] and not any(evidence[i]['kind'] == rule['annexure_kind'] for i in mapped):
            package.append('Attach and map: ' + rule['requirement'])
        elif not mapped:
            package.append('Review applicability and map evidence: ' + rule['requirement'])
    assessment = []
    if body.disposition == 'charge_sheet' and not expected:
        assessment.append('An approved section checklist is required.')
    if body.disposition == 'insufficient_evidence' and expected and all(
        key in supplied and supplied[key].status == 'supported' for key in expected
    ):
        assessment.append('Identify the elements with insufficient or contrary evidence.')
    for subject in body.subjects:
        if not rules['matrix'][subject.section]:
            assessment.append('No pinned element checklist for ' + subject.section)
    for key in sorted(expected):
        row = supplied.get(key)
        if not row or (body.disposition == 'charge_sheet' and row.status != 'supported'):
            assessment.append('Resolve ' + ' / '.join(key))
    return {'investigation': investigation, 'package': package, 'assessment': assessment}


def latest(conn, case_id):
    return get_record(conn, case_id, 'police_report')


@router.get('')
def view(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        state = context(conn, case_id)
        current = latest(conn, case_id)
        approved = get_record(conn, case_id, 'police_report_approval')
        review = review_for(conn, case_id, current['id']) if current else None
    rules, blocked = None, None
    if state['registration']:
        try:
            rules = config(state, release(request))
        except HTTPException as error:
            blocked = error.detail
    return {'registered': bool(state['registration']), 'rules': rules, 'blocked': blocked,
            'review': review, 'pilot': bool(request.app.state.pilot),
            'context_version': state['version'], 'draft': current, 'approval': approved,
            'claims': [{k: c[k] for k in ('id', 'quote', 'document_id', 'passage_id', 'reporter', 'handoff')}
                       for c in state['graph']['claims']],
            'evidence': state['evidence'], 'updates': [{'id': item['id'], 'kind': item['kind'],
                'action': item['impact']['action'] if item['impact'] else 'pending'} for item in state['updates']],
            'can_approve': not request.app.state.pilot or request.state.principal['role'] in ('approver', 'legal')}


@router.post('/draft', status_code=201)
def create_draft(request: Request, case_id: str, body: Draft):
    kb = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        state = context(conn, case_id)
        current = latest(conn, case_id)
        if body.context_version != state['version'] or body.previous_id != (current['id'] if current else None):
            raise HTTPException(409, 'The report or case changed. Reload before saving.')
        rules = config(state, kb)
        blockers = readiness(state, rules, body)
        previous_approval = get_record(conn, case_id, 'police_report_approval')
        if previous_approval and previous_approval['report']['context_version'] == state['version']:
            raise HTTPException(409, 'Record a new investigation update before preparing a supplementary report.')
        submitted = {c for s in body.subjects for c in s.incident_claims}
        submitted.update(c for row in body.elements for c in row.contrary)
        return save(conn, case_id, 'police_report', {
            'input': body.model_dump(), 'context_version': state['version'], 'readiness': blockers,
            'kb_version': kb[0], 'kb_digest': kb[1], 'registration_id': state['registration']['id'],
            'kind': 'supplementary' if previous_approval else 'initial',
            'supplements': previous_approval['id'] if previous_approval else None,
            'original_report_approval_id': (
                previous_approval['report'].get('original_report_approval_id') or previous_approval['id']
                if previous_approval else None
            ),
            'officer': user(request), 'rules': rules,
            'fir_reference': {'number': state['registration']['fir_number'],
                              'registered_at': state['registration']['registered_at']},
            'investigation_steps': state['steps'],
            'impact_reviews': state['updates'],
            'court_follow_up': state['court_follow_up'],
            'claim_sources': [c for c in state['graph']['claims'] if c['id'] in submitted],
            'annexure_index': [e for e in state['evidence'] if e['id'] in body.annexures],
        })


@router.post('/approve', status_code=201)
def approve(request: Request, case_id: str, body: Approval):
    require_approver(request)
    kb = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        state, draft = context(conn, case_id), latest(conn, case_id)
        if (not draft or draft['id'] != body.draft_id or draft['context_version'] != state['version']
                or draft['kb_digest'] != kb[1]):
            raise HTTPException(409, 'Review and save a current report draft first.')
        if any(readiness(state, config(state, kb), Draft.model_validate(draft['input'])).values()):
            raise HTTPException(409, 'Resolve the investigation, package and assessment checks before approval.')
        prior = get_record(conn, case_id, 'police_report_approval')
        if prior and prior['draft_id'] == draft['id']:
            return prior
        review = require_review(conn, case_id, draft, bool(request.app.state.pilot))
        return save(conn, case_id, 'police_report_approval', {
            'draft_id': draft['id'], 'draft_digest': digest(draft), 'officer': user(request),
            'supervisory_review': review,
            'report': draft,
        })


@router.get('/export/{approval_id}')
def export(request: Request, case_id: str, approval_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        approval = get_record(conn, case_id, 'police_report_approval', approval_id)
        if not approval:
            raise HTTPException(404, 'Approved report not found.')
        if digest(approval['report']) != approval['draft_digest']:
            raise HTTPException(409, 'Report integrity check failed.')
        for item in approval['report']['annexure_index']:
            row = conn.execute('SELECT original FROM investigation_evidence WHERE case_id=? AND id=?',
                               (case_id, item['id'])).fetchone()
            if not row or hashlib.sha256(row['original']).hexdigest() != item['sha256']:
                raise HTTPException(409, 'An annexure failed its integrity check.')
        save(conn, case_id, 'police_report_export', {'approval_id': approval_id, 'officer': user(request)})
    return JSONResponse(jsonable_encoder(approval), headers={
        'Content-Disposition': 'attachment; filename="spandan-police-report.json"',
    })
