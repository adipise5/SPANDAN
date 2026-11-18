"""Authenticated workspaces, station assignments and review records."""

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .kb.io import load_table
from .kb.schema import REGISTRY, RuleRow
from .pilot import IDENTIFIER, password_hash
from .store import now
from .validation import historical_translation_issue

router = APIRouter(prefix='/api')
COOKIE = 'spandan_session'
SESSION_SECONDS = 8 * 60 * 60


def install(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS managed_accounts (
            id TEXT PRIMARY KEY, role TEXT NOT NULL, station TEXT,
            password_hash TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS account_sessions (
            token_hash TEXT PRIMARY KEY, principal TEXT NOT NULL, expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS workspace_reviews (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,
            fingerprint TEXT NOT NULL, reviewer TEXT NOT NULL, outcome TEXT NOT NULL,
            note TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS workspace_review_target
            ON workspace_reviews(kind, subject, fingerprint);
    """)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def session_principal(pilot, conn, request):
    token = request.cookies.get(COOKIE, '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        return None
    row = conn.execute('SELECT principal FROM account_sessions WHERE token_hash=? AND expires_at>?',
                       (digest(token.encode()), int(time.time()))).fetchone()
    return pilot.principal(row['principal'], conn) if row else None


def can_open_case(conn, document_id, principal):
    row = conn.execute("""
        SELECT s.station FROM case_access a LEFT JOIN case_stations s ON s.case_id=a.case_id
        WHERE a.principal=? AND a.case_id=COALESCE(
            (SELECT case_id FROM witness_statements WHERE document_id=?), ?
        )
    """, (principal['id'], document_id, document_id)).fetchone()
    return row is not None and (principal['role'] != 'officer' or row['station'] == principal['station'])


def allows_case_route(role, method, tail):
    if role in ('officer', 'approver'):
        return True
    if role == 'translator':
        return tail == ['translation-review'] and method in ('GET', 'POST')
    if role == 'legal':
        if method == 'GET':
            return tail in (['guidance'], ['guidance', 'expert-audit'], ['supervision'], ['chargesheet'],
                            ['investigation'], ['investigation', 'updates'], ['graph'], ['quality'], [])
        if method == 'POST':
            return tail in (['guidance', 'expert-audit'], ['guidance', 'approve'],
                            ['supervision', 'decision'], ['supervision', 'court-events'],
                            ['chargesheet', 'approve'], ['chargesheet', 'checklist'],
                            ['quality', 'question'], ['quality', 'feedback']) or (
                len(tail) in (5, 6) and tail[:2] == ['investigation', 'plans'] and tail[3] == 'steps'
                and (len(tail) == 5 or tail[5] == 'applicability'))
    return False


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Credentials(Input):
    username: str = Field(pattern=f'^{IDENTIFIER}$')
    password: str = Field(min_length=1, max_length=256)


class AccountInput(Credentials):
    role: Literal['officer', 'legal', 'translator', 'admin']
    station: str | None = Field(default=None, pattern=f'^{IDENTIFIER}$')
    password: str = Field(min_length=12, max_length=256)

    @model_validator(mode='after')
    def validate_station(self):
        if (self.role == 'officer') != bool(self.station):
            raise ValueError('Enter a police station ID for IO accounts only.')
        return self


class AccountChange(Input):
    enabled: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=256)


class ReviewInput(Input):
    fingerprint: str = Field(pattern='^[a-f0-9]{64}$')
    outcome: Literal['verified', 'needs_correction']
    note: str = Field(min_length=1, max_length=2000)


class TranslationReview(ReviewInput):
    passage_id: str = Field(pattern=r'^H\d+$')


def require_role(request, *roles):
    principal = getattr(request.state, 'principal', None)
    if not principal or principal['role'] not in roles:
        raise HTTPException(403, 'This action is restricted to the assigned workspace role.')
    return principal['id']


@router.get('/session')
def session(request: Request):
    return {'mode': 'pilot' if request.app.state.pilot else 'demo',
            'principal': getattr(request.state, 'principal', None)}


@router.post('/session', status_code=201)
def login(request: Request, body: Credentials, response: Response):
    pilot = request.app.state.pilot
    if not pilot:
        raise HTTPException(409, 'Account sign-in is available in the authenticated workspace.')
    with request.app.state.store.connection() as conn:
        principal = pilot.sign_in(body.username, body.password, conn)
        if not principal:
            raise HTTPException(401, 'The username or password is incorrect.')
        token = secrets.token_urlsafe(32)
        expires = int(time.time()) + SESSION_SECONDS
        conn.execute('DELETE FROM account_sessions WHERE expires_at<=?', (int(time.time()),))
        conn.execute('DELETE FROM account_sessions WHERE token_hash=?',
                     (digest(request.cookies.get(COOKIE, '').encode()),))
        conn.execute('INSERT INTO account_sessions VALUES (?, ?, ?)', (digest(token.encode()), body.username, expires))
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite='strict',
                        secure=request.url.scheme == 'https')
    return principal


@router.delete('/session')
def logout(request: Request, response: Response):
    with request.app.state.store.connection() as conn:
        conn.execute('DELETE FROM account_sessions WHERE token_hash=?',
                     (digest(request.cookies.get(COOKIE, '').encode()),))
    response.delete_cookie(COOKIE)
    return {'signed_out': True}


@router.get('/accounts')
def accounts(request: Request):
    require_role(request, 'admin')
    pilot = request.app.state.pilot
    bootstrap = [{'id': key, 'role': value['role'], 'station': value.get('station'), 'enabled': True,
                  'managed': False} for key, value in sorted(pilot.accounts.items())]
    with request.app.state.store.connection() as conn:
        rows = conn.execute('SELECT id, role, station, enabled FROM managed_accounts ORDER BY id')
        return bootstrap + [dict(row) | {'managed': True} for row in rows]


@router.post('/accounts', status_code=201)
def create_account(request: Request, body: AccountInput):
    actor = require_role(request, 'admin')
    hashed = password_hash(body.password)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if (body.username in request.app.state.pilot.accounts
                or conn.execute('SELECT 1 FROM managed_accounts WHERE id=?', (body.username,)).fetchone()):
            raise HTTPException(409, 'That account ID is already in use.')
        conn.execute('INSERT INTO managed_accounts VALUES (?, ?, ?, ?, 1, ?, ?)',
                     (body.username, body.role, body.station, hashed, actor, now()))
    return {'id': body.username}


@router.patch('/accounts/{username}')
def update_account(request: Request, username: str, body: AccountChange):
    actor = require_role(request, 'admin')
    if actor == username:
        raise HTTPException(403, 'Ask another administrator to change your account.')
    if body.enabled is None and body.password is None:
        raise HTTPException(422, 'Choose an account change.')
    hashed = password_hash(body.password) if body.password else None
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if body.enabled is False and conn.execute("""
            SELECT 1 FROM evidence_custody c WHERE c.holder=? AND c.id=(
                SELECT MAX(last.id) FROM evidence_custody last WHERE last.evidence_id=c.evidence_id
            )
        """, (username,)).fetchone():
            raise HTTPException(409, 'Transfer this account’s evidence custody before disabling it.')
        if not conn.execute('UPDATE managed_accounts SET enabled=COALESCE(?, enabled), '
                            'password_hash=COALESCE(?, password_hash) WHERE id=?',
                            (body.enabled, hashed, username)).rowcount:
            raise HTTPException(404, 'Managed account not found.')
        conn.execute('DELETE FROM account_sessions WHERE principal=?', (username,))
    return {'id': username}


def review_rows(conn, kind, subject, fingerprint):
    return [dict(row) for row in conn.execute("""
        SELECT reviewer, outcome, note, created_at FROM workspace_reviews
        WHERE kind=? AND subject=? AND fingerprint=? ORDER BY id DESC LIMIT 20
    """, (kind, subject, fingerprint))]


def record_review(conn, kind, subject, fingerprint, actor, body):
    if fingerprint != body.fingerprint:
        raise HTTPException(409, 'The item changed. Reopen it before saving your review.')
    if not body.note.strip():
        raise HTTPException(422, 'Enter a review note.')
    conn.execute('INSERT INTO workspace_reviews VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)',
                 (kind, subject, fingerprint, actor, body.outcome, body.note.strip(), now()))
    return {'reviewer': actor, 'outcome': body.outcome}


def kb_table(request, table):
    if table not in REGISTRY or not issubclass(REGISTRY[table], RuleRow):
        raise HTTPException(404, 'Legal rule table not found.')
    configured = os.environ.get('SPANDAN_KB_REVIEW_DIR') or request.app.state.kb_dir
    if not configured:
        raise HTTPException(409, 'Ask an administrator to configure a KB review folder.')
    root = Path(configured).resolve()
    try:
        sources = {r.source_id: r.model_dump(mode='json') for r in load_table(root, 'sources/sources.jsonl')}
        rows = load_table(root, table)
        manifest = (root / 'RELEASE.json').read_bytes()
        version = json.loads(manifest)['kb_version']
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(409, 'The KB review folder is unreadable.') from error
    if not isinstance(version, str):
        raise HTTPException(409, 'The KB review manifest is invalid.')
    return rows, sources, version


def kb_entry(row, sources, version):
    data = row.model_dump(mode='json', by_alias=True)
    citations = [{**ref, 'url': sources[ref['source_id']]['url'], 'sha256': sources[ref['source_id']]['sha256']}
                 for ref in data['sources'] if ref['source_id'] in sources]
    fingerprint = digest(json.dumps([version, data, citations], sort_keys=True).encode())
    return data | {'citations': citations, 'fingerprint': fingerprint}


@router.get('/kb-review')
def kb_review(request: Request, table: str = 'law/provisions.jsonl', page: int = 1):
    require_role(request, 'legal', 'approver')
    rows, sources, version = kb_table(request, table)
    page = max(1, min(page, max(1, (len(rows) + 19) // 20)))
    with request.app.state.store.connection() as conn:
        entries = [kb_entry(row, sources, version) for row in rows[(page - 1) * 20:page * 20]]
        for entry in entries:
            entry['reviews'] = review_rows(conn, 'kb', table + ':' + entry['id'], entry['fingerprint'])
    return {'version': version, 'table': table, 'tables': [k for k, model in REGISTRY.items()
            if issubclass(model, RuleRow)], 'page': page, 'total': len(rows), 'entries': entries}


class KBReview(ReviewInput):
    table: str
    rule_id: str


@router.post('/kb-review', status_code=201)
def save_kb_review(request: Request, body: KBReview):
    actor = require_role(request, 'legal', 'approver')
    rows, sources, version = kb_table(request, body.table)
    for row in rows:
        if row.id == body.rule_id:
            entry = kb_entry(row, sources, version)
            if entry['fingerprint'] == body.fingerprint:
                if len(entry['citations']) != len(entry['sources']):
                    raise HTTPException(409, 'Resolve the missing source citations first.')
                with request.app.state.store.connection() as conn:
                    return record_review(conn, 'kb', body.table + ':' + row.id, entry['fingerprint'], actor, body)
    raise HTTPException(409, 'The legal rule changed. Reopen it before saving your review.')


def translation_entries(conn, case_id, *, include_statements=True):
    for row in conn.execute("""
        SELECT p.document_id, p.id, p.page, p.revision, p.effective_source, p.result, p.status
        FROM passages p WHERE p.document_id=? OR (? AND p.document_id IN (
            SELECT document_id FROM witness_statements WHERE case_id=?
        )) ORDER BY p.document_id<>?, p.document_id, p.ordinal
    """, (case_id, include_statements, case_id, case_id)):
        entry = dict(row)
        raw = entry.pop('result')
        result = json.loads(raw) if raw else {}
        attempts = result.get('attempts', [])
        if entry['status'] == 'pass' and historical_translation_issue(entry['effective_source'], result):
            entry['status'] = 'needs_recheck'
        entry['english'] = result.get('checked_english') if entry['status'] == 'pass' else None
        entry['candidates'] = attempts[-1].get('translations', {}) if attempts else {}
        entry['fingerprint'] = digest(json.dumps([entry, raw], sort_keys=True).encode()) if raw else None
        yield entry


@router.get('/cases/{case_id}/translation-review')
def translation_review(request: Request, case_id: str):
    require_role(request, 'translator')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        entries = list(translation_entries(conn, case_id))
        for item in entries:
            item['reviews'] = review_rows(conn, 'translation', item['document_id'] + ':' + item['id'], item['fingerprint'])
    return entries


@router.post('/cases/{case_id}/translation-review', status_code=201)
def save_translation_review(request: Request, case_id: str, body: TranslationReview):
    actor = require_role(request, 'translator')
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        for item in translation_entries(conn, case_id):
            if item['id'] == body.passage_id and item['fingerprint'] == body.fingerprint:
                if body.outcome == 'verified' and not item['english']:
                    raise HTTPException(409, 'Only a checked translation can be verified.')
                return record_review(conn, 'translation', item['document_id'] + ':' + item['id'],
                                     item['fingerprint'], actor, body)
    raise HTTPException(409, 'The translation changed. Reopen it before saving your review.')
