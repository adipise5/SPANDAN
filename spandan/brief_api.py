"""Case brief storage and API: the brief node's record, cross-case links, and sending a form line to the models."""

import json
import sqlite3

from typing import Literal

import regex

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .accounts import can_open_case

from .brief import (BRIEF_VERSION, apply_history, build_brief, checklist_lines, intake_check, intake_reasons,
                    link_keys)
from .checklist import FEATURES as CHECKLIST_FEATURES, all_sections, evaluate as evaluate_checklist
from .checklist import rules as checklist_rules
from .component3 import accepted_facts
from .component3_api import all_records, evidence_facts, get_record, save
from .store import classification, encode, now
from .validation import VALIDATOR_VERSION, historical_translation_issue
from .rules import failed_wording

router = APIRouter(prefix='/api/cases/{case_id}')


def _declared_status(conn, case_id):
    current = classification(conn, case_id)
    return current['status'] if current['confirmed'] else None


def _classification_token(conn, case_id):
    revision = classification(conn, case_id)['revision']
    return f'{revision:032x}' if revision else None


def _excerpt(text, limit=140):
    text = ' '.join((text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def make_brief(store, case_id, kb=None, *, preview=False, previous_id=None):
    """Build and save the brief for a case's complaint, and mark the passages it captures as form lines."""
    try:
        tables = kb() if kb else {}
    except Exception:
        tables = {}  # no KB or a KB that failed validation: the brief still reads the form
    with store.connection() as conn:
        conn.execute('BEGIN' if preview else 'BEGIN IMMEDIATE')
        previous = get_record(conn, case_id, 'case_brief')
        if previous_id is not None and (not previous or previous['id'] != previous_id):
            raise HTTPException(409, 'The brief changed. Preview the current brief again.')
        doc = conn.execute('SELECT filename, source_text FROM documents WHERE id=?', (case_id,)).fetchone()
        if doc is None:
            raise HTTPException(404, 'Document not found.')
        passages = [dict(row) for row in conn.execute(
            'SELECT id, start, end, source, status FROM passages WHERE document_id=? ORDER BY ordinal', (case_id,))]
        brief = build_brief(doc['source_text'], doc['filename'], passages, tables, _declared_status(conn, case_id))
        apply_history(brief, previous)  # v4: identifiers that conflict with the earlier reading stay visible
        brief.setdefault('changes', [])
        status = {p['id']: p['status'] for p in passages}
        accounted = dict(brief['skip'])
        header_fields = {'crime_number', 'police_station', 'complainant', 'accused', 'occurred', 'reported',
                         'registered_by', 'investigated_by'}
        mixed = set(brief.get('mixed') or {})
        for key, pid in (brief.get('passages') or {}).items():
            if key in header_fields and pid and pid not in mixed:
                accounted.setdefault(pid, 'Form header: read into the case brief. It is not translated.')
        # A header line the brief already explains must not keep a model's English. "Gujarat, Tata" and
        # "Bhopal" were checked translations of abbreviations the rules had already read.
        skip = {pid: reason for pid, reason in accounted.items() if status.get(pid) != 'unresolved'}
        reopened = [pid for pid, state in status.items() if state == 'form' and pid not in accounted]
        brief['skip'] = skip
        sources = {p['id']: p['source'] for p in passages}
        wording = []
        for row in conn.execute(
                "SELECT id, effective_source, result FROM passages WHERE document_id=? AND status='pass'", (case_id,)):
            if row['id'] in accounted:
                continue
            result = json.loads(row['result'] or '{}')
            detail = failed_wording(row['effective_source'] or sources.get(row['id']) or '', result.get('checked_english') or '')
            if detail and not historical_translation_issue(row['effective_source'], result):
                wording.append((row['id'], detail, result))
        recheck = [row['id'] for row in conn.execute(
            "SELECT id, effective_source, result FROM passages WHERE document_id=? AND status='pass'", (case_id,))
                   if row['id'] not in accounted and historical_translation_issue(
                       row['effective_source'], json.loads(row['result'] or '{}'))]
        brief['field_count'] = sum(1 for key, value in brief['fields'].items()
                                   if value and key not in ('kind', 'header_end'))
        brief['links'] = link_keys(brief)
        if preview:
            source = sources
            return {'previous_id': previous['id'] if previous else None, 'reopen': reopened + recheck,
                    'reopen_detail': [{'id': pid, 'excerpt': _excerpt(source.get(pid))} for pid in reopened + recheck],
                    'form': [pid for pid in skip if status.get(pid) != 'form'],
                    'form_detail': [{'id': pid, 'reason': skip[pid], 'excerpt': _excerpt(source.get(pid))}
                                    for pid in skip if status.get(pid) != 'form'],
                    'wording': [{'id': pid, 'reason': detail} for pid, detail, _ in wording],
                    'changes': brief['changes'], 'review': brief['review'], 'brief': brief,
                    'previous_version': previous.get('version') if previous else None}
        for pid, reason in skip.items():
            if status.get(pid) == 'form':
                conn.execute("UPDATE passages SET status='form', result=? WHERE document_id=? AND id=? AND status='form'",
                             (encode({'verdict': 'form', 'reason': reason, 'attempts': []}), case_id, pid))
            elif status.get(pid) != 'unresolved':
                conn.execute("UPDATE passages SET status='form', result=? WHERE document_id=? AND id=?",
                             (encode({'verdict': 'form', 'reason': reason, 'attempts': []}), case_id, pid))
        for pid in reopened:
            conn.execute("UPDATE passages SET status='queued', result=NULL WHERE document_id=? AND id=? AND status='form'",
                         (case_id, pid))
        for pid in recheck:
            conn.execute("""UPDATE passages SET status='queued', result=NULL, revision=revision+1
                            WHERE document_id=? AND id=? AND status='pass'""", (case_id, pid))
        for pid, detail, result in wording:
            result.update(verdict='clarify', reason=detail, slot='statement')
            result.pop('checked_english', None)
            conn.execute("UPDATE passages SET status='clarify', result=? WHERE document_id=? AND id=? AND status='pass'",
                         (encode(result), case_id, pid))
        return save(conn, case_id, 'case_brief', brief)


def review_decisions(conn, case_id):
    """The officer's latest decision for each review item (placeholder, conflict, coverage, intake status)."""
    out = {}
    for row in conn.execute("SELECT id, body, created_at FROM guidance_records WHERE case_id=? AND kind='brief_review' "
                            "ORDER BY rowid", (case_id,)):
        body = json.loads(row['body'])
        out[body['key']] = {**body, 'id': row['id'], 'created_at': row['created_at']}
    return out


def _review_view(conn, case_id, brief):
    """Attach each review item's resolution. A brief written before v4 never checked for placeholders or conflicts,
    so it is itself an open review item until it is read again."""
    # The intake status can change after the brief was read, so its mismatch is worked out again here.
    declared = _declared_status(conn, case_id)
    brief['intake'] = {**intake_check(declared, brief['kind'], brief['fields'], brief.get('placeholders') or []),
                       'record_id': _classification_token(conn, case_id)}
    review = brief.get('review')
    if review is not None:
        review['reasons'] = [r for r in review['reasons'] if r.get('code') != 'intake_status'] + \
            intake_reasons(brief['intake'])
    if review is None:
        brief['review'] = {'required': True, 'outdated': True, 'open': 1, 'reasons': [{
            'key': 'outdated', 'code': 'outdated_brief', 'scope': 'document', 'field': None,
            'label': 'Read again to check for placeholders and conflicting identifiers',
            'detail': 'This brief was read by an older version that did not look for them.', 'resolution': None}]}
        return
    decisions = review_decisions(conn, case_id)
    for reason in review['reasons']:
        reason['resolution'] = decisions.get(reason['key'])
    review['open'] = sum(1 for reason in review['reasons'] if not reason['resolution'])
    review['required'] = review['open'] > 0


def _facts_english(conn, case_id, brief):
    """Checked English for the brief facts, from every passage that covers them, in order. One text is made only
    when each covering passage has cleared the checks and the passages are contiguous and complete."""
    coverage = brief.get('facts_coverage')
    single = brief.get('passages', {}).get('brief_facts')
    ids = coverage['passages'] if coverage else [single] if single else []
    exact = {part['passage']: part['exact'] for part in (coverage or {}).get('parts', [])}
    parts = []
    for pid in ids:
        row = conn.execute('SELECT status, result FROM passages WHERE document_id=? AND id=?', (case_id, pid)).fetchone()
        result = json.loads(row['result']) if row and row['result'] else {}
        status = row['status'] if row else 'missing'
        if status == 'pass' and result.get('validator_version') != VALIDATOR_VERSION:
            status = 'needs_recheck'
        english = result.get('checked_english') if status == 'pass' else None
        draft = None
        if not english:
            attempts = result.get('attempts') or []
            draft = ((attempts[-1].get('translations') or {}).get('A') if attempts else None)
        parts.append({'passage': pid, 'status': status, 'english': english, 'draft': draft,
                      'exact': exact.get(pid, True)})
    sound = bool(coverage and coverage['contiguous'] and coverage['complete'] and not coverage['unterminated'])
    whole = bool(parts) and all(part['english'] for part in parts) and sound
    brief['brief_facts_parts'] = parts
    brief['brief_facts_english'] = ' '.join(part['english'] for part in parts) if whole else None
    brief['brief_facts_english_exact'] = whole and all(part['exact'] for part in parts)


class BriefRevision(BaseModel):
    previous_id: str = Field(min_length=32, max_length=32)


@router.get('/brief/preview')
def preview_brief(request: Request, case_id: str):
    state = request.app.state
    return make_brief(state.store, case_id, state.pipeline.context.kb, preview=True)


@router.post('/brief/rebuild', status_code=201)
def rebuild_brief(request: Request, case_id: str, body: BriefRevision):
    state = request.app.state
    return make_brief(state.store, case_id, state.pipeline.context.kb, previous_id=body.previous_id)


def _vehicle_passages(brief):
    return {v['value']: v.get('passage') for v in brief.get('fields', {}).get('vehicles', [])}


def linked_cases(conn, case_id, brief, principal=None):
    """Other cases that share a vehicle, chassis, engine or mobile number, or a person's name.

    v3: in pilot mode only cases the viewer may open are matched, counted or described (a shared identifier must
    not disclose a restricted case). Each shared vehicle carries the passage it is written in, in both cases, and the
    officer's latest relevance decision for the pair."""
    mine = {tuple(key) for key in brief.get('links', [])}
    if not mine:
        return []
    found = {}
    rows = conn.execute('''
        SELECT b.case_id, b.body, d.filename, d.case_ref FROM guidance_records b JOIN documents d ON d.id=b.case_id
        WHERE b.kind='case_brief' AND b.case_id != ? AND b.rowid IN (
            SELECT MAX(rowid) FROM guidance_records WHERE kind='case_brief' GROUP BY case_id)
    ''', (case_id,)).fetchall()
    here = _vehicle_passages(brief)
    for row in rows:
        if principal is not None and not can_open_case(conn, row['case_id'], principal):
            continue  # filtered before anything about the other case is read into the answer
        other = json.loads(row['body'])
        shared = mine & {tuple(key) for key in other.get('links', [])}
        # A complainant who is a police officer appears in many cases; a shared officer name alone is not a link.
        shared = {(kind, value) for kind, value in shared if kind != 'complainant_name'}
        if shared:
            fields = other.get('fields', {})
            there = _vehicle_passages(other)
            decision = conn.execute(
                "SELECT id, body, created_at FROM guidance_records WHERE case_id=? AND kind='link_decision' AND "
                "json_extract(body, '$.other_case')=? ORDER BY rowid DESC LIMIT 1", (case_id, row['case_id'])).fetchone()
            found[row['case_id']] = {
                'case_id': row['case_id'], 'title': row['case_ref'] or (fields.get('crime_number') or {}).get('value')
                or row['filename'], 'sections': [s['label'] for s in other.get('sections', [])],
                'shared': [{'kind': kind, 'value': value,
                            'match': 'exact normalised identifier' if kind in ('vehicle', 'chassis', 'engine', 'mobile')
                            else 'same written name',
                            'here': here.get(value) if kind == 'vehicle' else None,
                            'there': there.get(value) if kind == 'vehicle' else None,
                            'quote_here': next((v['quote'] for v in brief['fields'].get('vehicles', []) if v['value'] == value), None),
                            'quote_there': next((v['quote'] for v in fields.get('vehicles', []) if v['value'] == value), None)}
                           for kind, value in sorted(shared)],
                'decision': {**json.loads(decision['body']), 'id': decision['id'],
                             'created_at': decision['created_at']} if decision else None}
    return list(found.values())


class LinkDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    other_case: str = Field(min_length=32, max_length=32)
    officer: str = Field(min_length=1, max_length=100)
    relevance: Literal['follow_up', 'not_relevant', 'undecided']
    reason: str = Field(min_length=1, max_length=1000)
    previous_id: str | None = Field(default=None, min_length=32, max_length=32)


@router.post('/links', status_code=201)
def decide_link(request: Request, case_id: str, body: LinkDecision):
    """v3: the officer records whether a shared identifier warrants follow-up. A match proves the identifier is the
    same, not who used it; the decision and its reason stay attributable and can be changed later."""
    principal = request.state.principal if request.app.state.pilot else None
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if principal is not None and not can_open_case(conn, body.other_case, principal):
            raise HTTPException(404, 'Linked case not found.')
        brief = get_record(conn, case_id, 'case_brief')
        match = next((link for link in linked_cases(conn, case_id, brief or {}, principal)
                      if link['case_id'] == body.other_case), None)
        if not match:
            raise HTTPException(404, 'These cases do not share an identifier.')
        if (match['decision'] or {}).get('id') != body.previous_id:
            raise HTTPException(409, 'The link decision changed. Reopen the brief before recording another decision.')
        return save(conn, case_id, 'link_decision', {**body.model_dump(),
                    'officer': principal['id'] if principal else body.officer})


class EvidenceRef(BaseModel):
    """Where a working correction was written in the evidence API."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    fact_id: str = Field(min_length=1, max_length=100)
    revision: int | str


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    key: str = Field(min_length=3, max_length=40, pattern=r'^[\w:.-]+$')
    action: Literal['working_value', 'acknowledged']
    value: str | None = Field(default=None, max_length=300)
    reason: str = Field(min_length=1, max_length=1000)
    officer: str = Field(min_length=1, max_length=100)
    evidence: EvidenceRef | None = None
    previous_id: str | None = Field(default=None, min_length=32, max_length=32)

    @model_validator(mode='after')
    def working_value_needs_evidence(self):
        if self.action == 'working_value' and (not self.value or not self.evidence):
            raise ValueError('A working value needs the value and the evidence record it was saved in.')
        return self


class IntakeStatus(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    status: Literal['complaint', 'draft_fir', 'registered_fir', 'uncertain']
    officer: str = Field(min_length=1, max_length=100)
    previous_id: str | None = Field(default=None, min_length=32, max_length=32)


@router.post('/intake-status', status_code=201)
def set_intake_status(request: Request, case_id: str, body: IntakeStatus):
    """v4: the officer states what the file is (complaint, draft FIR, registered FIR) or that they are not sure. The
    brief compares it with what the document reads as; it never changes what was read."""
    principal = request.state.principal if request.app.state.pilot else None
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM documents WHERE id=? AND id NOT IN (SELECT document_id FROM witness_statements)',
                        (case_id,)).fetchone() is None:
            raise HTTPException(404, 'Case not found.')
        if _classification_token(conn, case_id) != body.previous_id:
            raise HTTPException(409, 'The intake status changed. Reload the case before editing it.')
        actor = principal['id'] if principal else body.officer
        revision = classification(conn, case_id)['revision'] + 1
        conn.execute('INSERT INTO document_classifications VALUES (?, ?, ?, 1, ?, ?, ?)',
                     (case_id, revision, body.status, actor, 'Updated from case brief', now()))
        return {'id': _classification_token(conn, case_id), 'status': body.status, 'officer': actor}


@router.post('/brief/review', status_code=201)
def decide_review(request: Request, case_id: str, body: ReviewDecision):
    """v4: the officer records what they did with a review item. A working value is a correction written through the
    evidence API; the original text and the brief's own reading are never rewritten. Both stay visible beside it."""
    principal = request.state.principal if request.app.state.pilot else None
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        brief = get_record(conn, case_id, 'case_brief')
        if brief is None:
            raise HTTPException(404, 'The case brief is not ready yet.')
        reasons = {r['key']: r for r in (brief.get('review') or {}).get('reasons', [])}
        if body.key not in reasons:
            raise HTTPException(404, 'That review item is not on the current brief. Reload the brief.')
        if (review_decisions(conn, case_id).get(body.key) or {}).get('id') != body.previous_id:
            raise HTTPException(409, 'This item was decided meanwhile. Reload the brief before recording another decision.')
        return save(conn, case_id, 'brief_review', {**body.model_dump(), 'brief_id': brief['id'],
                    'officer': principal['id'] if principal else body.officer})


# ---------------------------------------------------------------- v5: the case checklist, recomputed on every view


def case_documents(conn, case_id):
    """The complaint, every statement of the case, and the names of the files attached to investigation steps."""
    docs = []
    row = conn.execute('SELECT filename, source_text FROM documents WHERE id=?', (case_id,)).fetchone()
    if row:
        docs.append({'id': case_id, 'name': row['filename'], 'kind': 'complaint', 'text': row['source_text']})
    for row in conn.execute("""SELECT d.id, d.filename, d.source_text FROM witness_statements w
                               JOIN documents d ON d.id=w.document_id WHERE w.case_id=? ORDER BY d.received_at""",
                            (case_id,)):
        docs.append({'id': row['id'], 'name': row['filename'], 'kind': 'statement', 'text': row['source_text']})
    try:
        attached = conn.execute("""SELECT id, filename, kind, source FROM investigation_evidence WHERE case_id=?
                                   ORDER BY uploaded_at""", (case_id,)).fetchall()
    except sqlite3.OperationalError:
        attached = []
    for row in attached:
        name = regex.sub(r'[_.\-]+', ' ', row['filename'])
        docs.append({'id': row['id'], 'name': row['filename'], 'kind': 'attachment',
                     'text': f"{name} {row['kind']} {row['source']}"})
    return docs


def checklist_inputs(conn, case_id):
    """Officer answers and step decisions (the latest record per question or step wins) and accepted evidence."""
    answers = {}
    for record in all_records(conn, case_id, 'checklist_answer'):
        answers[record['feature']] = record['value']
    decisions = {}
    for record in all_records(conn, case_id, 'checklist_item'):
        decisions[record['item_id']] = None if record['status'] == 'open' else record
    facts = evidence_facts(conn, case_id)
    return ({k: v for k, v in answers.items() if v is not None}, {k: v for k, v in decisions.items() if v},
            accepted_facts(facts) if facts else [])


def case_checklist(conn, case_id, brief):
    if brief.get('kind') == 'chargesheet':
        return None
    answers, decisions, facts = checklist_inputs(conn, case_id)
    fields = brief.get('fields') or {}
    profile = brief.get('offence_profile')
    cited = None if profile else all_sections(fields, '')[0]  # a brief saved before v5: no punishment profile
    documents = case_documents(conn, case_id)
    from .reader import ENABLED as READER_ENABLED, MODE as READER_MODE, fingerprint, latest_reading
    reading = latest_reading(conn, case_id) or {}
    result = evaluate_checklist(documents, fields, cited, profile=profile, facts=facts, answers=answers,
                                decisions=decisions, readings=reading.get('facts') or None, reader_mode=READER_MODE)
    # v6: whether the model has read the current case file, so the panel can say "reading…" or what it read
    current = reading.get('fingerprint') == fingerprint(documents)
    status = ('off' if not READER_ENABLED else 'error' if current and reading.get('status') == 'error' else
              'current' if current else 'pending')
    result['reading'] = {'status': status, 'model': reading.get('model'), 'trusted': reading.get('trusted', False)}
    return result


class ChecklistAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    feature: str = Field(max_length=40)
    value: Literal['yes', 'no', 'clear']
    note: str = Field(default='', max_length=2000)
    officer: str = Field(min_length=1, max_length=100)


class ChecklistDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    item_id: str = Field(max_length=40)
    status: Literal['done', 'not_applicable', 'open']
    note: str = Field(default='', max_length=2000)
    officer: str = Field(min_length=1, max_length=100)


@router.post('/checklist/answer', status_code=201)
def answer_question(request: Request, case_id: str, body: ChecklistAnswer):
    """The officer answers a question about the case. The checklist is recomputed with the answer on the next view."""
    if body.feature not in CHECKLIST_FEATURES:
        raise HTTPException(422, 'Unknown question.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM documents WHERE id=?', (case_id,)).fetchone() is None:
            raise HTTPException(404, 'Case not found.')
        value = {'yes': True, 'no': False, 'clear': None}[body.value]
        return save(conn, case_id, 'checklist_answer', {'feature': body.feature, 'value': value, 'note': body.note,
                                                         'officer': body.officer})


@router.post('/checklist/item', status_code=201)
def decide_item(request: Request, case_id: str, body: ChecklistDecision):
    """The officer marks a step done or not applicable (with a note), or opens it again."""
    if body.item_id not in {item['id'] for item in checklist_rules()['items']}:
        raise HTTPException(422, 'Unknown checklist step.')
    if body.status != 'open' and not body.note:
        raise HTTPException(422, 'Say what was done, or why the step does not apply.')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM documents WHERE id=?', (case_id,)).fetchone() is None:
            raise HTTPException(404, 'Case not found.')
        return save(conn, case_id, 'checklist_item', body.model_dump())


@router.get('/checklist')
def get_checklist(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        brief = get_record(conn, case_id, 'case_brief')
        if brief is None:
            raise HTTPException(404, 'The case brief is not ready yet.')
        return case_checklist(conn, case_id, brief)


@router.get('/brief')
def get_brief(request: Request, case_id: str):
    with request.app.state.store.connection() as conn:
        brief = get_record(conn, case_id, 'case_brief')
        if brief is None:
            raise HTTPException(404, 'The case brief is not ready yet.')
    brief['can_rebuild'] = brief.get('version') != BRIEF_VERSION
    if brief['kind'] not in ('fir', 'chargesheet'):
        brief['missing'] = []
    with request.app.state.store.connection() as conn:
        principal = request.state.principal if request.app.state.pilot else None
        brief['linked'] = linked_cases(conn, case_id, brief, principal)
        _review_view(conn, case_id, brief)
        _facts_english(conn, case_id, brief)
        brief['investigation'] = case_checklist(conn, case_id, brief)
        if brief['investigation']:
            brief['checklist'] = checklist_lines(brief['investigation'])
        progress = conn.execute('''
            SELECT status, COUNT(*) AS n, AVG(json_extract(result, '$.machine_ms')) AS ms FROM passages
            WHERE document_id=? OR document_id IN (SELECT document_id FROM witness_statements WHERE case_id=?)
            GROUP BY status''', (case_id, case_id)).fetchall()
        counts = {row['status']: row['n'] for row in progress}
        done_ms = [row['ms'] for row in progress if row['ms'] and row['status'] in ('pass', 'clarify', 'review')]
        remaining = counts.get('queued', 0) + counts.get('running', 0) + counts.get('review', 0)
        per = (sum(done_ms) / len(done_ms)) if done_ms else None
        brief['progress'] = {'counts': counts, 'remaining': remaining,
                             'eta_seconds': round(remaining * per / 1000) if per and remaining else None}
    return brief


@router.post('/passages/{passage_id}/include', status_code=202)
def include_passage(request: Request, case_id: str, passage_id: str):
    """Queue a skipped form line or a legacy translation that failed renewed checks."""
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT status, effective_source, result FROM passages WHERE document_id=? AND id=?',
                           (case_id, passage_id)).fetchone()
        if row is None:
            raise HTTPException(404, 'Section not found.')
        stale = row['status'] == 'pass' and historical_translation_issue(
            row['effective_source'], json.loads(row['result'] or '{}'))
        if row['status'] != 'form' and not stale:
            raise HTTPException(409, 'This section is already included in the current checks.')
        conn.execute("UPDATE passages SET status='queued', result=NULL, revision=revision+? WHERE document_id=? AND id=?",
                     (int(stale), case_id, passage_id))
    return {'status': 'queued'}
