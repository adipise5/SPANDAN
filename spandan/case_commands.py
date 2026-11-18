"""Durable case commands issued by the workspace."""

import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .accounts import allows_case_route, can_open_case
from .store import encode, now

router = APIRouter(prefix='/api/cases/{case_id}/commands')


def install(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS case_commands (
            id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES documents(id),
            actor TEXT, action TEXT NOT NULL, request TEXT NOT NULL, version TEXT NOT NULL,
            created_at TEXT NOT NULL, outcome TEXT
        );
        CREATE INDEX IF NOT EXISTS case_commands_pending ON case_commands(case_id, outcome);
    """)


def enqueue(request, case_id, action, version, **payload):
    key = request.headers.get('Idempotency-Key', '')
    if not re.fullmatch(r'[a-f0-9]{32}', key):
        raise HTTPException(422, 'Send a 32-character command ID.')
    state = request.app.state
    principal = request.state.principal['id'] if state.pilot else None
    data = encode({'id': key, 'action': action, 'target': case_id, **payload})
    expected = request.headers.get('If-Match', version)
    with state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        prior = conn.execute('SELECT * FROM case_commands WHERE id=?', (key,)).fetchone()
        if prior:
            if (prior['case_id'], prior['actor'], prior['request']) != (case_id, principal, data):
                raise HTTPException(409, 'The command ID is already in use.')
        else:
            if expected != version:
                raise HTTPException(409, 'The case changed. Reopen the current findings before running this action.')
            conn.execute('INSERT INTO case_commands VALUES (?, ?, ?, ?, ?, ?, ?, NULL)',
                         (key, case_id, principal, action, data, version, now()))
    state.pipeline.notify(case_id)
    return JSONResponse({'command_id': key, 'status_url': f'/api/cases/{case_id}/commands/{key}'}, status_code=202)


def pending(conn, case_id):
    row = conn.execute('SELECT request FROM case_commands WHERE case_id=? AND outcome IS NULL ORDER BY rowid LIMIT 1',
                       (case_id,)).fetchone()
    return json.loads(row['request']) if row else None


def existing_outcome(conn, request):
    row = conn.execute('SELECT outcome FROM case_commands WHERE id=?', (request.get('id'),)).fetchone()
    return json.loads(row['outcome']) if row and row['outcome'] else None


def check_current(conn, state, request, version):
    row = conn.execute('SELECT * FROM case_commands WHERE id=?', (request.get('id'),)).fetchone()
    if row is None:  # compatibility with the synchronous API
        return
    if state.pilot:
        principal = state.pilot.principal(row['actor'], conn) if row['actor'] else None
        route = ['guidance', 'analyze'] if row['action'] == 'analyze' else [
            'investigation', 'updates', request['update_id'], 'impact']
        if (not principal or not can_open_case(conn, row['case_id'], principal)
                or not allows_case_route(principal['role'], 'POST', route)):
            raise HTTPException(403, 'Your access to this action has changed.')
    if row['version'] != version:
        raise HTTPException(409, 'The evidence changed. Run this action again from the current case.')


def finish(conn, request_id, outcome):
    conn.execute('UPDATE case_commands SET outcome=? WHERE id=? AND outcome IS NULL', (encode(outcome), request_id))


@router.get('/{command_id}')
def command_status(request: Request, case_id: str, command_id: str):
    state = request.app.state
    actor = request.state.principal['id'] if state.pilot else None
    with state.store.connection() as conn:
        row = conn.execute('SELECT outcome FROM case_commands WHERE id=? AND case_id=? AND actor IS ?',
                           (command_id, case_id, actor)).fetchone()
    if not row:
        raise HTTPException(404, 'Command not found.')
    if row['outcome'] is None:
        return {'status': 'pending'}
    outcome = json.loads(row['outcome'])
    return {'status': 'failed' if 'error' in outcome else 'complete', **outcome}
