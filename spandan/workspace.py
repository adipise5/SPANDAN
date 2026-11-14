"""Summarize a case without loading full evidence records or running models."""

from datetime import datetime, timezone

from fastapi import APIRouter, Request

from .chargesheet import context
from .component3_api import get_record, snapshot
from .investigation import applicability, current_plan, history

router = APIRouter(prefix='/api/cases/{case_id}')


def next_work(case):
    if case['text_to_review']:
        return 'review_text'
    if case['claims_to_review']:
        return 'review_accounts'
    if case['processing']:
        return 'wait_for_checks'
    if not case['registered']:
        return 'review_fir'
    if not case['has_plan']:
        return 'start_plan'
    if case['tasks_required'] or case['updates_to_review']:
        return 'work_investigation'
    if not case['has_report']:
        return 'prepare_report'
    if case['report_approved']:
        return 'court_follow_up'
    if case['report_stale']:
        return 'check_report'
    if case['report_review'] == 'returned':
        return 'correct_report'
    if case['report_review'] in ('submitted', 'recommended'):
        return 'supervisory_review'
    return 'check_report'


@router.get('/overview')
def overview(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        graph = snapshot(conn, case_id)
        registered = get_record(conn, case_id, 'registration')
        plan = current_plan(conn, case_id)
        draft = get_record(conn, case_id, 'police_report')
        approval = get_record(conn, case_id, 'police_report_approval')
        review = get_record(conn, case_id, 'report_review:' + draft['id']) if draft else None
        approved = bool(draft and approval and approval['draft_id'] == draft['id'])
        stale = bool(draft and not approved and draft['context_version'] != context(conn, case_id)['version'])
        sections = [item for item in graph['pending'] if item['status'] in ('clarify', 'unresolved')]
        claims = [item for item in graph['claims'] if not item['handoff']
                  and item.get('disposition') != 'other_account_preserved']
        issues = [item for item in graph['issues'] if not item.get('decision')
                  or item['decision']['action'] == 'unresolved']
        open_steps = overdue = required = 0
        if plan:
            updates = history(conn, case_id, plan['id'])
            for step in plan['steps']:
                state = updates.get(step['id'], [{}])[-1]
                applies = applicability(conn, case_id, plan['id'], step)
                if state.get('status') == 'complete' or applies == 'does_not_apply':
                    continue
                open_steps += 1
                required += bool(step['rule']['mandatory'])
                if applies == 'applies' and step['due'] and datetime.fromisoformat(step['due']) < datetime.now(timezone.utc):
                    overdue += 1
        update_count = conn.execute("""
            SELECT COUNT(*) FROM guidance_records AS update_record
            WHERE update_record.case_id=? AND update_record.kind='officer_update'
              AND NOT EXISTS (
                SELECT 1 FROM guidance_records AS review_record WHERE review_record.case_id=update_record.case_id
                AND review_record.kind='update_impact:' || update_record.id
                AND review_record.rowid=(
                    SELECT MAX(latest.rowid) FROM guidance_records AS latest
                    WHERE latest.case_id=review_record.case_id AND latest.kind=review_record.kind
                )
                AND json_extract(review_record.body, '$.status') != 'verification_pending'
                AND (json_extract(update_record.body, '$.kind')='attachment'
                     OR json_extract(review_record.body, '$.graph_version')=?)
              )
        """, (case_id, graph['version'])).fetchone()[0]
    result = {
        'title': graph['case']['case_ref'] or graph['case']['filename'],
        'received_at': graph['case']['received_at'],
        'registered': bool(registered), 'fir_number': registered['fir_number'] if registered else None,
        'has_plan': bool(plan), 'has_report': bool(draft),
        'report_approved': approved, 'report_stale': stale,
        'report_review': review['state'] if review else None,
        'text_to_review': len(sections), 'first_text_review': sections[0] if sections else None,
        'claims_to_review': bool(claims or issues),
        'processing': len(graph['pending']) - len(sections),
        'tasks_open': open_steps, 'tasks_required': required,
        'tasks_overdue': overdue, 'updates_to_review': update_count,
    }
    result['next_work'] = next_work(result)
    return result
