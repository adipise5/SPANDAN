"""HTTP surface of the evidence layer. The exact contract is in docs/EVIDENCE_CONTRACT.md.

    GET  /api/cases/{id}/evidence                                   facts, revision, status (+ conflicts, issues, documents)
    GET  /api/cases/{id}/evidence/facts/{fact_id}/history           every version of one fact, oldest first
    POST /api/cases/{id}/evidence/facts/{fact_id}/corrections       confirm | correct | reject | reopen, against a revision
    POST /api/cases/{id}/evidence/retry                             queue a new attempt for a failed extraction
    POST /api/cases/{id}/evidence/documents/{doc}/status            an officer declares what a document is

`{id}` may be the case or one of its witness statements; the case is used either way. Access control is the app's
middleware (pilot sign-in, station scope), which already guards every /api/cases/{id}/... route.
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .evidence import ROLES, case_evidence, correct, documents, fact_history, retry_failed, root_case
from .store import DOCUMENT_STATUSES, Conflict

router = APIRouter(prefix='/api/cases/{case_id}/evidence')


class Correction(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    revision: int = Field(ge=0)  # the `revision` the officer read from GET /evidence
    version: int | None = Field(default=None, ge=1)  # optional: the fact's `version` the officer read
    officer: str = Field(min_length=1, max_length=100)  # replaced by the signed-in account in pilot mode
    action: Literal['confirm', 'correct', 'reject', 'reopen']
    reason: str = Field(min_length=1, max_length=1500)
    value: str | None = Field(default=None, max_length=300)
    role: str | None = Field(default=None, max_length=20)  # '' clears the role
    date: str | None = Field(default=None, max_length=12)  # '' clears the date
    attributes: dict[Literal['subject', 'actor', 'act', 'target'], str] | None = None

    @model_validator(mode='after')
    def check(self):
        edits = [self.value, self.role, self.date, self.attributes]
        if self.action == 'correct' and all(edit is None for edit in edits):
            raise ValueError('Say what to correct: value, role, date or attributes.')
        if self.action != 'correct' and any(edit is not None for edit in edits):
            raise ValueError('Only a correction changes the record.')
        if self.role and self.role not in ROLES:
            raise ValueError('Choose a supported role.')
        if self.attributes and any(len(text) > 180 for text in self.attributes.values()):
            raise ValueError('An attribute is at most 180 characters.')
        return self


class DocumentStatus(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    revision: int = Field(ge=0)  # document_status.revision from GET /evidence
    officer: str = Field(min_length=1, max_length=100)
    document_status: Literal['complaint', 'draft_fir', 'registered_fir', 'uncertain']
    reason: str | None = Field(default=None, max_length=1500)


def _case(request, case_id):
    with request.app.state.store.connection() as conn:
        root = root_case(conn, case_id)
    if root is None:
        raise HTTPException(404, 'Case not found.')
    return root


def _officer(request, given):
    return request.state.principal['id'] if request.app.state.pilot else given


@router.get('')
def read_evidence(request: Request, case_id: str):
    case = _case(request, case_id)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        return case_evidence(conn, case)


@router.get('/facts/{fact_id}/history')
def read_history(request: Request, case_id: str, fact_id: str):
    case = _case(request, case_id)
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        versions = fact_history(conn, case, fact_id)
    if versions is None:
        raise HTTPException(404, 'Fact not found.')
    return {'id': fact_id, 'versions': versions}


@router.post('/facts/{fact_id}/corrections', status_code=201)
def correct_fact(request: Request, case_id: str, fact_id: str, body: Correction):
    case = _case(request, case_id)
    change = body.model_dump()
    change['officer'] = _officer(request, body.officer)
    try:
        return correct(request.app.state.store, case, fact_id, change)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:  # includes store.Conflict? No: Conflict is handled by the app and is a ValueError subclass
        if isinstance(error, Conflict):
            raise
        raise HTTPException(422, str(error)) from error


@router.post('/retry', status_code=202)
def retry(request: Request, case_id: str):
    case = _case(request, case_id)
    queued = retry_failed(request.app.state.store, case)
    if not queued:
        raise Conflict('No failed extraction needs a retry.')
    request.app.state.pipeline.notify(case)
    return {'queued': queued}


@router.post('/documents/{document_id}/status', status_code=201)
def declare_status(request: Request, case_id: str, document_id: str, body: DocumentStatus):
    case = _case(request, case_id)
    with request.app.state.store.connection() as conn:
        known = {document['id'] for document in documents(conn, case)}
    if document_id not in known:
        raise HTTPException(404, 'Document not found.')
    assert body.document_status in DOCUMENT_STATUSES
    record = request.app.state.store.classify(document_id, body.document_status, _officer(request, body.officer),
                                              body.revision, body.reason)
    if record is None:
        raise HTTPException(404, 'Document not found.')
    return record
