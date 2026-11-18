"""Supervisory decisions and locally recorded court follow-up."""

from datetime import datetime, timezone
import json
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from .component3_api import Input, get_record, require_approver, save, snapshot
from .investigation import can_access, user
from .rules import digest

router = APIRouter(prefix='/api/cases/{case_id}/supervision')


class Submission(Input):
    draft_id: str = Field(min_length=32, max_length=32)
    reviewer: str = Field(default='', max_length=100)
    note: str = Field(min_length=1, max_length=2000)


class Decision(Input):
    draft_id: str = Field(min_length=32, max_length=32)
    review_id: str = Field(min_length=32, max_length=32)
    outcome: Literal['recommend_approval', 'return_for_correction']
    note: str = Field(min_length=1, max_length=2000)


class CourtEvent(Input):
    approval_id: str = Field(min_length=32, max_length=32)
    filing_id: str | None = Field(default=None, min_length=32, max_length=32)
    kind: Literal['filing_recorded', 'court_observation', 'deficiency_notice', 'further_investigation']
    occurred_at: datetime
    reference: str = Field(min_length=1, max_length=180)
    note: str = Field(min_length=1, max_length=4000)
    authority_reference: str | None = Field(default=None, max_length=180)


def review_for(conn, case_id, draft_id):
    return get_record(conn, case_id, 'report_review:' + draft_id)


def require_review(conn, case_id, draft, pilot):
    review = review_for(conn, case_id, draft['id'])
    if (pilot or review) and (
        not review or review['state'] != 'recommended' or review['draft_digest'] != digest(draft)
    ):
        raise HTTPException(409, 'The exact report version needs a supervisory recommendation before approval.')
    return review


def checked_draft(conn, case_id, draft_id):
    from .chargesheet import context, latest

    draft = latest(conn, case_id)
    if not draft or draft['id'] != draft_id or draft['context_version'] != context(conn, case_id)['version']:
        raise HTTPException(409, 'Save a current report version before requesting review.')
    if any(draft['readiness'].values()):
        raise HTTPException(409, 'Resolve the report readiness checks before requesting review.')
    return draft


def report_records(conn, case_id, pattern):
    rows = conn.execute('SELECT id, kind, created_at, body FROM guidance_records '
                        'WHERE case_id=? AND kind LIKE ? ORDER BY rowid DESC', (case_id, pattern))
    return [{**json.loads(row['body']), 'id': row['id'], 'record_type': row['kind'],
             'created_at': row['created_at']} for row in rows]


@router.get('')
def view(request: Request, case_id: str):
    from .chargesheet import context, latest

    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        state = context(conn, case_id)
        draft = latest(conn, case_id)
        approvals = [{k: record[k] for k in ('id', 'draft_id', 'officer', 'created_at')} | {
            'kind': record['report']['kind']} for record in report_records(conn, case_id, 'police_report_approval')]
        return {
            'draft': {'id': draft['id'], 'officer': draft['officer'], 'kind': draft['kind'],
                      'current': draft['context_version'] == state['version'],
                      'ready': not any(draft['readiness'].values()),
                      'preview': draft['input'], 'changed_dependencies': draft.get('changed_dependencies', []),
                      'sources': [
                          {key: claim[key] for key in ('id', 'quote', 'document_id', 'passage_id')}
                          for claim in draft['claim_sources']],
                      'annexures': [{'id': item['id'], 'filename': item['filename'], 'sha256': item['sha256']}
                                    for item in draft['annexure_index']],
                      'template_fields': draft['rules']['template']['report_template']['fields']}
                     if draft else None,
            'review': review_for(conn, case_id, draft['id']) if draft else None,
            'review_history': report_records(conn, case_id, 'report_review:%'),
            'approvals': approvals, 'court_events': report_records(conn, case_id, 'court_event'),
            'principal': user(request),
            'can_review': not request.app.state.pilot or request.state.principal['role'] in ('approver', 'legal'),
            'reviewers': [row['principal'] for row in conn.execute(
                'SELECT principal FROM case_access WHERE case_id=? ORDER BY principal', (case_id,))
                if request.app.state.pilot and (request.app.state.pilot.account(row['principal'], conn) or {}).get('role')
                in ('approver', 'legal')],
            'mode': 'pilot' if request.app.state.pilot else 'demo',
        }


@router.post('/submit', status_code=201)
def submit(request: Request, case_id: str, body: Submission):
    pilot = request.app.state.pilot
    officer = user(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        draft = checked_draft(conn, case_id, body.draft_id)
        if pilot and officer != draft['officer']:
            raise HTTPException(403, 'The draft author must request this review.')
        reviewer = body.reviewer or ('demo-officer' if not pilot else '')
        if pilot and (reviewer == draft['officer'] or (pilot.account(reviewer, conn) or {}).get('role') not in ('approver', 'legal')
                      or not can_access(conn, case_id, reviewer)):
            raise HTTPException(422, 'Assign a different pilot approver who has access to the case.')
        if review_for(conn, case_id, draft['id']):
            raise HTTPException(409, 'This draft already has a review record. Save a new version after corrections.')
        if any(row['draft_id'] == draft['id'] for row in report_records(conn, case_id, 'police_report_approval')):
            raise HTTPException(409, 'This version is already approved.')
        return save(conn, case_id, 'report_review:' + draft['id'], {
            'draft_id': draft['id'], 'draft_digest': digest(draft), 'state': 'submitted',
            'officer': officer, 'reviewer': reviewer, 'note': body.note,
        })


@router.post('/decision', status_code=201)
def decide(request: Request, case_id: str, body: Decision):
    require_approver(request)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        draft = checked_draft(conn, case_id, body.draft_id)
        review = review_for(conn, case_id, draft['id'])
        if (not review or review['id'] != body.review_id or review['state'] != 'submitted'
                or review['draft_digest'] != digest(draft)):
            raise HTTPException(409, 'Refresh and open the current assigned review.')
        if request.app.state.pilot and user(request) != review['reviewer']:
            raise HTTPException(403, 'Only the assigned approver can record this decision.')
        return save(conn, case_id, 'report_review:' + draft['id'], {
            'draft_id': draft['id'], 'draft_digest': review['draft_digest'], 'submission_id': review['id'],
            'state': 'recommended' if body.outcome == 'recommend_approval' else 'returned',
            'officer': user(request), 'reviewer': review['reviewer'], 'note': body.note,
        })


@router.post('/court-events', status_code=201)
def court_event(request: Request, case_id: str, body: CourtEvent):
    require_approver(request)
    if body.occurred_at.utcoffset() is None or body.occurred_at > datetime.now(timezone.utc):
        raise HTTPException(422, 'Enter an event time with a time zone at or before the current time.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        snapshot(conn, case_id)
        approval = get_record(conn, case_id, 'police_report_approval', body.approval_id)
        if not approval or digest(approval['report']) != approval['draft_digest']:
            raise HTTPException(404, 'Approved report version not found.')
        if body.kind == 'filing_recorded':
            if body.filing_id or body.occurred_at < datetime.fromisoformat(approval['created_at']):
                raise HTTPException(422, 'A filing record must follow approval and cannot link to an earlier filing.')
            events = report_records(conn, case_id, 'court_event')
            if any(row['kind'] == body.kind and row['approval_id'] == body.approval_id for row in events):
                raise HTTPException(409, 'This approved version already has a filing record.')
        else:
            filing = get_record(conn, case_id, 'court_event', body.filing_id) if body.filing_id else None
            if not filing or filing['kind'] != 'filing_recorded' or filing['approval_id'] != body.approval_id:
                raise HTTPException(422, 'Link this event to the filing for the same approved report.')
            if body.occurred_at < datetime.fromisoformat(filing['occurred_at']):
                raise HTTPException(422, 'The follow-up time must be at or after the filing time.')
            if body.kind == 'further_investigation' and not body.authority_reference:
                raise HTTPException(422, 'Record the applicable authority reference for further investigation.')
        return save(conn, case_id, 'court_event', {**body.model_dump(), 'officer': user(request)})
