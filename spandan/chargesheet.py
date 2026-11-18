"""Officer-reviewed police report preparation and immutable approval snapshots."""

import hashlib
import json
import re
from datetime import datetime
from html import escape
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import Field

from .claim_time import IST
from .component3 import active, cleared, effective_fields, fact_narrative
from .component3_api import Input, all_records, evidence_facts, get_record, release, require_approver, save, snapshot
from .evidence import ENABLED as EVIDENCE_ENABLED, case_evidence
from .impact import records
from .investigation import applicability, check_values, current_plan, evidence_for_plan, history, user
from .rules import digest
from .supervision import report_records, require_review, review_for

# Pilot mode loads approved rows only (component3.load_release). Demo mode also uses draft rows so the
# whole workflow can be shown; the workspace labels them as not legally reviewed.
USABLE = ('approved', 'draft', 'ready_for_review')

router = APIRouter(prefix='/api/cases/{case_id}/chargesheet')

REPORT_TITLE = 'Chargesheet (police report under BNSS 193)'
OFFICER_TO_COMPLETE = 'Officer to complete'
REPORT_DETAILS = {
    'fir_number': 'FIR number', 'police_station': 'Police station', 'fir_date': 'Date of FIR',
    'sections': 'Registered sections of law', 'complainant': 'Complainant or informant',
    'accused': 'Accused persons', 'witnesses': 'Witnesses', 'panch': 'Panch witnesses',
    'brief_facts': 'Brief facts', 'property_seized': 'Seized property', 'exhibits': 'Exhibits and custody',
    'investigated_by': 'Investigating officer',
}


def report_fields(template):
    fields = {field['id']: field for field in template['report_template']['fields']}
    for key, label in REPORT_DETAILS.items():
        if (key == 'witnesses' and 'persons_acquainted' in fields
                or key == 'brief_facts' and 'nature_of_information' in fields):
            continue
        fields.setdefault(key, {'id': key, 'label': label, 'kind': 'date' if key == 'fir_date' else 'text',
                                'required': False})
    return list(fields.values())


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
    fields: dict[str, str] = Field(default_factory=dict, max_length=50 + len(REPORT_DETAILS))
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
    supplement = get_record(conn, case_id, 'report_checklist:' + registered['id']) if registered else None
    if supplement:
        version_parts.append(supplement['id'])
    # Discrepancies and supplements to the frozen registration change the report's inputs, so they change its version.
    supplements = [item for item in all_records(conn, case_id, 'registration_supplement')
                   if registered and item.get('registration_id') == registered['id']]
    if supplements:
        version_parts.append([item['id'] for item in supplements])
    evidence_view = case_evidence(conn, case_id) if EVIDENCE_ENABLED else None
    if evidence_view is not None:
        version_parts.append(evidence_view['revision'])
    version = digest(version_parts)
    state = {'graph': graph, 'registration': registered, 'plan': plan, 'steps': steps,
             'evidence': evidence, 'updates': updates, 'court_follow_up': follow_up, 'version': version,
             'checklist_supplement': supplement, 'supplements': supplements}
    if evidence_view is not None:
        state['evidence_review'] = draft_evidence_review(conn, case_id, state, evidence_view)
        state['evidence_revision'] = evidence_view['revision']
        state['evidence_status'] = evidence_view['status']
        state['accepted_facts'] = scoped_accepted_facts(conn, case_id, state)
    return state


def changed_dependencies(state):
    """What the report depends on that changed after registration: section findings per update, tasks an update
    touched, task prerequisites that no longer hold, and supplements to the registration."""
    changes = []
    for item in state['updates']:
        impact = item['impact'] or {}
        label = f"{item['kind']} {item['id'][:8]}"
        for change in impact.get('section_changes', []):
            changes.append({
                'kind': 'section', 'update_id': item['id'], 'update': label, 'section': change['section'],
                'before': change.get('before'), 'after': change.get('after'),
                'elements': [f"{e['id']}: {e.get('before') or 'not assessed'} → {e.get('after') or 'not assessed'}"
                             for e in change.get('elements', [])],
                'schedule': [f"{e['field'].replace('_', ' ')}: {e.get('before')} → {e.get('after')}"
                             for e in change.get('schedule_changes', [])],
                'exceptions': [f"{e['id']}: {e.get('before') or 'not raised'} → {e.get('after') or 'not raised'}"
                               for e in change.get('exception_changes', [])]})
        tasks = [f"{s['label']} · {s['reason']}"
                 for s in [*impact.get('affected_steps', []), *impact.get('suggested_steps', [])]]
        if tasks:
            changes.append({'kind': 'tasks', 'update_id': item['id'], 'update': label, 'steps': tasks})
    by_id = {step['id']: step for step in state['steps']}
    for step in state['steps']:
        status = (step['latest'] or {}).get('status')
        waiting = [by_id[key]['rule']['step'] for key in step.get('dependencies', [])
                   if key in by_id and (by_id[key]['latest'] or {}).get('status') != 'complete']
        name = step['rule']['step']
        if step.get('dependency_error'):
            changes.append({'kind': 'step_dependency', 'step': name,
                            'detail': 'A prerequisite is unavailable or circular.'})
        elif status == 'complete' and waiting:
            changes.append({'kind': 'step_dependency', 'step': name,
                            'detail': 'Completed, but these prerequisites are no longer complete: ' + ', '.join(waiting)})
        elif status == 'reopened':
            changes.append({'kind': 'step_dependency', 'step': name, 'detail': 'Reopened after completion.'})
    for item in state.get('supplements', []):
        changes.append({'kind': 'registration', 'supplement_id': item['id'], 'detail': item['detail'],
                        'fields': [f"{key}: {value['value']} (source: {value['source']})"
                                   for key, value in (item.get('corrections') or {}).items()]})
    return changes


def pinned_matrix(draft, findings=None):
    evidence = {f['provision']['id']: f for f in
                (draft.get('section_evidence', []) if findings is None else findings)}
    matrix = {}
    for section in draft['sections']:
        key = section['provision']['id']
        checklist = {key, *section['schedule'].get('checklist_provisions', [])}
        matrix[key] = [entry['rule'] for entry in evidence.get(key, {}).get('elements', [])
                       if entry['rule']['provision'] in checklist]
    return matrix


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
    matrix = pinned_matrix(registration['frozen_draft'])
    supplement = state.get('checklist_supplement')
    if supplement and supplement['kb_digest'] == fingerprint:
        matrix.update({key: rows for key, rows in supplement['matrix'].items()
                       if key in matrix and not matrix[key]})
    element_ids = {row['id'] for rows in matrix.values() for row in rows}
    requirements = [row for row in tables['procedure/evidence_requirements.jsonl']
                    if row['status'] == 'approved' and active(row, day)
                    and element_ids.intersection(row['applies_to_elements'])]
    template = candidates[0]
    return {'template': {**template, 'report_template': {
        **template['report_template'], 'fields': report_fields(template)}},
        'sections': sections, 'matrix': matrix, 'requirements': requirements}


def readiness(state, rules, body, *, details=None):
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
    evidence_blockers = report_evidence_blockers(state['graph'])
    if evidence_blockers:
        investigation.append('Resolve outstanding intake and claim review.')
        if details is not None:
            details.extend(evidence_blockers)
    if state.get('evidence_status') in ('pending', 'failed'):
        message = 'Finish or retry evidence extraction before approving the report.'
        investigation.append(message)
        if details is not None:
            details.append({'code': 'evidence_extraction', 'view': 'brief', 'target': None, 'role': 'officer',
                            'message': message})
    open_facts = state.get('evidence_review') or []
    if open_facts:
        investigation.append('Confirm or correct accepted evidence before relying on it in the report.')
    for fact in open_facts:
        message = (f"Evidence fact {fact['id'][:8]} · {fact['status'].replace('_', ' ')} · "
                   f"passage {fact['passage_id']} · document {fact['document_id']}")
        if details is not None:
            details.append({'code': 'evidence_fact', 'view': 'brief', 'target': 'fact-' + fact['id'],
                            'role': 'officer', 'message': message})
    known_updates = {item['id'] for item in state['updates']}
    if body.impact_dispositions.keys() - known_updates:
        raise HTTPException(422, 'Impact notes must refer to case updates.')
    if any(len(note) > 2000 for note in body.impact_dispositions.values()):
        raise HTTPException(422, 'Keep update disposition notes under 2,000 characters.')
    for item in state['updates']:
        impact = item['impact']
        if not impact or impact['status'] == 'verification_pending' or (
                item['kind'] == 'statement' and impact['graph_version'] != state['graph']['version']):
            investigation.append('Check what changed for ' + (  # v3: name the update, not its id
                'the statement of ' + item['reporter'] if item.get('reporter') else 'update ' + item['id'][:8]) +
                (' (last check incomplete)' if impact and impact['status'] == 'verification_pending' else '') +
                ' in Investigation.')
        elif impact['action'] in ('section_alteration_review', 'review_narrative', 'review_incident_link',
                                  'review_scope') and not (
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
    if details is not None:
        if not state['plan']:
            details.append({'code': 'plan_missing', 'message': 'Create the investigation plan.',
                            'view': 'investigation', 'target': '', 'role': 'officer'})
        for step in state['steps']:
            message = 'Resolve mandatory step: ' + step['rule']['step']
            if message in investigation:
                details.append({'code': 'investigation_step', 'message': message, 'view': 'investigation',
                                'target': step['id'], 'role': 'officer'})
        for item in state['updates']:
            if not item['impact'] or item['impact']['status'] == 'verification_pending' or (
                    item['kind'] == 'statement' and item['impact']['graph_version'] != state['graph']['version']):
                details.append({'code': 'impact_pending', 'message': 'Check what changed after this case update.',
                                'view': 'investigation', 'target': 'update-' + item['id'], 'role': 'officer'})
        for field in rules['template']['report_template']['fields']:
            message = 'Fill ' + field['label']
            if message in package:
                details.append({'code': 'report_field', 'message': message, 'view': 'chargesheet',
                                'target': field['id'], 'role': 'officer'})
        for section, rows in rules['matrix'].items():
            if not rows:
                details.append({'code': 'checklist_missing', 'view': 'chargesheet', 'target': 'report-checklist',
                                'role': 'legal', 'message': f'The registered FIR has no saved checklist for {section}.'})
        for key in sorted(expected):
            row = supplied.get(key)
            if not row or (body.disposition == 'charge_sheet' and row.status != 'supported'):
                details.append({'code': 'element_review', 'view': 'chargesheet',
                                'target': 'element-' + key[2], 'role': 'officer',
                                'message': f'Complete the element assessment for {key[0]} ({key[1]}).'})
    return {'investigation': investigation, 'package': package, 'assessment': assessment}


def scoped_passages(state):
    """Document and passage pairs tied to the registered incident, or None when unrestricted."""
    registration = state['registration']
    if not registration:
        return None
    incident = registration['frozen_draft'].get('incident')
    if not incident:
        return None
    allowed = set(incident['claim_ids'])
    for update in state['updates']:
        impact = update['impact'] or {}
        if (impact.get('relationship') == 'same_incident' and impact.get('status') != 'verification_pending'
                and impact.get('graph_version') == state['graph']['version']
                and impact.get('registration_id') == registration['id']):
            allowed.update(impact.get('claim_ids', []))
    candidates = {key: value for key, value in cleared(state['graph']).items() if key in allowed}
    return {(claim['document_id'], claim['passage_id']) for claim in candidates.values()}


def scoped_accepted_facts(conn, case_id, state):
    """Accepted evidence facts for draft report work, limited to the registered incident when one is set."""
    facts = evidence_facts(conn, case_id)
    if facts is None:
        return None
    passages = scoped_passages(state)
    if passages is None:
        return facts
    return [row for row in facts if (row['document_id'], row['passage_id']) in passages]


def draft_evidence_review(conn, case_id, state, evidence_view=None):
    """Machine or conflict facts in scope that are not yet accepted for drafting."""
    if not EVIDENCE_ENABLED:
        return []
    passages = scoped_passages(state)
    review = []
    view = evidence_view if evidence_view is not None else case_evidence(conn, case_id)
    for fact in view['facts']:
        if fact['status'] not in ('needs_review', 'conflict', 'stale'):
            continue
        if passages is not None and (fact['document_id'], fact['passage_id']) not in passages:
            continue
        review.append({
            'id': fact['id'], 'version': fact['version'], 'kind': fact['kind'], 'value': fact['value'],
            'status': fact['status'], 'document_id': fact['document_id'], 'passage_id': fact['passage_id'],
            'source': fact['source'], 'conflict': fact.get('conflict'),
        })
    return review


def report_evidence_blockers(graph):
    blockers = [
        {'code': 'service_pending' if item.get('service_pending') else 'passage_' + item['status'],
         'view': 'case', 'document_id': item['document_id'], 'target': item['passage_id'],
         'role': 'system' if item.get('service_pending') or item['status'] in
         ('queued', 'review', 'running', 'claim_queue', 'ocr_pending') else 'officer',
         'message': item['passage_id'] + (
             ' could not finish checking. Retry when the local models are ready.' if item.get('service_pending') else
             ' was left open. Open the passage to review the recorded decision.' if item['status'] == 'unresolved' else
             ' still needs its text or evidence checks completed.')}
        for item in graph['pending']
    ]
    for kind, items in (
        ('claim', (c for c in graph['claims'] if not c['handoff'] and
                   c.get('disposition') != 'other_account_preserved')),
        ('issue', (i for i in graph['issues'] if not i.get('decision') or i['decision']['action'] == 'unresolved')),
    ):
        blockers.extend({'code': kind + '_review', 'view': 'graph', 'target': item['id'], 'role': 'officer',
                         'message': item.get('name') or 'Review the account at ' + item['passage_id'] + '.'}
                        for item in items)
    return blockers


def latest(conn, case_id):
    return get_record(conn, case_id, 'police_report')


def reconcile_checklist(conn, case_id, state, rules, fingerprint):
    registration = state['registration']
    frozen = registration['frozen_draft']
    missing = [key for key, rows in rules['matrix'].items() if not rows]
    run = get_record(conn, case_id, 'analysis', frozen.get('run_id')) if frozen.get('run_id') else None
    if not missing or not run or run.get('kb_digest') != fingerprint:
        return {}
    recovered = pinned_matrix(frozen, run.get('findings', []))
    return {key: recovered[key] for key in missing if recovered[key]}


class ChecklistReview(Input):
    context_version: str = Field(min_length=64, max_length=64)
    action: Literal['recover', 'request_review'] = 'recover'


@router.post('/checklist', status_code=201)
def save_checklist(request: Request, case_id: str, body: ChecklistReview):
    if body.action == 'recover':
        require_approver(request)
    kb = release(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        state = context(conn, case_id)
        if body.context_version != state['version']:
            raise HTTPException(409, 'The case changed. Review the current checklist before saving.')
        rules = config(state, kb)
        matrix = reconcile_checklist(conn, case_id, state, rules, kb[1])
        registration = state['registration']
        if body.action == 'request_review':
            sections = [key for key, rows in rules['matrix'].items() if not rows]
            if not sections:
                raise HTTPException(409, 'The registered sections already have saved checklists.')
            kind = 'report_checklist_review:' + registration['id']
            existing = get_record(conn, case_id, kind)
            if existing and existing['sections'] == sections:
                return existing
            return save(conn, case_id, kind, {'sections': sections, 'registration_id': registration['id'],
                        'kb_digest': kb[1], 'officer': user(request), 'status': 'requested'})
        if not matrix:
            raise HTTPException(409, 'The original section analysis does not contain a recoverable checklist.')
        previous = state['checklist_supplement'] or {}
        return save(conn, case_id, 'report_checklist:' + registration['id'], {
            'registration_id': registration['id'], 'kb_digest': kb[1],
            'analysis_id': registration['frozen_draft']['run_id'], 'officer': user(request),
            'matrix': {**previous.get('matrix', {}), **matrix},
        })


def case_suggestions(conn, case_id, state, rules):
    brief = get_record(conn, case_id, 'case_brief') or {}
    fields = brief.get('fields', {})
    registration = state['registration']
    frozen = registration['frozen_draft']
    incident = frozen.get('incident')
    candidates = cleared(state['graph'])
    if incident:
        allowed = set(incident['claim_ids'])
        for update in state['updates']:
            impact = update['impact'] or {}
            if (impact.get('relationship') == 'same_incident' and impact.get('status') != 'verification_pending'
                    and impact.get('graph_version') == state['graph']['version']
                    and impact.get('registration_id') == registration['id']):
                allowed.update(impact.get('claim_ids', []))
        candidates = {key: value for key, value in candidates.items() if key in allowed}
    witness_documents = {claim['document_id'] for claim in candidates.values()}
    fir = 'Registered FIR ' + registration['id']
    suggestions = {}
    gaps = {}

    def add(key, value, source):
        if value is not None and str(value).strip():
            suggestions.setdefault(key, []).append((str(value).strip(), source))

    def brief_source(key):
        passage = brief.get('passages', {}).get(key)
        return f"Case brief {brief['id']} · {key}" + (f' · passage {passage}' if passage else '')

    def people(key):
        value = fields.get(key, {}).get('value', [])
        if isinstance(value, dict):
            value = value.get('people', [value])
        return [person for person in value if person.get('name')]

    def person_text(person):
        return ', '.join(str(part) for part in (
            person.get('rank'), person['name'], f"age {person['age']}" if person.get('age') else None,
            person.get('address'),
        ) if part)

    def arrest_from_brief(person):
        if isinstance(person.get('arrested'), bool):
            return person['arrested']
        # The imported form's document-wide arrest marker does not identify an accused.
        quote = fields.get('accused', {}).get('quote', '')
        name = re.escape(person['name'])
        statuses = {match.lower() == 'arrested' for match in re.findall(
            rf'^\s*{name}\s+was\s+(not arrested|arrested)[.!]?\s*$', quote, re.I | re.M)}
        statuses.update(match == 'છે' for match in re.findall(
            rf'^\s*{name}\s*ની\s+ધરપકડ\s+કરવામાં\s+આવી\s+(છે|નથી)[.।]?\s*$', quote, re.M))
        if len(statuses) == 1:
            return statuses.pop()
        return None

    add('fir_number', registration.get('fir_number'), fir)
    if 'fir_number' not in suggestions and fields.get('crime_number', {}).get('value'):
        add('fir_number', fields['crime_number']['value'], brief_source('crime_number'))
    add('fir_date', datetime.fromisoformat(registration['registered_at']).astimezone(IST).date(), fir)
    add('sections', ', '.join(item['provision']['id'] for item in frozen['sections']), fir)
    if 'sections' not in suggestions and brief.get('sections'):
        add('sections', ', '.join(item['label'] for item in brief['sections']), brief_source('sections'))
    # The frozen registration is read, never edited. Values from drafts known to be unreliable are left out, and a
    # later supplement's value is used with the supplement as its source.
    effective = effective_fields(frozen, state.get('supplements', []))
    fir_fields = {key: entry['value'] for key, entry in effective.items()}

    def fir_source(field_id):
        entry = effective.get(field_id, {})
        if entry.get('basis') == 'supplement':
            return f"Supplement {entry['supplement_id']} to {fir} · {entry['source']}"
        return fir

    add('police_station', fir_fields.get('FIR:FIELD:1'), fir_source('FIR:FIELD:1'))
    if 'police_station' not in suggestions and fields.get('police_station', {}).get('value'):
        add('police_station', fields['police_station']['value'], brief_source('police_station'))

    party_fields = {'complainant': 'FIR:FIELD:7', 'accused': 'FIR:FIELD:8'}
    for key in ('complainant', 'accused', 'witnesses', 'panch', 'investigated_by'):
        value = fir_fields.get(party_fields.get(key))
        add(key, value, fir_source(party_fields.get(key)))
        if key in suggestions:
            add('parties', f'{key.capitalize()} · {value.strip()}', fir)
            if key == 'accused':
                gaps.setdefault(key, []).append('Verify current identities, ages, addresses and arrest status')
            continue
        for person in people(key):
            value = person_text(person)
            if key == 'accused':
                arrested = arrest_from_brief(person)
                if isinstance(arrested, bool):
                    status = 'Arrested' if arrested else 'Not arrested'
                    add('arrest_status', f"{person['name']} · {status}", brief_source(key))
                    value += ' · ' + status
                for detail, present in (('age', person.get('age')), ('address', person.get('address')),
                                        ('arrest status', isinstance(arrested, bool))):
                    if not present:
                        gaps.setdefault(key, []).append(f"{person['name']} · {detail}")
                        if detail == 'arrest status':
                            gaps.setdefault('arrest_status', []).append(f"{person['name']} · arrest status")
            add(key, value, brief_source(key))
            if key in party_fields:
                add('parties', f'{key.capitalize()} · {value}', brief_source(key))

    for statement in conn.execute('SELECT document_id, reporter FROM witness_statements '
                                  'WHERE case_id=? ORDER BY rowid', (case_id,)):
        if not incident or statement['document_id'] in witness_documents:
            add('witnesses', statement['reporter'], f"Witness statement {statement['document_id']}")
    suggestions['persons_acquainted'] = suggestions.get('witnesses', []) + suggestions.get('panch', [])

    accepted = scoped_accepted_facts(conn, case_id, state)
    narrative_lines = {}
    if accepted is not None:
        claim_sources = {(item['document_id'], item['passage_id'], ' '.join(item['quote'].split()))
                         for item in state['graph']['claims']}
        additional_facts = [item for item in accepted if (
            item['document_id'], item['passage_id'], ' '.join(item['value'].split())) not in claim_sources]
        for row in fact_narrative(additional_facts, candidates, list(candidates), state['graph'], incident):
            passage = f"passage {row['passage_id']} · document {row['document_id']}"
            label = f"Accepted evidence · {passage}"
            if row['claim_ids']:
                label = f"Claim {row['claim_ids'][0]} · {label}"
            narrative_lines[(' '.join(row['text'].split()), label)] = None
    seen = set()
    for claim in candidates.values():
        quote = ' '.join(claim['quote'].split())
        signature = (claim['document_id'], claim['passage_id'], quote, claim['evidentiality'], claim.get('knowledge'))
        if signature in seen:
            continue
        seen.add(signature)
        passage = f"passage {claim['passage_id']} · document {claim['document_id']}"
        source = f"Claim {claim['id']} · {passage}"
        attribution = f"{claim['reporter']} states"
        if claim['evidentiality'] == 'reported':
            attribution = f"{claim['reporter']} reports information from {claim.get('knowledge') or 'an unspecified source'}"
        narrative_lines[(f'{attribution} “{quote}”', source)] = None
    if len(narrative_lines) > 6:
        gaps['brief_facts'] = ['Review additional cleared claims and accepted evidence']
    for line, source in list(narrative_lines)[:6]:
        add('brief_facts', line + f' [{source}].', source)
    suggestions['nature_of_information'] = suggestions.get('brief_facts', [])
    if 'brief_facts' in gaps:
        gaps['nature_of_information'] = gaps['brief_facts'].copy()

    arrest_references = []
    seizure_steps = set()
    for step in state['steps']:
        update = step['latest']
        if step['applicability'] != 'applies' or not update or update['status'] != 'complete':
            continue
        values = update['values']
        source = f"Investigation step {step['id']} · update {update['id']}"
        if step['rule']['legal_basis'] == 'BNSS:105' and values.get('seizure_list_ref'):
            add('property_seized', f"Seizure list {values['seizure_list_ref']}", source)
            gaps['property_seized'] = ['Describe the property and record its disposition']
            seizure_steps.add(step['id'])
        if step['rule']['legal_basis'] == 'BNSS:47' and values.get('arrest_memo_ref'):
            arrest_references.append(f"Arrest memo {values['arrest_memo_ref']} · {source}")
    for item in state['evidence']:
        source = f"Evidence register · exhibit {item['id']}"
        value = f"{item['filename']} ({item['kind']}, exhibit {item['id']})"
        if item['custody']:
            event = item['custody'][-1]
            value += f" · latest recorded holder {event['holder']} ({event['created_at']})"
            source += f" · custody entry {event['id']}"
        add('exhibits', value, source)
        if item['step_id'] in seizure_steps:
            add('property_seized', f"Seizure step attachment · {item['filename']}", source)

    result = {}
    for field in rules['template']['report_template']['fields']:
        key = field['id']
        lines, sources = [], []
        length = 0
        for value, source in suggestions.get(key, []):
            if value not in lines:
                length += len(value.encode('utf-16-le')) // 2 + bool(lines)
                if length > 4000:
                    gaps.setdefault(key, []).append('Review additional source material')
                    break
                lines.append(value)
            sources.append(source)
        value = '\n'.join(lines)
        if value:
            try:
                check_values([field], {key: value}, False)
            except HTTPException:
                value, sources = '', []
        if key == 'arrest_status':
            sources.extend(arrest_references)
        result[key] = {'value': value, 'sources': list(dict.fromkeys(sources)),
                       'gaps': gaps.get(key) or ([] if value else [field['label']])}
    return result


@router.get('/suggest')
def suggest(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        state = context(conn, case_id)
        current = latest(conn, case_id)
        suggestions = case_suggestions(conn, case_id, state, config(state, release(request)))
    saved = (current or {}).get('input', {}).get('fields', {})
    for key, entry in suggestions.items():
        if saved.get(key, '').strip():
            provenance = current.get('field_sources', {}).get(key, {'sources': [], 'gaps': []})
            entry.update(value=saved[key], saved=True, **provenance)
    payload = {'fields': suggestions, 'draft_id': current['id'] if current else None, 'context_version': state['version'],
               'conclusion_gap': not (current or {}).get('input', {}).get('conclusion', '').strip()}
    if EVIDENCE_ENABLED:
        payload['evidence_revision'] = state.get('evidence_revision')
        payload['accepted_facts'] = state.get('accepted_facts') or []
        payload['evidence_review'] = state.get('evidence_review') or []
    return payload


@router.get('')
def view(request: Request, case_id: str,
         print_version: Annotated[str | None, Query(pattern=r'^(latest|[a-f0-9]{32})$')] = None):
    if print_version is not None:
        return print_report(request, case_id, print_version)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        state = context(conn, case_id)
        current = latest(conn, case_id)
        approved = get_record(conn, case_id, 'police_report_approval')
        review = review_for(conn, case_id, current['id']) if current else None
        checklist_review = (get_record(conn, case_id, 'report_checklist_review:' + state['registration']['id'])
                            if state['registration'] else None)
        rules, blocked = None, None
        recovery, blockers = {}, []
        if state['registration']:
            try:
                kb = release(request)
                rules = config(state, kb)
                recovery = reconcile_checklist(conn, case_id, state, rules, kb[1])
            except HTTPException as error:
                blocked = error.detail
        if current and rules:
            try:
                current_readiness = readiness(state, rules, Draft.model_validate(current['input']), details=blockers)
            except HTTPException as error:
                current_readiness = None
                blocked = error.detail
                blockers = report_evidence_blockers(state['graph'])
        else:
            current_readiness = None
            blockers = report_evidence_blockers(state['graph']) if rules else []
    view = {'registered': bool(state['registration']), 'rules': rules, 'blocked': blocked,
            'blockers': blockers, 'current_readiness': current_readiness,
            'recoverable_checklists': recovery,
            'changed_dependencies': changed_dependencies(state),
            'checklist_review': checklist_review,
            'review': review, 'pilot': bool(request.app.state.pilot),
            'context_version': state['version'], 'draft': current, 'approval': approved,
            'claims': [{k: c[k] for k in ('id', 'quote', 'document_id', 'passage_id', 'reporter', 'handoff')}
                       for c in state['graph']['claims']],
            'evidence': state['evidence'], 'updates': [{'id': item['id'], 'kind': item['kind'],
                'action': item['impact']['action'] if item['impact'] else 'pending'} for item in state['updates']],
            'can_approve': not request.app.state.pilot or request.state.principal['role'] in ('approver', 'legal')}
    if EVIDENCE_ENABLED:
        view['evidence_revision'] = state.get('evidence_revision')
        view['accepted_facts'] = state.get('accepted_facts') or []
        view['evidence_review'] = state.get('evidence_review') or []
    return view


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
        suggestions = case_suggestions(conn, case_id, state, rules)
        field_sources = {}
        for key, value in body.fields.items():
            prior = (current or {}).get('field_sources', {}).get(key)
            prior_value = (current or {}).get('input', {}).get('fields', {}).get(key)
            suggested = suggestions[key]
            if prior and value == prior_value:
                field_sources[key] = prior
            elif suggested['sources'] and value == suggested['value']:
                field_sources[key] = {name: suggested[name] for name in ('sources', 'gaps')}
        return save(conn, case_id, 'police_report', {
            'input': body.model_dump(), 'context_version': state['version'], 'readiness': blockers,
            'field_sources': field_sources,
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
            'changed_dependencies': changed_dependencies(state),
            'registration_supplements': state['supplements'],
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
        verify_annexures(conn, case_id, draft)
        review = require_review(conn, case_id, draft, bool(request.app.state.pilot))
        return save(conn, case_id, 'police_report_approval', {
            'draft_id': draft['id'], 'draft_digest': digest(draft), 'officer': user(request),
            'supervisory_review': review,
            'report': draft,
        })


def print_report(request, case_id, version):
    # Keep the representation on the report route so it has the same role and case access.
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        if version == 'latest':
            report = latest(conn, case_id)
            approval = get_record(conn, case_id, 'police_report_approval')
            if not report or not approval or approval['draft_id'] != report['id']:
                approval = None
        else:
            approval = get_record(conn, case_id, 'police_report_approval', version)
            report = get_record(conn, case_id, 'police_report', version)
        if approval:
            report = approval['report']
        if not report:
            raise HTTPException(404, 'Saved report version not found.')
    checksum = digest(report)
    if approval and checksum != approval['draft_digest']:
        raise HTTPException(409, 'Report integrity check failed.')
    return HTMLResponse(report_html(report, approval, checksum))


def report_html(report, approval, checksum):
    def paragraph(value):
        return f'<p class="chargesheet-value">{escape(str(value or OFFICER_TO_COMPLETE))}</p>'

    def labeled(label, value):
        return f'<h3>{escape(label)}</h3>{paragraph(value)}'

    def source_list(items):
        if not items:
            return ''
        return '<ul class="chargesheet-source">' + ''.join(f'<li>{escape(item)}</li>' for item in items) + '</ul>'

    body = report['input']
    title = ('Insufficient evidence report' if body.get('disposition') == 'insufficient_evidence' else REPORT_TITLE)
    values = body['fields'].copy()
    references = report.get('field_sources', {}).copy()
    fir = report['fir_reference']
    for key, value in (
        ('fir_number', fir['number']),
        ('fir_date', datetime.fromisoformat(fir['registered_at']).astimezone(IST).date().isoformat()),
        ('sections', ', '.join(item['provision']['id'] for item in report['rules']['sections'])),
    ):
        if key not in values and value:
            values[key] = value
            references[key] = {'sources': ['Registered FIR ' + report['registration_id']]}
    fields = {field['id']: field['label'] for field in report_fields(report['rules']['template'])}

    def render_fields(keys):
        html = []
        for key in keys:
            if key not in fields:
                continue
            label = fields.pop(key)
            entry = references.get(key, {})
            html.append(labeled(label, values.get(key)) + source_list(entry.get('sources', [])))
            for gap in entry.get('gaps', []):
                html.append(f'<p class="chargesheet-source">{OFFICER_TO_COMPLETE} · {escape(gap)}</p>')
        return ''.join(html)

    def section(title, content):
        return f'<li><section><h2>{escape(title)}</h2>{content}</section></li>'

    assessment = []
    for subject in body['subjects']:
        reference, provision = subject['reference'], subject['section']
        assessment.append(labeled(f'{reference} · {provision}', subject['linkage']))
        assessment.append(paragraph('Incident claims · ' + ', '.join(subject['incident_claims'])))
        for row in body['elements']:
            if (row['subject'], row['section']) != (reference, provision):
                continue
            assessment.append(labeled(f"{row['element']} · {row['status']}", row['note']))
            assessment.append(source_list([
                label + ' · ' + ', '.join(row[key]) for key, label in (
                    ('supporting', 'Supporting claims'), ('contrary', 'Contrary claims'), ('exhibits', 'Exhibits'))
                if row[key]
            ]))

    annexures = [labeled(f"{item['filename']} · Exhibit {item['id']}", 'SHA-256 · ' + item['sha256'])
                 for item in report['annexure_index']]
    annexures.extend(labeled(key, ', '.join(ids)) for key, ids in body['requirement_exhibits'].items() if ids)
    annexures.extend(labeled(key, note) for key, note in body['requirement_exceptions'].items() if note)
    claims = [labeled(f"Claim {claim['id']} · passage {claim['passage_id']} · document {claim['document_id']}",
                      claim['quote']) for claim in report['claim_sources']]
    updates = [labeled(key, note) for key, note in body['impact_dispositions'].items()]
    changed = []
    for change in report.get('changed_dependencies', []):
        if change['kind'] == 'section':
            heading = f"{change['section']} · {change.get('before') or 'not assessed'} → {change.get('after') or 'not assessed'}"
            detail = [*change['elements'], *change['schedule'], *change['exceptions']]
            changed.append(labeled(f"After {change['update']}: {heading}",
                                   '; '.join(detail) or 'No element, schedule or exception detail recorded.'))
        elif change['kind'] == 'tasks':
            changed.append(f"<h3>{escape('After ' + change['update'] + ': tasks touched')}</h3>" + source_list(change['steps']))
        elif change['kind'] == 'step_dependency':
            changed.append(labeled(change['step'], change['detail']))
        else:
            changed.append(labeled('Supplement to the registered FIR', change['detail']) + source_list(change['fields']))
    disposition ={'charge_sheet': 'Charge-sheet', 'insufficient_evidence': 'Insufficient evidence report'}
    header = render_fields(('fir_number', 'police_station', 'fir_date', 'sections', 'investigated_by'))
    sections = [
        section('Parties', render_fields(('complainant', 'accused', 'parties'))),
        section('Brief facts', render_fields(('brief_facts', 'nature_of_information'))),
        section('Witnesses and panch', render_fields(('witnesses', 'persons_acquainted', 'panch'))),
        section('Offence and evidence assessment', render_fields(('offence_finding',)) + ''.join(assessment)),
        section('Arrest and custody of the accused', render_fields(('arrest_status', 'custody_status'))),
        section('Seized property, exhibits and custody', render_fields(('property_seized', 'exhibits', 'electronic_custody'))),
        section('Other report details', render_fields(list(fields))),
        section('Changed dependencies since registration', ''.join(changed) or '<p>No changed dependencies recorded.</p>'),
        section('Officer conclusion', paragraph(disposition[body['disposition']]) + paragraph(body['conclusion']) + ''.join(updates)),
        section('Annexure index and claim references', ''.join(annexures + claims) or '<p>No annexures or linked claims recorded.</p>'),
    ]
    status = 'APPROVED' if approval else 'DRAFT'
    approval_details = (paragraph(f"Approved by {approval['officer']} · {approval['created_at']}") if approval else '')
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title}</title><link rel="stylesheet" href="/assets/style.css"></head>'
        '<body class="chargesheet-print"><main><header>'
        f'<h1>{title}</h1><p class="chargesheet-status">{status}</p>'
        + paragraph(f"Version {report['id']} · {report['kind'].capitalize()} report · {report['created_at']}") +
        paragraph(f"Prepared by {report['officer']}") + approval_details + paragraph(f'Digest (SHA-256) · {checksum}') +
        f'{header}</header><ol class="chargesheet-sections">{"".join(sections)}</ol></main></body></html>'
    )


def verify_annexures(conn, case_id, report):
    for item in report['annexure_index']:
        row = conn.execute('SELECT original FROM investigation_evidence WHERE case_id=? AND id=?',
                           (case_id, item['id'])).fetchone()
        if not row or hashlib.sha256(row['original']).hexdigest() != item['sha256']:
            raise HTTPException(409, 'An annexure failed its integrity check.')


@router.get('/export/{approval_id}')
def export(request: Request, case_id: str, approval_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        approval = get_record(conn, case_id, 'police_report_approval', approval_id)
        if not approval:
            raise HTTPException(404, 'Approved report not found.')
        if digest(approval['report']) != approval['draft_digest']:
            raise HTTPException(409, 'Report integrity check failed.')
        verify_annexures(conn, case_id, approval['report'])
        save(conn, case_id, 'police_report_export', {'approval_id': approval_id, 'officer': user(request)})
    return JSONResponse(jsonable_encoder(approval), headers={
        'Content-Disposition': 'attachment; filename="spandan-police-report.json"',
    })
