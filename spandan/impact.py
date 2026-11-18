"""Officer updates and evidence-linked impact review."""

import json
import os
from datetime import date
from pathlib import PurePath
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from pydantic import Field

from .component3 import POSSIBLE, analyze, cleared
from .component3_api import Input, Run, bind_incident, get_record, kb_release, save, snapshot
from .intake import MAX_UPLOAD, IntakeError, UploadLanguage, extract, segment
from .investigation import current_plan, plan_step, plan_steps, user

router = APIRouter(prefix='/api/cases/{case_id}/investigation')
# Claims rechecked in one impact pass. The section verifier itself reads at most 24 claims, so a higher setting would
# only claim more coverage than was checked.
IMPACT_LIMIT = max(1, min(24, int(os.environ.get('SPANDAN_IMPACT_LIMIT', '24'))))
IMPACT_VERSION = 'impact-v3.1'


class Check(Input):
    relationship: Literal['same_incident', 'different_incident', 'attachment_only']
    reason: str = Field(min_length=1, max_length=2000)


def records(conn, case_id):
    return [{**json.loads(row['body']), 'id': row['id'], 'created_at': row['created_at']}
            for row in conn.execute("""SELECT id, created_at, body FROM guidance_records
                                       WHERE case_id=? AND kind='officer_update' ORDER BY rowid DESC""", (case_id,))]


def source_state(graph, document_id):
    if not document_id:
        return 'attachment_only'
    if any(p['document_id'] == document_id for p in graph['pending']):
        return 'pending_verification'
    candidates = [c for c in graph['claims'] if c['document_id'] == document_id]
    issues = [i for i in graph['issues'] if i.get('evidence', {}).get('document_id') == document_id
              and (not i.get('decision') or i['decision']['action'] == 'unresolved')]
    if issues or not candidates or any(not c['handoff'] and c.get('disposition') != 'other_account_preserved'
                                       for c in candidates):
        return 'needs_claim_review'
    return 'cleared'


@router.get('/updates')
def view_updates(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        return [{**row, 'source_status': source_state(graph, row.get('document_id')),
                 'current_graph_version': graph['version'],
                 'impact': get_record(conn, case_id, 'update_impact:' + row['id'])}
                for row in records(conn, case_id)]


@router.post('/statements', status_code=202)
def statement(request: Request, case_id: str, file: UploadFile = File(),
              reporter: str = Form(min_length=1, max_length=100),
              note: str = Form(min_length=1, max_length=2000),
              source_language: UploadLanguage = Form(''),
              officer_language: Literal['en', 'hi', 'gu'] = Form('en'),
              plan_id: str = Form('', max_length=32), step_id: str = Form('', max_length=24),
              evidence_id: str = Form('', max_length=32), statement_date: date | None = Form(None)):
    store = request.app.state.store
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, 'The upload limit is 10 MB.')
    filename = PurePath((file.filename or '').replace('\\', '/')).name
    if not filename or len(filename) > 255 or not reporter.strip() or not note.strip():
        raise HTTPException(422, 'Provide a valid file, reporter and reason for this statement.')
    if bool(plan_id) != bool(step_id):
        raise HTTPException(422, 'Provide both the plan and step identifiers.')
    try:
        scanned_pages = set()
        blocks = extract(filename, data, scanned_pages=scanned_pages, language=source_language, defer_ocr=True)
        passages = segment(blocks, scanned_pages=scanned_pages)
        if not 1 <= len(passages) <= 250:
            raise IntakeError('A statement must contain between 1 and 250 passages.')
    except IntakeError as error:
        raise HTTPException(422, str(error)) from error

    def link(conn, document_id):
        # The statement and its update link commit together, before either worker sees it.
        graph = snapshot(conn, case_id)
        if plan_id:
            plan_step(conn, case_id, plan_id, step_id)
        if evidence_id:
            evidence = conn.execute('SELECT plan_id, step_id FROM investigation_evidence WHERE case_id=? AND id=?',
                                    (case_id, evidence_id)).fetchone()
            if not evidence or (plan_id and (plan_id, step_id) != (evidence['plan_id'], evidence['step_id'])):
                raise HTTPException(422, 'The exhibit must belong to this case and step.')
        save(conn, case_id, 'officer_update', {
            'kind': 'statement', 'document_id': document_id, 'reporter': reporter.strip(), 'note': note.strip(),
            'officer': user(request), 'plan_id': plan_id or None, 'step_id': step_id or None,
            'evidence_id': evidence_id or None, 'graph_version_on_upload': graph['version'],
        })

    doc_id = store.create(filename, data, '', 'deferred', officer_language, blocks, passages, case_id,
                          reporter.strip(), source_language or None, on_create=link,
                          statement_date=statement_date, defer_ocr=True)
    return {'document_id': doc_id}


def comparison(baseline, assessment, accepted):
    previous = {f['provision']['id']: f for f in baseline.get('findings', [])}
    current = {f['provision']['id']: f for f in assessment['findings']}
    changes = []
    for key in sorted(set(previous) | set(current) | accepted):
        before, after = previous.get(key), current.get(key)
        old = before['outcome'] if before else None
        new = after['outcome'] if after else None
        prior_elements = {e['id']: e['status'] for e in before['elements']} if before else {}
        next_elements = {e['id']: e['status'] for e in after['elements']} if after else {}
        before_schedule = (before or {}).get('schedule') or {}
        after_schedule = (after or {}).get('schedule') or {}
        schedule_changes = [
            {'field': field, 'before': before_schedule.get(field), 'after': after_schedule.get(field)}
            for field in ('cognizable', 'bailable', 'compoundable', 'triable_by', 'max_years', 'punishment')
            if before_schedule.get(field) != after_schedule.get(field)
        ]
        previous_exceptions = {item['rule']['id']: item['assessment']['status']
                               for item in (before or {}).get('exceptions', [])}
        current_exceptions = {item['rule']['id']: item['assessment']['status']
                              for item in (after or {}).get('exceptions', [])}
        if (old != new or prior_elements != next_elements or schedule_changes
                or previous_exceptions != current_exceptions or (key in accepted and new not in POSSIBLE)):
            changes.append({'section': key, 'before': old, 'after': new, 'selected': key in accepted,
                            'schedule_changes': schedule_changes,
                            'exception_changes': [
                                {'id': identifier, 'before': previous_exceptions.get(identifier),
                                 'after': current_exceptions.get(identifier)}
                                for identifier in sorted(previous_exceptions.keys() | current_exceptions.keys())
                                if previous_exceptions.get(identifier) != current_exceptions.get(identifier)
                            ],
                            'elements': [{'id': k, 'before': prior_elements.get(k), 'after': next_elements.get(k)}
                                         for k in sorted(prior_elements.keys() | next_elements.keys())
                                         if prior_elements.get(k) != next_elements.get(k)]})
    return changes


def assess_update(graph, kb, models, day, accepted, baseline, incident):
    analysis = analyze(graph, kb, models, day, sorted(accepted), baseline.get('jurisdiction', 'unknown'),
                       incident, strict_verification=True)
    return analysis, comparison(baseline, analysis, accepted)


def reference(conn, case_id):
    registration = get_record(conn, case_id, 'registration')
    draft = registration['frozen_draft'] if registration else get_record(conn, case_id, 'draft')
    baseline = get_record(conn, case_id, 'analysis', draft['run_id']) if draft else get_record(conn, case_id, 'analysis')
    return registration, draft, baseline


def related_steps(plan, update, changes, evidence_changed, sections):
    if not plan:
        return []
    changed = {row['section'] for row in changes}
    if evidence_changed:
        changed.update(sections)
    return [{'id': step['id'], 'label': step['rule']['step'],
             'reason': 'Update recorded on this step' if step['id'] == update.get('step_id')
             else 'Review evidence or applicability for the linked section'}
            for step in plan['steps'] if step['id'] == update.get('step_id')
            or changed.intersection(step['rule']['applies_to'])]


@router.post('/updates/{update_id}/impact', status_code=201)
def check_impact(request: Request, case_id: str, update_id: str, body: Check):
    """Ask the case pipeline to run its assess_impact node for one officer update."""
    pipeline = request.app.state.pipeline
    with request.app.state.store.connection() as conn:
        graph = snapshot(conn, case_id)
    if 'Idempotency-Key' in request.headers:
        from .case_commands import enqueue
        return enqueue(request, case_id, 'check_impact', graph['version'], update_id=update_id,
                       body=body.model_dump(), officer=user(request))
    outcome = pipeline.act(pipeline.root(case_id), 'check_impact', update_id=update_id,
                           body=body.model_dump(), officer=user(request), target=case_id)
    if 'error' in outcome:
        raise HTTPException(outcome['error']['status'], outcome['error']['detail'])
    with request.app.state.store.connection() as conn:
        return get_record(conn, case_id, 'update_impact:' + update_id, outcome['record_id'])


def run_impact_check(app, case_id, request):
    """The assess_impact pipeline node: recheck the linked incident and compare it with the baseline."""
    from .case_commands import check_current, finish
    case_id, update_id = request.get('target', case_id), request['update_id']
    body, officer, store = Check(**request['body']), request['officer'], app.store
    with store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        check_current(conn, app, request, graph['version'])
        update = get_record(conn, case_id, 'officer_update', update_id)
        registration, draft, baseline = reference(conn, case_id)
        plan = current_plan(conn, case_id)
        previous = get_record(conn, case_id, 'update_impact:' + update_id)
    if not update:
        raise HTTPException(404, 'Officer update not found.')
    state = source_state(graph, update.get('document_id'))
    if state not in ('cleared', 'attachment_only'):
        raise HTTPException(409, 'Complete intake and claim review for this statement before checking impact.')
    if (state == 'attachment_only') != (body.relationship == 'attachment_only'):
        raise HTTPException(422, 'Select an applicable review type.')
    if previous and previous['status'] != 'verification_pending' and all(previous.get(k) == v for k, v in {
        'graph_version': graph['version'], 'registration_id': registration['id'] if registration else None,
        'baseline_id': baseline['id'] if baseline else None, 'relationship': body.relationship,
        'reason': body.reason, 'officer': officer, 'plan_id': plan['id'] if plan else None,
        'impact_version': IMPACT_VERSION,
    }.items()):
        return previous
    latest_claims = cleared(graph)
    claim_ids = [c['id'] for c in latest_claims.values() if c['document_id'] == update.get('document_id')]
    accepted = {s['provision']['id'] for s in (draft or {}).get('sections', [])}
    changes, analysis, plan_changes, scope = [], None, [], None
    status, action = 'no_legal_change', 'none'
    if body.relationship == 'different_incident':
        status, action = 'separate_incident', 'review_incident_link'
    elif body.relationship == 'same_incident':
        if not baseline or baseline['law_gate']['status'] != 'in_scope':
            raise HTTPException(409, 'Run an in-scope section analysis before checking this statement’s impact.')
        kb = kb_release(app)
        if kb[1] != baseline['kb_digest']:
            raise HTTPException(409, 'Load the reviewed KB used for the baseline.')
        incident = baseline.get('incident')
        original_ids = incident['claim_ids'] if incident else [
            c['id'] for c in (draft or {}).get('claims', [])
        ]
        if not original_ids and not incident:
            raise HTTPException(409, 'Create a baseline FIR draft before checking impact for this case.')
        retired = set(original_ids) - latest_claims.keys()
        unresolved = {c['id'] for c in graph['claims'] if not c['handoff']
                      and c.get('disposition') != 'other_account_preserved'}
        if retired & unresolved:
            raise HTTPException(409, 'Baseline evidence is under review. Reconcile it before rechecking.')
        selected = list(dict.fromkeys([*(i for i in original_ids if i in latest_claims), *claim_ids]))
        day = date.fromisoformat(baseline['law_gate']['offence_date'])
        if incident:
            if len(selected) > 24:
                raise HTTPException(409, 'Incident exceeds the pilot verification limit. Review its evidence scope.')
            anchors = [e for e in graph['events'] if e['claim_id'] in selected and e['polarity'] == 'affirmed'
                       and latest_claims[e['claim_id']]['evidentiality'] == 'direct'
                       and latest_claims[e['claim_id']]['certainty'] != 'uncertain']
            original_anchor = next((e for e in anchors if e['id'] == incident['anchor_event']), None)
            if not original_anchor and len(anchors) != 1:
                raise HTTPException(409, 'The original anchor is unavailable. Re-establish the incident in Sections and FIR.')
            anchor = original_anchor or anchors[0]
            incident = bind_incident(graph, Run(officer=officer, offence_date=day,
                anchor_event=anchor['id'], incident_claims=selected, incident_reason=body.reason), officer)
        else:
            # Demo baselines have no explicit anchor. Scope reanalysis to the baseline and the linked statement.
            # v3: a case with several statements has more baseline claims than the CPU models can recheck in one
            # pass. Keep every claim of the new statement and the most direct baseline events, and record what was
            # left out, instead of refusing the check.
            if len(selected) > IMPACT_LIMIT and len(claim_ids) < IMPACT_LIMIT:
                new = set(claim_ids)
                baseline_ids = [i for i in selected if i not in new]
                rank = {c['id']: (c['kind'] != 'event', c['evidentiality'] != 'direct', c['polarity'] != 'affirmed',
                                  c['certainty'] == 'uncertain') for c in latest_claims.values()}
                kept = sorted(baseline_ids, key=lambda i: rank.get(i, (True,) * 4))[:IMPACT_LIMIT - len(claim_ids)]
                scope = {'checked': IMPACT_LIMIT, 'total': len(selected),
                         'left_out': [i for i in baseline_ids if i not in kept]}
                selected = [i for i in selected if i in new or i in kept]
            graph = {**graph, 'claims': [c for c in graph['claims'] if c['id'] in selected]}
        if len(selected) > IMPACT_LIMIT:
            raise HTTPException(409, 'The incident exceeds the verification limit. Review its evidence scope.')
        analysis, changes = assess_update(graph, kb, app.models, day, accepted, baseline, incident)
        unavailable = any(
            element['status'] == 'verification_unavailable'
            for f in analysis['findings']
            for element in [*f['elements'], *(x['assessment'] for x in f['exceptions'])]
        )
        if unavailable or analysis['law_gate']['status'] != 'in_scope':
            status, action = 'verification_pending', 'review_verification'
        elif changes or retired:
            status = 'material_change'
            action = 'section_alteration_review' if registration else 'revise_fir_draft'
        elif claim_ids:
            status, action = 'evidence_changed', 'review_narrative' if registration else 'revise_fir_draft'
        if scope and status != 'verification_pending':
            # v3: a check over part of the evidence is advice for the officer. It is not published as the section
            # analysis and does not propose plan changes; the officer records how it was handled.
            action = 'review_scope'
        if plan and registration and status == 'material_change' and not scope:
            # Preview new steps for possible sections; existing task records stay intact.
            candidates = [f for f in analysis['findings'] if f['outcome'] in POSSIBLE and f['schedule']]
            proposed_registration = {**registration, 'frozen_draft': {'sections': [
                {'provision': f['provision'], 'schedule': f['schedule']} for f in candidates
            ]}}
            proposed = plan_steps(kb[2]['procedure/procedure_rules.jsonl'], proposed_registration, plan['jurisdiction'])
            existing = {s['id']: s for s in plan['steps']}
            proposed_by_id = {s['id']: s for s in proposed}
            plan_changes = [{'id': s['id'], 'label': s['rule']['step'], 'reason': s['reason'], 'action': 'consider_add'}
                            for s in proposed if s['id'] not in existing]
            plan_changes.extend({'id': key, 'label': existing[key]['rule']['step'],
                                 'reason': 'Review whether this existing step still applies.', 'action': 'review_existing'}
                                for key in sorted(existing.keys() - proposed_by_id.keys()))
    result = jsonable_encoder({
        'update_id': update_id, 'impact_version': IMPACT_VERSION,
        'status': status, 'action': action, 'relationship': body.relationship,
        'plan_id': plan['id'] if plan else None,
        'reason': body.reason, 'officer': officer, 'graph_version': graph['version'],
        'registration_id': registration['id'] if registration else None,
        'baseline_id': baseline['id'] if baseline else None, 'claim_ids': claim_ids, 'section_changes': changes,
        'affected_steps': related_steps(plan, update, changes, status == 'evidence_changed', accepted),
        'suggested_steps': plan_changes, 'analysis': analysis, 'scope': scope,
    })
    with store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        current = snapshot(conn, case_id)
        check_current(conn, app, request, current['version'])
        new_registration, new_draft, new_baseline = reference(conn, case_id)
        if (current['version'] != graph['version'] or new_registration != registration
                or new_draft != draft or new_baseline != baseline or current_plan(conn, case_id) != plan):
            raise HTTPException(409, 'The case changed during analysis. Refresh and retry.')
        previous = get_record(conn, case_id, 'update_impact:' + update_id)
        if previous and all(previous.get(k) == result[k] for k in (
            'graph_version', 'registration_id', 'baseline_id', 'relationship', 'reason', 'officer', 'status', 'plan_id',
            'impact_version',
        )) and previous['status'] != 'verification_pending':
            finish(conn, request.get('id'), {'request_id': request.get('id'), 'record_id': previous['id']})
            return previous
        saved = save(conn, case_id, 'update_impact:' + update_id, result)
        if analysis and not registration and action == 'revise_fir_draft':
            save(conn, case_id, 'analysis', {**analysis, 'officer': officer, 'mode': 'pilot' if incident else 'demo',
                                            'impact_id': saved['id']})
        finish(conn, request.get('id'), {'request_id': request.get('id'), 'record_id': saved['id']})
        return saved
