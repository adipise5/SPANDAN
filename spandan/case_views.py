"""v3 read-only case views: the whole case side by side in the original and English, and the raw documents.

Officers asked for the brief and its translation in one obvious place, and for the uploaded files themselves. Both views
only read what the pipeline already stored; nothing here calls a model.
"""

import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

router = APIRouter(prefix='/api/cases/{case_id}')

INLINE = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
          '.txt': 'text/plain; charset=utf-8'}


def case_documents(conn, case_id):
    """The complaint first, then every statement attached to it, in upload order."""
    root = conn.execute('SELECT id FROM documents WHERE id=? AND id NOT IN (SELECT document_id FROM witness_statements)',
                        (case_id,)).fetchone()
    if root is None:
        raise HTTPException(404, 'Case not found.')
    rows = conn.execute('''
        SELECT d.id, d.filename, d.format, d.sha256, d.received_at, length(d.original) AS size, w.reporter
        FROM documents d LEFT JOIN witness_statements w ON w.document_id=d.id
        WHERE d.id=? OR w.case_id=? ORDER BY (d.id != ?), d.received_at
    ''', (case_id, case_id, case_id)).fetchall()
    return [dict(row) for row in rows]


def english_for(status, result):
    """The English to show for a passage, and how far it can be trusted."""
    if not result:
        return None, 'waiting'
    if status == 'pass':
        return result.get('checked_english'), 'checked'
    attempt = (result.get('attempts') or [{}])[-1]
    drafts = [text for text in (attempt.get('translations') or {}).values() if text]
    if status == 'form':
        return None, 'form'
    return (drafts[0] if drafts else None), ('draft' if drafts else 'waiting')


@router.get('/translation')
def translation(request: Request, case_id: str):
    """Every passage of every document in the case: original, English and the English's status."""
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        documents = case_documents(conn, case_id)
        out = []
        for doc in documents:
            passages = []
            for row in conn.execute('SELECT id, page, source, effective_source, status, result FROM passages '
                                    'WHERE document_id=? ORDER BY ordinal', (doc['id'],)):
                result = json.loads(row['result']) if row['result'] else None
                english, trust = english_for(row['status'], result)
                passages.append({'id': row['id'], 'page': row['page'], 'source': row['source'],
                                 'effective_source': row['effective_source'], 'status': row['status'],
                                 'english': english, 'english_status': trust,
                                 'language': ((result or {}).get('language') or {}).get('language'),
                                 'reason': (result or {}).get('reason') if row['status'] in ('clarify', 'unresolved', 'form') else None})
            out.append({**{k: doc[k] for k in ('id', 'filename', 'reporter', 'received_at')}, 'passages': passages})
    return {'documents': out}


@router.get('/documents')
def documents(request: Request, case_id: str):
    """The uploaded files of the case: complaint, statements and investigation evidence, with their fingerprints."""
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        docs = case_documents(conn, case_id)
        for doc in docs:
            doc['text'] = conn.execute('SELECT source_text FROM documents WHERE id=?', (doc['id'],)).fetchone()[0]
            doc['inline'] = Path(doc['filename']).suffix.lower() in INLINE
            doc['role'] = 'Complaint' if doc['id'] == case_id else 'Statement'
        evidence = [dict(row) for row in conn.execute('''
            SELECT id, filename, kind, sha256, acquired_at, source, uploaded_by, uploaded_at, length(original) AS size
            FROM investigation_evidence WHERE case_id=? ORDER BY uploaded_at''', (case_id,))]
    return {'documents': docs, 'evidence': evidence}


@router.get('/documents/{document_id}/file')
def document_file(request: Request, case_id: str, document_id: str):
    """One uploaded file, shown in the browser where it can be (PDF, image, text) and downloaded otherwise."""
    with request.app.state.store.connection() as conn:
        if document_id not in {doc['id'] for doc in case_documents(conn, case_id)}:
            raise HTTPException(404, 'Document not found in this case.')
        row = conn.execute('SELECT filename, original FROM documents WHERE id=?', (document_id,)).fetchone()
    media = INLINE.get(Path(row['filename']).suffix.lower())
    disposition = 'inline' if media else 'attachment'
    return Response(row['original'], media_type=media or 'application/octet-stream',
                    headers={'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(row['filename'])}",
                             'X-Content-Type-Options': 'nosniff'})
