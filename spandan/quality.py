"""Case verification metrics, grounded answers and reviewer feedback."""

import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from .chargesheet import context, report_evidence_blockers
from .component3 import tokens
from .evidence import ENABLED as EVIDENCE_ENABLED
from .component3_api import Input, actor, get_record, snapshot
from .investigation import current_plan, history
from .models import ModelError, Response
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
    'ask': 'Ask your own question about the case',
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
    topic: Literal['ask', 'checks', 'legal', 'investigation', 'report', 'evidence']
    detail: str = Field(default='', max_length=240)


ASK_PROMPT = (
    "Answer the officer's question using only the numbered evidence. Each evidence item is a checked statement "
    'from the case. Write at most four short sentences. Every sentence must list the ids of the evidence that '
    'supports it in the sources list, not in the text. Keep who saw, heard or was told what, and keep any uncertainty. Do not add facts, legal opinions '
    'or guesses. If the evidence does not answer the question, set answerable to false and return no sentences.'
)
CITATION = re.compile(r'[\[\]\s]')
CITATION_IN_TEXT = re.compile(r'\s*\[(?:E\d+[,\s]*)+\]')
ASK_ENTAILMENT = 0.5  # NLI probability that the cited evidence supports a sentence
QUESTION_WORDS = frozenset('a an the is are do does did was were who what which when where why how of on '
                           'in it this that and or to for with by any about tell me case said say'.split())


class AnswerSentence(Response):
    text: str = Field(min_length=1, max_length=400)
    sources: list[str] = Field(min_length=1, max_length=6)


class CaseAnswer(Response):
    answerable: bool
    sentences: list[AnswerSentence] = Field(default_factory=list, max_length=4)


def ask_evidence(graph, question, limit=8, facts=None):
    """Checked claims or accepted evidence facts most related to the question, as numbered evidence for the model."""
    terms = set(tokens(question)) - QUESTION_WORDS
    if facts is not None:
        ranked = []
        for fact in facts:
            overlap = len(terms & set(tokens(' '.join((fact['kind'], fact['value'], fact.get('source', ''))))))
            if overlap:
                ranked.append((overlap, fact))
        ranked.sort(key=lambda row: -row[0])
        chosen = [fact for _, fact in ranked[:limit]]
        return [{'id': f'E{n}', 'fact_id': fact.get('fact_id'), 'quote': fact['value'],
                 'reporter': (fact.get('role') or 'evidence').replace('_', ' '),
                 'document_id': fact['document_id'], 'passage_id': fact['passage_id'],
                 'polarity': fact.get('polarity'), 'evidentiality': fact.get('evidentiality'), 'kind': fact['kind'],
                 'source': fact['source']}
                for n, fact in enumerate(chosen, 1)]
    claims = [c for c in graph['claims'] if c['handoff'] and c.get('quote')]
    overlap = {c['id']: len(terms & set(tokens(c['quote'] + ' ' + (c.get('text') or '')))) for c in claims}
    ranked = sorted(claims, key=lambda c: -overlap[c['id']])
    chosen = [c for c in ranked if overlap[c['id']]][:limit]
    return [{'id': f'E{n}', 'claim': c['id'], 'quote': c['quote'], 'reporter': c.get('reporter') or 'Complainant',
             'document_id': c['document_id'],
             'passage_id': c['passage_id'], 'polarity': c['polarity'], 'evidentiality': c['evidentiality']}
            for n, c in enumerate(chosen, 1)]


def qa_accepted_facts(conn, case_id, graph):
    """Accepted facts for grounded answers, with stable fact ids and incident scope."""
    if not EVIDENCE_ENABLED:
        return None
    return context(conn, case_id)['accepted_facts']


def closest_quote(question, evidence):
    """The one checked statement that shares the most question words, or None when none shares any.

    Shown when a generated answer is rejected, so the officer reads the source rather than a model's wording."""
    terms = set(tokens(question)) - QUESTION_WORDS
    scored = [(len(terms & set(tokens(item['quote']))), -n, item) for n, item in enumerate(evidence)]
    best = max(scored, default=None, key=lambda row: row[:2])
    return best[2] if best and best[0] else None


def timeline_routes(graph, case_id):
    """Where each open timeline blocker (passage, claim or conflict) is resolved, as an exact link."""
    routes = []
    for item in report_evidence_blockers(graph)[:25]:
        target = item['target']
        if item['view'] == 'graph':
            target = item['code'].split('_')[0] + '-' + target
        routes.append({'code': item['code'], 'message': item['message'], 'role': item['role'], 'view': item['view'],
                       'href': '#' + item['view'] + '/' + (item.get('document_id') or case_id) +
                               ('/' + target if target else '')})
    return routes


def answer_question(models, question, evidence, review):
    """Model A drafts an answer from the evidence; the NLI model keeps only sentences the cited quotes support."""
    if not question.strip():
        return 'unavailable', ['Type a question about the case.'], []
    if not evidence:
        return 'unavailable', ['No checked statement in scope matches this question.'], []
    by_id = {item['id']: item for item in evidence}
    try:
        draft = models.chat(models.a, 'Case question', ASK_PROMPT,
                            {'question': question, 'evidence': [{
                                'id': e['id'], 'speaker': e['reporter'], 'text': e['quote'],
                                'evidentiality': e.get('evidentiality'), 'polarity': e.get('polarity'),
                            } for e in evidence]},
                            CaseAnswer, [], models.inventory(), 600)
        sentences = []
        for sentence in draft.sentences:
            ids = [CITATION.sub('', i).strip().upper() for i in sentence.sources]
            if ids and set(ids) <= by_id.keys():
                sentences.append((CITATION_IN_TEXT.sub('', sentence.text).strip(), ids))
        # The premise names the speaker, so "The complainant says ..." is judged against what was actually said.
        scores = models.entailment([(' '.join(f'The {by_id[i]["reporter"].lower()} says: {by_id[i]["quote"]}'
                                              if by_id[i].get('claim') else by_id[i]["quote"]
                                              for i in ids), text) for text, ids in sentences])
    except ModelError:
        return 'unavailable', ['The local model is not available, so only the related evidence is shown.'], evidence
    kept = [s for s, score in zip(sentences, scores) if score['entailment'] >= ASK_ENTAILMENT]
    dropped = len(draft.sentences) - len(kept)
    if not draft.answerable or not kept:
        lines = ['The checked evidence does not answer this question. The closest statements are listed.']
        if dropped:
            lines.append('The drafted answer was not shown because the cited evidence did not support it.')
        closest = closest_quote(question, evidence)
        if closest:
            lines.append(f'Most relevant checked statement [{closest["id"]}]: “{closest["quote"]}” ({closest["reporter"]})')
            evidence = [closest, *[e for e in evidence if e is not closest]]
        return 'unavailable', lines, evidence
    cited = {i for _, ids in kept for i in ids}
    lines = [text + ' [' + ', '.join(ids) + ']' for text, ids in kept]
    if dropped:
        lines.append(f'{dropped} drafted sentence(s) were removed because the cited evidence did not support them.')
    if review:
        lines.append('Some case evidence still needs review. Check the accounts and conflicts before relying on this.')
    return ('needs_review' if review or dropped else 'grounded'), lines, [e for e in evidence if e['id'] in cited]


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


def answer(graph, checks, analysis, steps, report, question, facts=None):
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
        label = {'lead': ' (discretionary lead)', 'element_gap': ' (evidence gap)'}
        lines = [step['rule']['step'] + label.get(step.get('origin'), '') +
                 (' (conditional on arrest evidence)' if (step.get('trigger') or {}).get('conditional_on') else '')
                 for step in steps[:10]] or ['The plan contains no open steps.']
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
    elif topic == 'evidence':
        terms = set(tokens(question.detail))
        if not terms:
            return 'unavailable', ['Enter a name, item or phrase from the case to find accepted evidence.'], []
        matches = []
        if facts is not None:
            for row in facts:
                if terms <= set(tokens(row['value'] + ' ' + row.get('source', ''))):
                    matches.append(row)
            if not matches:
                return 'unavailable', ['No accepted evidence fact matched all the search terms.'], []
            lines = ['These lines are accepted evidence facts. Read each in the original passage.']
            citations = [{'fact_id': row['fact_id'], 'quote': row['value'], 'kind': row['kind'],
                          'document_id': row['document_id'], 'passage_id': row['passage_id'], 'source': row['source']}
                         for row in matches[:10]]
        else:
            for claim in graph['claims']:
                if not claim['handoff'] or not claim.get('quote') or not terms <= set(tokens(claim['quote'])):
                    continue
                matches.append(claim)
            if not matches:
                return 'unavailable', ['No checked passage matched all the search terms.'], []
            lines = ['These excerpts are checked accounts from the case. Read each in context.']
            citations = [{key: claim[key] for key in ('id', 'quote', 'document_id', 'passage_id', 'polarity', 'evidentiality')}
                         for claim in matches[:10]]
        if len(matches) > 10:
            lines.append('Showing the first ten matches. Narrow the search to see a smaller set.')
        review = checks['claims']['status'] == 'review'
        if review:
            lines.append('Some case evidence still needs review. Check the accounts and conflicts before drawing a conclusion.')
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
            'routes': timeline_routes(graph, case_id), 'feedback_enabled': bool(request.app.state.pilot)}


def _corrections(conn, case_id, fingerprint):
    return [dict(row) for row in conn.execute("""
        SELECT category, COUNT(*) AS count FROM answer_reviews
        WHERE case_id=? AND fingerprint=? AND outcome='needs_correction'
        GROUP BY category ORDER BY count DESC, category
    """, (case_id, fingerprint))]


def current_answer(conn, case_id, question, models=None):
    """Answer a question. For 'ask', pass models to generate; without them only the fingerprint is computed. It
    depends on the question and the evidence, not on model output, so feedback can be checked without a model."""
    graph, checks, analysis, steps, report = case_checks(conn, case_id)
    qa_facts = qa_accepted_facts(conn, case_id, graph) if question.topic in ('ask', 'evidence') else None
    if question.topic == 'ask':
        if qa_facts is not None:
            evidence = ask_evidence(graph, question.detail, facts=qa_facts)
        else:
            registration = get_record(conn, case_id, 'registration')
            baseline = registration['frozen_draft'] if registration else analysis or {}
            incident = baseline.get('incident')
            if incident:
                allowed = set(incident['claim_ids'])
                for item in context(conn, case_id)['updates']:
                    impact = item['impact'] or {}
                    if (impact.get('relationship') == 'same_incident' and impact.get('status') != 'verification_pending'
                            and impact.get('graph_version') == graph['version']):
                        allowed.update(impact.get('claim_ids', []))
                relevant_graph = {**graph, 'claims': [c for c in graph['claims'] if c['id'] in allowed]}
            else:
                relevant_graph = graph
            evidence = ask_evidence(relevant_graph, question.detail)
        fingerprint = digest([graph['version'], 'ask', question.detail, evidence, qa_facts])
        corrections = _corrections(conn, case_id, fingerprint)
        status, lines, sources = 'pending', [], evidence
        if models is not None:
            conn.commit()  # release the read transaction before a slow local model call
            status, lines, sources = answer_question(models, question.detail, evidence,
                                                     checks['claims']['status'] == 'review')
            waiting = sum(1 for c in graph['claims'] if not c['handoff'])
            if waiting and qa_facts is None:
                lines.append(f'{waiting} statement(s) still await review in Accounts and timeline and are not used '
                             'until an officer confirms them.')
            if qa_facts is not None:
                open_facts = len(context(conn, case_id).get('evidence_review') or [])
                if open_facts:
                    lines.append(f'{open_facts} evidence fact(s) in scope still need an officer decision before relying on them.')
        if corrections:
            status = 'needs_review'
        return {'status': status, 'lines': lines, 'sources': sources, 'fingerprint': fingerprint,
                'corrections': corrections, 'routes': timeline_routes(graph, case_id)}
    status, lines, sources = answer(graph, checks, analysis, steps, report, question, facts=qa_facts)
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
            'fingerprint': fingerprint, 'corrections': corrections, 'routes': timeline_routes(graph, case_id)}


@router.post('/question')
def ask(request: Request, case_id: str, body: Question):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        return current_answer(conn, case_id, body, request.app.state.models if body.topic == 'ask' else None)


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
