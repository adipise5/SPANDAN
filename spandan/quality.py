"""Case verification metrics, grounded answers and reviewer feedback."""

import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from .chargesheet import context
from .component3 import tokens
from .component3_api import Input, actor, get_record, snapshot
from .investigation import current_plan, history
from .rules import digest
from .store import now

router = APIRouter(prefix='/api/cases/{case_id}/quality')


def install(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS answer_reviews (
            case_id TEXT NOT NULL REFERENCES documents(id), fingerprint TEXT NOT NULL,
            topic TEXT NOT NULL, category TEXT NOT NULL, reviewer TEXT NOT NULL,
            outcome TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(case_id, fingerprint, reviewer)
        );
        CREATE INDEX IF NOT EXISTS answer_review_topic ON answer_reviews(case_id, topic, category);
    """)


TOPICS = {
    'checks': 'What still needs verification?',
    'legal': 'What did the section analysis find?',
    'investigation': 'Which investigation steps still need work?',
    'report': 'What is the status of the police report?',
    'evidence': 'What do the checked records say about a detail?',
}

CHECK_DETAILS = {
    'intake': 'Passages that still need translation or source verification',
    'claims': 'Claims and conflicts that still need review',
    'sections': 'Section candidates withheld or awaiting clarification',
    'fir': 'Missing FIR fields',
    'investigation': 'Required investigation steps still open',
    'updates': 'Statements or exhibits awaiting current impact review',
    'report': 'Police report readiness findings',
}


class Question(Input):
    topic: Literal['checks', 'legal', 'investigation', 'report', 'evidence']
    detail: str = Field(default='', max_length=240)


class AnswerReview(Question):
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    outcome: Literal['helpful', 'needs_correction']
    category: Literal['none', 'missing_evidence', 'irrelevant', 'incorrect', 'unclear']


def stage(status, pending=None, total=None):
    return {'status': status, 'pending': pending, 'total': total}


def case_checks(conn, case_id):
    graph = snapshot(conn, case_id)
    pending = graph['pending']
    intake = sum(item['status'] != 'claim_queue' for item in pending)
    total = conn.execute("""
        SELECT COUNT(*) FROM passages WHERE document_id=? OR document_id IN (
            SELECT document_id FROM witness_statements WHERE case_id=?
        )
    """, (case_id, case_id)).fetchone()[0]
    unresolved = [item for item in graph['claims'] if not item['handoff']
                  and item.get('disposition') != 'other_account_preserved']
    issues = [item for item in graph['issues'] if not item.get('decision')
              or item['decision']['action'] == 'unresolved']
    analysis = get_record(conn, case_id, 'analysis')
    registration = get_record(conn, case_id, 'registration')
    draft = registration['frozen_draft'] if registration else get_record(conn, case_id, 'draft')
    plan = current_plan(conn, case_id)
    report = get_record(conn, case_id, 'police_report')
    approval = get_record(conn, case_id, 'police_report_approval')
    plan_history = history(conn, case_id, plan['id']) if plan else {}
    applicability = {}
    if plan:
        prefix = 'investigation_applicability:' + plan['id'] + ':'
        applicability = {row['step']: row['applies'] for row in conn.execute("""
            SELECT substr(kind, ?) AS step, json_extract(body, '$.applies') AS applies
            FROM guidance_records WHERE case_id=? AND substr(kind, 1, ?)=? ORDER BY rowid
        """, (len(prefix) + 1, case_id, len(prefix), prefix))}
    steps = [step for step in (plan or {}).get('steps', [])
             if applicability.get(step['id'], step['applicability'] != 'does_not_apply')]
    open_steps = [step for step in steps if plan_history.get(step['id'], [{}])[-1].get('status') != 'complete']
    required = sum(bool(step['rule']['mandatory']) for step in open_steps)
    updates = conn.execute("""
        SELECT COUNT(*) AS total, COALESCE(SUM(
            impact.id IS NULL OR json_extract(impact.body, '$.status')='verification_pending'
            OR (json_extract(item.body, '$.kind')='statement' AND
                json_extract(impact.body, '$.graph_version') IS NOT ?)
        ), 0) AS pending
        FROM guidance_records item LEFT JOIN guidance_records impact ON impact.rowid=(
            SELECT MAX(candidate.rowid) FROM guidance_records candidate
            WHERE candidate.case_id=item.case_id AND candidate.kind='update_impact:' || item.id
        ) WHERE item.case_id=? AND item.kind='officer_update'
    """, (graph['version'], case_id)).fetchone()
    findings = analysis['findings'] if analysis else []
    flagged = sum(item['outcome'] in ('withheld', 'question_to_resolve') for item in findings)
    report_pending = sum(map(len, report['readiness'].values())) if report else None
    analysis_current = bool(analysis and analysis['graph_version'] == graph['version'])
    report_current = bool(report and report['context_version'] == context(conn, case_id)['version'])
    report_approved = bool(report and approval and approval['draft_id'] == report['id'])
    check = {
        'intake': stage('review' if intake else 'checked', intake, total),
        'claims': stage('review' if pending or unresolved or issues else 'checked',
                        len(unresolved) + len(issues) + len(pending)),
        'sections': stage('waiting' if not analysis else 'stale' if not analysis_current
                          else 'review' if flagged or analysis['law_gate']['status'] != 'in_scope' or pending or issues
                          or unresolved or not findings else 'checked',
                          flagged if analysis_current else None, len(findings) if analysis_current else None),
        'fir': stage('recorded', 0) if registration else stage(
            'waiting' if not draft else 'stale' if not analysis_current or draft['run_id'] != analysis['id']
            else 'review' if draft['missing'] else 'ready_for_review',
            len(draft['missing']) if draft and analysis_current and draft['run_id'] == analysis['id'] else None),
        'investigation': stage('waiting' if not plan else 'review' if required else 'checked',
                               required if plan else None, sum(bool(step['rule']['mandatory']) for step in steps) if plan else None),
        'updates': stage('review' if updates['pending'] else 'checked', updates['pending'], updates['total']),
        'report': stage('waiting' if not report else 'stale' if not report_current
                        else 'approved' if report_approved
                        else 'review' if report_pending else 'ready_for_review',
                        report_pending if report_current else None),
    }
    return graph, check, analysis, open_steps, report


def answer(graph, checks, analysis, steps, report, question):
    topic = question.topic
    citations = []
    review = False
    if topic == 'checks':
        lines = [f'{CHECK_DETAILS[key]} ({item["pending"]})' if item['pending'] is not None else
                 f'{CHECK_DETAILS[key]} ({item["status"]})' for key, item in checks.items()
                 if item['status'] in ('review', 'stale', 'waiting')]
        if not lines:
            lines = ['No open items were identified by these checks.']
    elif topic == 'legal':
        if checks['sections']['status'] in ('waiting', 'stale'):
            return 'unavailable', ['Run a current section analysis before relying on its findings.'], []
        lines = []
        for finding in analysis['findings'][:10]:
            provision = finding['provision']
            outcome = finding['outcome'].replace('_', ' ')
            lines.append(f'{provision["id"]} ({outcome}). {finding["reason"]}')
            citations.extend({'record': provision['id'], **source} for source in provision['sources'])
        lines = lines or ['The recorded analysis contains no section findings.']
        if analysis.get('questions'):
            lines.extend(analysis['questions'][:5])
        review = checks['sections']['status'] == 'review'
    elif topic == 'investigation':
        if checks['investigation']['status'] == 'waiting':
            return 'unavailable', ['An investigation plan is needed to answer this question.'], []
        lines = [step['rule']['step'] for step in steps[:10]] or ['The plan contains no open steps.']
        if len(steps) > 10:
            lines.append(f'Showing ten of {len(steps)} open steps. See Investigation for the full checklist.')
        citations = [{'record': step['id'], **source} for step in steps[:10] for source in step['rule']['sources']]
    elif topic == 'report':
        if checks['report']['status'] in ('waiting', 'stale'):
            return 'unavailable', ['A current police report draft is needed to answer this question.'], []
        lines = [f'{name.replace("_", " ")} ({len(items)})' for name, items in report['readiness'].items() if items]
        lines = lines or (['The current report is approved.'] if checks['report']['status'] == 'approved' else
                          ['The current draft has no readiness findings. Follow the review and approval status.'])
        citations = [{'record': report['id']}]
    else:
        terms = set(tokens(question.detail))
        if not terms:
            return 'unavailable', ['Enter a name, item or phrase from the case to find checked evidence.'], []
        matches = []
        for claim in graph['claims']:
            if not claim['handoff'] or not claim.get('quote') or not terms <= set(tokens(claim['quote'])):
                continue
            matches.append(claim)
        if not matches:
            return 'unavailable', ['No checked passage matched all the search terms.'], []
        lines = ['These excerpts are checked accounts from the case. Read each in context.']
        if len(matches) > 10:
            lines.append('Showing the first ten matches. Narrow the search to see a smaller set.')
        citations = [{key: claim[key] for key in ('id', 'quote', 'document_id', 'passage_id', 'polarity', 'evidentiality')}
                     for claim in matches[:10]]
        review = checks['claims']['status'] == 'review'
        if review:
            lines.append('Some case evidence still needs review. Check the accounts and conflicts before drawing a conclusion.')
    return ('needs_review' if review else 'grounded'), lines, citations


def review_summary(conn, case_id):
    return [dict(row) for row in conn.execute("""
        SELECT topic, category, outcome, COUNT(*) AS count FROM answer_reviews
        WHERE case_id=? GROUP BY topic, category, outcome ORDER BY count DESC, topic, category, outcome
    """, (case_id,))]


def correction_signals(conn, case_id):
    """Group existing reviewer signals by stage without exposing notes or evidence."""
    return [dict(row) for row in conn.execute("""
        WITH signals AS (
            SELECT 'translation' AS stage, f.kind AS issue, f.document_id || ':' ||
                f.passage_id || ':' || f.revision AS subject
            FROM feedback f WHERE f.kind != 'audit_note' AND (f.document_id=? OR f.document_id IN (
                SELECT document_id FROM witness_statements WHERE case_id=?
            ))
            UNION ALL
            SELECT 'claims', json_extract(detail, '$.action'), target FROM claim_decisions
            WHERE case_id=? AND json_extract(detail, '$.action') IN ('correct', 'unresolved')
            UNION ALL
            SELECT 'legal', json_extract(body, '$.kind'), json_extract(body, '$.run_id') FROM guidance_records
            WHERE case_id=? AND kind='expert_review'
        )
        SELECT stage, issue, COUNT(DISTINCT subject) AS count FROM signals
        GROUP BY stage, issue ORDER BY count DESC, stage, issue
    """, (case_id, case_id, case_id, case_id))]


@router.get('')
def quality(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        graph, checks, _, _, _ = case_checks(conn, case_id)
        reviews = review_summary(conn, case_id)
        signals = correction_signals(conn, case_id)
    return {'version': graph['version'], 'checks': checks, 'topics': TOPICS, 'feedback': reviews, 'signals': signals,
            'feedback_enabled': bool(request.app.state.pilot)}


def current_answer(conn, case_id, question):
    graph, checks, analysis, steps, report = case_checks(conn, case_id)
    status, lines, sources = answer(graph, checks, analysis, steps, report, question)
    fingerprint = digest([graph['version'], question.topic, question.detail, checks, lines, sources,
                          analysis['id'] if analysis else None, report['id'] if report else None])
    corrections = [dict(row) for row in conn.execute("""
        SELECT category, COUNT(*) AS count FROM answer_reviews
        WHERE case_id=? AND fingerprint=? AND outcome='needs_correction'
        GROUP BY category ORDER BY count DESC, category
    """, (case_id, fingerprint))]
    if corrections:
        status = 'needs_review'
    return {'status': status, 'lines': lines, 'sources': sources,
            'fingerprint': fingerprint, 'corrections': corrections}


@router.post('/question')
def ask(request: Request, case_id: str, body: Question):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        return current_answer(conn, case_id, body)


@router.post('/feedback')
def feedback(request: Request, case_id: str, body: AnswerReview):
    if not request.app.state.pilot:
        raise HTTPException(403, 'Sign in to record feedback.')
    if (body.outcome == 'helpful') != (body.category == 'none'):
        raise HTTPException(422, 'Choose a reason for a correction.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if current_answer(conn, case_id, body)['fingerprint'] != body.fingerprint:
            raise HTTPException(409, 'The answer changed. Run the question again.')
        conn.execute("""
            INSERT INTO answer_reviews VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(case_id, fingerprint, reviewer) DO UPDATE SET
                category=excluded.category, outcome=excluded.outcome, created_at=excluded.created_at
        """, (case_id, body.fingerprint, body.topic, body.category, actor(request, ''), body.outcome, now()))
    return {'saved': True}
