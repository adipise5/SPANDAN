"""Versioned investigation plans, step forms and original evidence."""

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import PurePath
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import Field

from .accounts import can_open_case

from .claim_time import IST
from .component3 import accepted_facts, active
from .component3_api import Input, evidence_facts, get_record, release, save, snapshot
from .intake import MAX_UPLOAD
from .store import now

router = APIRouter(prefix='/api/cases/{case_id}/investigation')
EvidenceKind = Literal['document', 'photo', 'video', 'audio', 'other']


def install(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS case_access (
            case_id TEXT NOT NULL REFERENCES documents(id), principal TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('owner','member')), PRIMARY KEY(case_id, principal)
        );
        CREATE TABLE IF NOT EXISTS investigation_evidence (
            id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES documents(id),
            plan_id TEXT NOT NULL REFERENCES guidance_records(id), step_id TEXT NOT NULL,
            filename TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL,
            original BLOB NOT NULL, acquired_at TEXT NOT NULL, source TEXT NOT NULL,
            uploaded_by TEXT NOT NULL, uploaded_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS evidence_plan ON investigation_evidence(case_id, plan_id);
        CREATE TABLE IF NOT EXISTS evidence_custody (
            id INTEGER PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES investigation_evidence(id),
            actor TEXT NOT NULL, holder TEXT NOT NULL, action TEXT NOT NULL,
            note TEXT NOT NULL, created_at TEXT NOT NULL
        );
    """)


def can_access(conn, document_id, principal):
    return conn.execute("""
        SELECT 1 FROM case_access a WHERE a.principal=? AND a.case_id=COALESCE(
            (SELECT case_id FROM witness_statements WHERE document_id=?), ?
        )
    """, (principal, document_id, document_id)).fetchone() is not None


def user(request):
    return request.state.principal['id'] if request.app.state.pilot else 'demo-officer'


class Start(Input):
    jurisdiction: str | None = Field(default=None, max_length=120)


class Share(Input):
    principal: str = Field(min_length=1, max_length=100)
    action: Literal['grant', 'revoke']


class StepUpdate(Input):
    revision: str | None = Field(default=None, max_length=32)
    status: Literal['in_progress', 'blocked', 'submitted', 'complete', 'reopened']
    values: dict[str, str] = Field(default_factory=dict, max_length=50)
    note: str = Field(default='', max_length=2000)
    proof_confirmed: bool = False
    assignee: str | None = Field(default=None, max_length=100)


class Transfer(Input):
    holder: str = Field(min_length=1, max_length=120)
    expected_custody_id: int = Field(gt=0)
    note: str = Field(min_length=1, max_length=2000)


class Applicability(Input):
    applies: bool
    note: str = Field(min_length=1, max_length=2000)


PLAN_SCHEMA = 2
ARREST_BASIS = re.compile(r'^BNSS:(?:35|43|46|47|48)(?!\d)')
ARREST_WORDS = re.compile(r'\barrest', re.I)
GAP_STATUSES = ('missing', 'verification_unavailable')
# Discretionary leads come from accepted evidence facts of these kinds (contract: kind, value, source, document_id,
# passage_id, status). They are suggestions the officer may pursue, not legal requirements.
LEADS = {
    'vehicle': 'Trace vehicle {value} through registration, toll and camera records',
    'mobile': 'Obtain subscriber details and call records for {value}',
    'imei': 'Request the handset history for IMEI {value}',
    'bank_account': 'Request account statements for {value}',
    'cctv': 'Collect and preserve the camera footage at {value}',
}


def is_arrest_task(rule):
    return bool(ARREST_WORDS.search(rule.get('step') or '') or ARREST_BASIS.match(rule.get('legal_basis') or ''))


def source_authority(rule):
    return {'tier': rule.get('authority_tier'), 'status': rule.get('status'),
            'sources': [f"{s['source_id']} · {s['locator']}" for s in rule.get('sources', [])]}


def trigger_text(trigger, value):
    if trigger == 'always' and value is True:
        return 'Applies to every registered case'
    if trigger == 'max_punishment_years_gte':
        return f'Applies when a registered section carries {value} years or more'
    return f'Applies when {trigger.replace("_", " ")} is {value}'


def synthetic_rule(rule_id, step, instructions, *, sources, status, tier, applies_to, trigger):
    """A rule-shaped record for a task that no KB procedure rule defines (an element gap or a lead), so that every
    consumer of a plan step reads one shape."""
    return {'id': rule_id, 'step': step, 'applies_to': applies_to, 'mandatory': False, 'sources': sources,
            'status': status, 'authority_tier': tier, 'legal_basis': None, 'responsible_rank': None,
            'deadline': None, 'trigger': trigger, 'proof_of_completion': ['Record what was done and where it is kept.'],
            'investigation': {'jurisdiction': None, 'requires_confirmation': False, 'due_days_after_registration': None,
                              'prerequisites': [], 'attachment_kinds': [], 'instructions': instructions,
                              'fields': [{'id': 'outcome', 'label': 'What was found', 'kind': 'text', 'required': False}]}}


def element_gap_steps(registration):
    """One task per checklist element the registration's section analysis could not support."""
    frozen = registration['frozen_draft']
    steps = {}
    for finding in frozen.get('section_evidence', []):
        section = finding['provision']['id']
        for item in finding.get('elements', []):
            if item['status'] not in GAP_STATUSES:
                continue
            element = item['rule']
            key = 'GAP:' + section + ':' + element['id']
            wording = element.get('question_if_missing') or element['element']
            rule = synthetic_rule(
                key, 'Establish: ' + element['element'], wording, sources=element.get('sources', []),
                status=element.get('status') or 'draft', tier=element.get('authority_tier'), applies_to=[section],
                trigger={'type': 'element_not_supported', 'value': element['id']})
            steps[key] = {'id': key, 'rule': rule, 'origin': 'element_gap', 'discretionary': False,
                          'reason': f'{section}: no checked statement supported this element when the FIR was registered.',
                          'trigger': {'type': 'element_not_supported', 'value': element['id'],
                                      'description': f"Element status was {item['status'].replace('_', ' ')}"},
                          'provenance': {'analysis_id': frozen.get('run_id'), 'section': section,
                                         'element': element['id'], 'registration_id': registration['id']},
                          'source_authority': source_authority(rule), 'draft_status': rule['status'],
                          'due': None, 'dependency_error': False, 'category': 'gap', 'applicability': 'applies'}
    return steps


def lead_steps(facts, registration):
    """Discretionary leads from accepted evidence facts. The officer decides whether each applies."""
    steps = {}
    for fact in accepted_facts(facts):
        template = LEADS.get(fact['kind'])
        if not template:
            continue
        key = f"LEAD:{fact['kind']}:{fact['value']}"
        if key in steps:
            continue
        trigger = {'type': 'evidence_fact', 'value': fact['kind'],
                   'description': f"Accepted {fact['kind']} fact: {fact['value']}"}
        rule = synthetic_rule(
            key, template.format(value=fact['value']),
            'Discretionary lead from accepted evidence. The law does not require it; decide whether it is worth pursuing.',
            sources=[], status='discretionary', tier=None, applies_to=[], trigger=trigger)
        steps[key] = {'id': key, 'rule': rule, 'origin': 'lead', 'discretionary': True,
                      'reason': 'A lead from accepted evidence. The officer decides whether to pursue it.',
                      'trigger': trigger,
                      'provenance': {'fact': fact, 'document_id': fact['document_id'], 'passage_id': fact['passage_id'],
                                     'registration_id': registration['id']},
                      'source_authority': {'tier': None, 'status': 'discretionary', 'sources': [fact['source']]},
                      'draft_status': 'discretionary', 'due': None, 'dependency_error': False, 'category': 'lead',
                      'applicability': 'needs_confirmation'}
    return steps


def plan_steps(rules, registration, jurisdiction, *, facts=None, arrest_evidenced=False):
    """The investigation plan's tasks: KB procedure rules triggered by the registration, then element gaps from its
    section analysis, then discretionary leads from accepted evidence facts.

    Every task carries its origin, trigger, provenance, source authority and draft status. A task about arrest
    stays conditional (applicability needs confirmation) until arrest evidence is recorded."""
    registered = datetime.fromisoformat(registration['registered_at']).astimezone(IST)
    sections = {s['provision']['id']: s['schedule'] for s in registration['frozen_draft']['sections']}
    steps = {}
    for rule in rules:
        spec = rule.get('investigation')
        if not spec or not active(rule, registered.date()):
            continue
        targets = sorted(set(rule['applies_to']) & sections.keys())
        if rule['applies_to'] and not targets:
            continue
        if spec['jurisdiction'] and jurisdiction and spec['jurisdiction'] != jurisdiction:
            continue
        trigger, value = rule['trigger']['type'], rule['trigger']['value']
        reason = 'Registered sections: ' + ', '.join(targets) if targets else trigger_text(trigger, value)
        needs_confirmation = bool(spec['requires_confirmation'] or (spec['jurisdiction'] and not jurisdiction))
        met = None
        if trigger == 'always' and value is True:
            met = True
        elif trigger == 'max_punishment_years_gte' and type(value) in (int, float):
            values = [sections[k]['max_years'] for k in (targets or sections)]
            if any(n is not None and n >= value for n in values):
                met = True
            elif values and all(n is not None for n in values):
                continue
            else:
                needs_confirmation = True
        else:
            needs_confirmation = True
        conditional = is_arrest_task(rule) and not arrest_evidenced
        if conditional:
            needs_confirmation = True
            reason += '. Conditional: no arrest or arrest ground is recorded, so this applies only if one is'
        if needs_confirmation:
            reason += '. Applicability needs confirmation.'
        days = spec['due_days_after_registration']
        due = (registered + timedelta(days=days)).isoformat() if days is not None and not needs_confirmation else None
        steps[rule['id']] = {'id': rule['id'], 'rule': rule, 'reason': reason, 'due': due,
                             'dependency_error': False, 'origin': 'kb_task', 'discretionary': False,
                             'trigger': {'type': trigger, 'value': value, 'met': met,
                                         'description': trigger_text(trigger, value),
                                         **({'conditional_on': 'arrest_evidence'} if conditional else {})},
                             'provenance': {'rule_id': rule['id'], 'registration_id': registration['id'],
                                            'sections': targets},
                             'source_authority': source_authority(rule), 'draft_status': rule.get('status'),
                             'category': 'case-specific' if targets else 'general',
                             'applicability': 'needs_confirmation' if needs_confirmation else 'applies'}
    steps.update(element_gap_steps(registration))
    steps.update(lead_steps(facts, registration))
    # Unavailable prerequisites are visible rather than silently dropped.
    for key, step in steps.items():
        def check(identifier, visited):
            if identifier in visited or identifier not in steps:
                return False
            return all(check(parent, {*visited, identifier})
                       for parent in steps[identifier]['rule']['investigation']['prerequisites'])

        if not check(key, set()):
            step.update(applicability='needs_confirmation', due=None, dependency_error=True)
            step['reason'] += ' A prerequisite is unavailable or circular.'
    stable = lambda key: hashlib.sha256(key.encode()).hexdigest()[:24]
    for key, step in steps.items():
        step['id'] = stable(key)
        step['dependencies'] = [stable(parent) for parent in step['rule']['investigation']['prerequisites']]
    return sorted(steps.values(), key=lambda item: (item['due'] is None, item['due'] or '', item['rule']['id']))


def normalize_plan(plan, worked=()):
    """Give a plan saved before plan schema 2 the fields newer code reads, without changing what was recorded.

    Missing origin, trigger, provenance, authority and draft status are derived from each step's own rule. A legacy
    arrest task nobody has worked on is made conditional, as new plans make it; one with recorded work is left as it
    was so that work is not stranded."""
    if not plan:
        return plan
    legacy = (plan.get('plan_schema') or 0) < PLAN_SCHEMA
    for step in plan['steps']:
        rule = step['rule']
        trigger = rule.get('trigger') or {}
        step.setdefault('origin', 'kb_task')
        step.setdefault('discretionary', False)
        step.setdefault('trigger', {'type': trigger.get('type'), 'value': trigger.get('value'),
                                    'description': trigger_text(trigger.get('type') or '', trigger.get('value'))})
        step.setdefault('provenance', {'rule_id': rule.get('id'), 'registration_id': plan.get('registration_id')})
        step.setdefault('source_authority', source_authority(rule))
        step.setdefault('draft_status', rule.get('status'))
        if legacy and step['origin'] == 'kb_task' and is_arrest_task(rule) and step['id'] not in worked \
                and step['applicability'] == 'applies':
            step.update(applicability='needs_confirmation', due=None)
            step['trigger'] = {**step['trigger'], 'conditional_on': 'arrest_evidence'}
            step['reason'] += ' Conditional: saved before arrest tasks depended on arrest evidence; confirm it applies.'
    plan['legacy'] = legacy
    return plan


def current_plan(conn, case_id):
    plan = get_record(conn, case_id, 'investigation_plan')
    if plan and (plan.get('plan_schema') or 0) < PLAN_SCHEMA:
        plan = normalize_plan(plan, set(history(conn, case_id, plan['id'])))
    elif plan:
        plan = normalize_plan(plan)
    return plan


def plan_step(conn, case_id, plan_id, step_id):
    plan = current_plan(conn, case_id)
    step = next((s for s in plan['steps'] if s['id'] == step_id), None) if plan and plan['id'] == plan_id else None
    if step is None:
        raise HTTPException(404, 'Investigation step not found.')
    return step


def history(conn, case_id, plan_id):
    updates = {}
    for row in conn.execute("""SELECT id, body, created_at FROM guidance_records
                               WHERE case_id=? AND kind='investigation_step' ORDER BY rowid""", (case_id,)):
        record = json.loads(row['body'])
        if record['plan_id'] == plan_id:
            updates.setdefault(record['step_id'], []).append({**record, 'id': row['id'], 'created_at': row['created_at']})
    return updates


def applicability(conn, case_id, plan_id, step):
    record = get_record(conn, case_id, 'investigation_applicability:' + plan_id + ':' + step['id'])
    if record:
        return 'applies' if record['applies'] else 'does_not_apply'
    return step['applicability']


def evidence_for_plan(conn, case_id, plan_id):
    items = conn.execute("""
        SELECT id, step_id, filename, kind, sha256, length(original) AS size, acquired_at, source,
               uploaded_by, uploaded_at FROM investigation_evidence WHERE case_id=? AND plan_id=?
        ORDER BY uploaded_at, id
    """, (case_id, plan_id))
    return [{**dict(row), 'custody': [dict(event) for event in conn.execute(
        'SELECT * FROM evidence_custody WHERE evidence_id=? ORDER BY id', (row['id'],)
    )]} for row in items]


@router.get('')
def view(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        snapshot(conn, case_id)
        registration = get_record(conn, case_id, 'registration')
        plan = current_plan(conn, case_id)
        if plan:
            for step in plan['steps']:
                step['applicability'] = applicability(conn, case_id, plan['id'], step)
                if step['applicability'] == 'applies' and step['due'] is None:
                    days = step['rule']['investigation']['due_days_after_registration']
                    if days is not None:
                        step['due'] = (datetime.fromisoformat(registration['registered_at']).astimezone(IST)
                                       + timedelta(days=days)).isoformat()
        access = [dict(row) for row in conn.execute('SELECT principal, role FROM case_access WHERE case_id=?', (case_id,))]
        return {'registration': registration['fir_number'] if registration else None, 'plan': plan,
                'registration_source': (registration.get('source') or 'approved_draft') if registration else None,
                'registration_discrepancies': registration.get('discrepancies', []) if registration else [],
                'legacy_plan': bool(plan and plan.get('legacy')),
                'history': history(conn, case_id, plan['id']) if plan else {},
                'evidence': evidence_for_plan(conn, case_id, plan['id']) if plan else [],
                'can_share': any(a['principal'] == user(request) and a['role'] == 'owner' for a in access),
                'can_complete': not request.app.state.pilot or request.state.principal['role'] in ('approver', 'legal'),
                'access': access}


@router.post('/plan', status_code=201)
def create_plan(request: Request, case_id: str, body: Start):
    store = request.app.state.store
    with store.connection() as conn:
        registration = get_record(conn, case_id, 'registration')
    if not registration:
        raise HTTPException(409, 'Record FIR registration before starting an investigation plan.')
    version, fingerprint, tables = release(request)
    if registration['frozen_draft']['kb_digest'] != fingerprint:
        raise HTTPException(409, 'Load the reviewed KB version used for this registration.')
    with store.connection() as conn:
        facts = evidence_facts(conn, case_id)
        brief = get_record(conn, case_id, 'case_brief') or {}
    people = (((brief.get('fields') or {}).get('accused') or {}).get('value') or {}).get('people') or []
    arrest_evidenced = (any(f['kind'] == 'arrest' for f in accepted_facts(facts))
                        or any(isinstance(p, dict) and p.get('arrested') is True for p in people))
    steps = plan_steps(tables['procedure/procedure_rules.jsonl'], registration, body.jurisdiction,
                       facts=facts, arrest_evidenced=arrest_evidenced)
    if not steps:
        raise HTTPException(409, 'No configured investigation rules apply. Review the KB scope.')
    with store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if current_plan(conn, case_id):
            raise HTTPException(409, 'The investigation already has a plan.')
        return save(conn, case_id, 'investigation_plan', {
            'registration_id': registration['id'], 'kb_version': version, 'kb_digest': fingerprint,
            'jurisdiction': body.jurisdiction, 'steps': steps, 'created_by': user(request),
            'plan_schema': PLAN_SCHEMA, 'registration_source': registration.get('source', 'approved_draft'),
            'evidence_facts_available': facts is not None,
        })


@router.post('/access')
def change_access(request: Request, case_id: str, body: Share):
    pilot = request.app.state.pilot
    if not pilot:
        raise HTTPException(409, 'Case membership is available in pilot mode.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        owner = conn.execute('SELECT 1 FROM case_access WHERE case_id=? AND principal=? AND role=\'owner\'',
                             (case_id, user(request))).fetchone()
        if not owner:
            raise HTTPException(403, 'Only the case owner can change membership.')
        target = pilot.principal(body.principal, conn)
        station = conn.execute('SELECT station FROM case_stations WHERE case_id=?', (case_id,)).fetchone()
        if body.action == 'grant' and (not target or body.principal == user(request) or target['role'] == 'admin'
                or (target['role'] == 'officer' and target['station'] != (station['station'] if station else None))):
            raise HTTPException(422, 'Choose an active reviewer or another IO from this case’s police station.')
        if body.action == 'grant':
            conn.execute("INSERT OR IGNORE INTO case_access VALUES (?, ?, 'member')", (case_id, body.principal))
        else:
            holder = conn.execute("""
                SELECT 1 FROM investigation_evidence e JOIN evidence_custody c ON c.evidence_id=e.id
                WHERE e.case_id=? AND c.holder=? AND c.id=(
                    SELECT MAX(last.id) FROM evidence_custody last WHERE last.evidence_id=e.id
                )
            """, (case_id, body.principal)).fetchone()
            if holder:
                raise HTTPException(409, 'Transfer the member’s evidence custody before revoking access.')
            conn.execute("DELETE FROM case_access WHERE case_id=? AND principal=? AND role='member'",
                         (case_id, body.principal))
        return save(conn, case_id, 'case_access_change', {**body.model_dump(), 'officer': user(request)})


def check_values(fields, values, required):
    by_id = {field['id']: field for field in fields}
    if set(values) - by_id.keys():
        raise HTTPException(422, 'Use fields defined by this step.')
    for key, field in by_id.items():
        value = values.get(key, '')
        if required and field['required'] and not value:
            raise HTTPException(422, f"Fill {field['label']} before submitting.")
        if not value:
            continue
        try:
            if len(value) > 4000:
                raise ValueError
            if field['kind'] == 'date' and date.fromisoformat(value).isoformat() != value:
                raise ValueError
            if field['kind'] == 'integer':
                int(value)
            if field['kind'] == 'confirmation' and value not in ('yes', 'no'):
                raise ValueError
        except ValueError:
            raise HTTPException(422, f"Invalid value for {field['label']}.") from None


@router.post('/plans/{plan_id}/steps/{step_id}/applicability', status_code=201)
def review_applicability(request: Request, case_id: str, plan_id: str, step_id: str, body: Applicability):
    if request.app.state.pilot and request.state.principal['role'] not in ('approver', 'legal'):
        raise HTTPException(403, 'A pilot approver must resolve applicability.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        step = plan_step(conn, case_id, plan_id, step_id)
        if applicability(conn, case_id, plan_id, step) != 'needs_confirmation':
            raise HTTPException(409, 'The step has already been resolved.')
        if body.applies and step['dependency_error']:
            raise HTTPException(409, 'Correct the unavailable or circular prerequisites first.')
        return save(conn, case_id, 'investigation_applicability:' + plan_id + ':' + step_id,
                    {**body.model_dump(), 'officer': user(request)})


@router.post('/plans/{plan_id}/steps/{step_id}', status_code=201)
def update_step(request: Request, case_id: str, plan_id: str, step_id: str, body: StepUpdate):
    if (request.app.state.pilot and request.state.principal['role'] == 'legal'
            and body.status not in ('complete', 'reopened')):
        raise HTTPException(403, 'An assigned IO must record investigation work.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        step = plan_step(conn, case_id, plan_id, step_id)
        updates = history(conn, case_id, plan_id)
        previous = updates.get(step_id, [None])[-1]
        if body.revision != (previous['id'] if previous else None):
            raise HTTPException(409, 'The step changed. Refresh before saving.')
        if applicability(conn, case_id, plan_id, step) != 'applies':
            raise HTTPException(409, 'This step needs applicability review before work can be recorded.')
        if previous and previous['status'] == 'complete' and body.status != 'reopened':
            raise HTTPException(409, 'Reopen the step before making changes.')
        if body.status == 'reopened' and (not previous or previous['status'] != 'complete' or not body.note):
            raise HTTPException(422, 'Reopening a completed step requires a reason.')
        spec = step['rule']['investigation']
        values = {key: value.strip() for key, value in body.values.items()}
        assignee = body.assignee or (previous or {}).get('assignee') or user(request)
        if request.app.state.pilot:
            if request.state.principal['role'] == 'legal' and assignee != (previous or {}).get('assignee'):
                raise HTTPException(403, 'An assigned IO must change the step assignment.')
            target = request.app.state.pilot.principal(assignee, conn)
            if not target or target['role'] not in ('officer', 'approver') or not can_open_case(conn, case_id, target):
                raise HTTPException(422, 'The assigned officer needs access to this case.')
        ready = body.status in ('submitted', 'complete')
        check_values(spec['fields'], values, ready)
        if ready:
            if any(updates.get(key, [{}])[-1].get('status') != 'complete' for key in step['dependencies']):
                raise HTTPException(409, 'Complete the prerequisite steps first.')
            kinds = {row['kind'] for row in conn.execute('''
                SELECT kind FROM investigation_evidence WHERE case_id=? AND plan_id=? AND step_id=?
            ''', (case_id, plan_id, step_id))}
            if not body.proof_confirmed or set(spec['attachment_kinds']) - kinds:
                raise HTTPException(422, 'Confirm completion criteria and attach the required evidence.')
        if body.status in ('complete', 'reopened') and request.app.state.pilot:
            if request.state.principal['role'] not in ('approver', 'legal'):
                raise HTTPException(403, 'A pilot approver must complete or reopen this step.')
            if body.status == 'complete' and (not previous or previous['status'] != 'submitted'
                                              or previous['values'] != values):
                raise HTTPException(409, 'Approve the submitted field values. Resubmit changes first.')
        if body.status == 'reopened':
            # Reopen completed dependants first so their completion remains valid.
            plan = current_plan(conn, case_id)
            if any(step_id in item['dependencies']
                   and updates.get(item['id'], [{}])[-1].get('status') == 'complete' for item in plan['steps']):
                raise HTTPException(409, 'Reopen completed dependent steps first.')
        return save(conn, case_id, 'investigation_step', {
            **body.model_dump(), 'assignee': assignee, 'values': values, 'plan_id': plan_id,
            'step_id': step_id, 'officer': user(request),
        })


@router.post('/plans/{plan_id}/steps/{step_id}/evidence', status_code=201)
def upload(request: Request, case_id: str, plan_id: str, step_id: str, file: UploadFile = File(),
           kind: EvidenceKind = Form(), acquired_at: datetime = Form(), source: str = Form(min_length=1, max_length=1000)):
    payload = file.file.read(MAX_UPLOAD + 1)
    if not payload or len(payload) > MAX_UPLOAD:
        raise HTTPException(413 if payload else 422, 'Attach a non-empty file up to 10 MB.')
    filename = PurePath((file.filename or '').replace('\\', '/')).name
    if not filename or len(filename) > 255 or not source.strip() or acquired_at.utcoffset() is None:
        raise HTTPException(422, 'Supply a filename, acquisition source and time with a time zone.')
    if acquired_at > datetime.now(timezone.utc):
        raise HTTPException(422, 'Acquisition time cannot be in the future.')
    identifier, checksum, stamp = uuid4().hex, hashlib.sha256(payload).hexdigest(), now()
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        step = plan_step(conn, case_id, plan_id, step_id)
        state = history(conn, case_id, plan_id).get(step_id, [{}])[-1]
        if applicability(conn, case_id, plan_id, step) != 'applies' or state.get('status') in ('complete', 'submitted'):
            raise HTTPException(409, 'The step is held, submitted or complete. Return it to work before attaching evidence.')
        conn.execute('INSERT INTO investigation_evidence VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     (identifier, case_id, plan_id, step_id, filename, kind, checksum, payload,
                      acquired_at.isoformat(), source.strip(), user(request), stamp))
        conn.execute('INSERT INTO evidence_custody VALUES (NULL, ?, ?, ?, ?, ?, ?)',
                     (identifier, user(request), user(request), 'received', source.strip(), stamp))
        update = save(conn, case_id, 'officer_update', {'kind': 'attachment', 'evidence_id': identifier,
                      'plan_id': plan_id, 'step_id': step_id, 'officer': user(request)})
    return {'id': identifier, 'sha256': checksum, 'update_id': update['id']}


@router.post('/evidence/{evidence_id}/custody', status_code=201)
def transfer(request: Request, case_id: str, evidence_id: str, body: Transfer):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        previous = conn.execute('''SELECT c.* FROM evidence_custody c JOIN investigation_evidence e ON e.id=c.evidence_id
                                    WHERE e.case_id=? AND e.id=? ORDER BY c.id DESC LIMIT 1''',
                                (case_id, evidence_id)).fetchone()
        if not previous:
            raise HTTPException(404, 'Evidence not found.')
        if previous['id'] != body.expected_custody_id:
            raise HTTPException(409, 'Custody changed. Refresh before recording another transfer.')
        if request.app.state.pilot and previous['holder'] != user(request):
            raise HTTPException(403, 'Only the recorded holder can record the next transfer.')
        if request.app.state.pilot:
            target = request.app.state.pilot.principal(body.holder, conn)
            if not target or target['role'] not in ('officer', 'approver') or not can_open_case(conn, case_id, target):
                raise HTTPException(422, 'The new holder must be an assigned officer.')
        event = conn.execute('INSERT INTO evidence_custody VALUES (NULL, ?, ?, ?, ?, ?, ?)',
                             (evidence_id, user(request), body.holder, 'transferred', body.note, now()))
        return {'id': event.lastrowid}


@router.get('/evidence/{evidence_id}')
def download(request: Request, case_id: str, evidence_id: str):
    with request.app.state.store.connection() as conn:
        row = conn.execute('SELECT * FROM investigation_evidence WHERE case_id=? AND id=?',
                           (case_id, evidence_id)).fetchone()
        if row is None:
            raise HTTPException(404, 'Evidence not found.')
        if hashlib.sha256(row['original']).hexdigest() != row['sha256']:
            raise HTTPException(409, 'Stored evidence failed its integrity check.')
        save(conn, case_id, 'evidence_download', {'evidence_id': evidence_id, 'officer': user(request)})
    return Response(row['original'], media_type='application/octet-stream',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(row['filename'], safe='')})
