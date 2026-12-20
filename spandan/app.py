import logging
import os
import shutil
import threading
from contextlib import asynccontextmanager, contextmanager
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import quote

# Reading the Gazette PDFs makes pypdf warn about fonts it does not need; keep real errors only.
logging.getLogger('pypdf').setLevel(logging.ERROR)

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .case_commands import router as command_router
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool

from .accounts import (
    allows_case_route, can_open_case, install as install_accounts, review_rows,
    router as accounts_router, session_principal, translation_entries,
)

from .claim_graph import GRAPH_VERSION, build as build_graph, validate_decision
from .claim_store import audit_runs, case_rows, record_decision, retry_run
from .chargesheet import router as chargesheet_router
from .supervision import router as supervision_router
from .workspace import router as workspace_router
from .brief_api import router as brief_router
from .case_views import router as case_views_router
from .claims import VERSION as CLAIMS_VERSION
from .component3_api import (auto_analysis_request, install as install_guidance, kb_release, router as guidance_router,
                             run_analysis)
from .intake import IMAGE_SIGNATURES, MAX_PASSAGE, MAX_UPLOAD, IntakeError, UploadLanguage, extract, normalize, segment
from .investigation import install as install_investigation, router as investigation_router
from .impact import router as impact_router, run_impact_check
from .models import NLI_DIR, NLI_FILES, LocalModels, ResponseCache, models_available, single_model
from .pilot import Pilot
from .pipeline import Busy, Pipeline, case_summary, describe as describe_pipeline, next_work
from .quality import install as install_quality, router as quality_router
from . import questions as question_card
from .evidence_api import router as evidence_router
from .store import Conflict, DOCUMENT_STATUSES, Store
from .validation import LANGUAGES, VALIDATOR_VERSION, historical_translation_issue, passed_all_layers

WEB = Path(__file__).parent / 'web'


@contextmanager
def _worker_lock(folder):
    with (folder / 'worker.lock').open('a+b') as lock:
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Review(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    revision: int = Field(ge=1)
    officer: str = Field(min_length=1, max_length=100)
    action: Literal['clarify', 'unresolved', 'retry', 'choose']
    answer: str = Field(default='', max_length=MAX_PASSAGE)
    # v3: 'choose' picks one of the two model translations; the checker then verifies it against the original.
    version: Literal['A', 'B'] | None = None
    corrected_source: str = Field(default='', max_length=MAX_PASSAGE)
    language: str = Field(default='', max_length=3)

    @model_validator(mode='after')
    def validate_review(self):
        if self.language and self.language not in LANGUAGES:
            raise ValueError('Choose a supported language code.')
        if self.action == 'clarify' and (not self.answer or not (self.corrected_source or self.language)):
            raise ValueError('Record the answer and a corrected passage or confirmed language.')
        if self.action == 'choose' and (not self.version or not self.answer):
            raise ValueError('Choose an English version and say why it matches the original.')
        if self.action == 'unresolved' and not self.answer:
            raise ValueError('Record why the complainant is uncertain.')
        if self.action != 'clarify' and (self.corrected_source or self.language):
            raise ValueError('Only a clarification can change the effective source or language.')
        self.corrected_source = normalize(self.corrected_source)
        return self


class CardAnswer(BaseModel):
    """v7.3: one answer on the case question card (spandan/questions.py)."""
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    document_id: str = Field(min_length=1, max_length=64)
    passage_id: str = Field(min_length=1, max_length=32)
    revision: int = Field(ge=1)
    action: Literal['confirm', 'clarify', 'unresolved', 'retry', 'choose']
    version: Literal['A', 'B'] | None = None
    answer: str = Field(default='', max_length=MAX_PASSAGE)
    corrected_source: str = Field(default='', max_length=MAX_PASSAGE)
    language: str = Field(default='', max_length=3)


class CardAnswers(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    officer: str = Field(min_length=1, max_length=100)
    answers: list[CardAnswer] = Field(min_length=1, max_length=200)


class Feedback(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    revision: int = Field(ge=1)
    officer: str = Field(min_length=1, max_length=100)
    kind: Literal['possible_escape', 'false_alarm', 'readback_conflict', 'downstream_conflict', 'audit_note']
    detail: str = Field(min_length=1, max_length=2000)


class ClaimDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    version: str = Field(min_length=64, max_length=64)
    target: str = Field(min_length=24, max_length=24)
    officer: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=1500)
    action: Literal['confirm', 'correct', 'unresolved', 'prefer', 'merge', 'retry', 'add']
    other: str | None = Field(default=None, max_length=24)
    field: Literal['text', 'kind', 'actor', 'act', 'object', 'place', 'time', 'quantity', 'knowledge',
                   'evidentiality', 'polarity', 'certainty'] | None = None
    value: str | None = Field(default=None, max_length=500)
    # v3: further details corrected in the same decision ('' clears a detail), so one correction cannot be refused
    # because another detail of the same claim is still wrong.
    also: dict[Literal['kind', 'actor', 'act', 'object', 'place', 'time', 'quantity', 'knowledge', 'evidentiality',
                       'polarity', 'certainty'], str] = Field(default_factory=dict, max_length=10)

    @model_validator(mode='after')
    def check_action(self):
        if self.also and self.action not in ('correct', 'add'):
            raise ValueError('Further details can only be changed with a correction.')
        if self.action == 'correct' and len(self.also) > 4:
            raise ValueError('Correct at most four further details in one decision.')
        if self.action == 'add' and not self.value:
            raise ValueError('Say what happened in a word or two, for example "offered to sell".')
        if self.action == 'correct' and not self.field:
            raise ValueError('Select which field to correct.')
        if self.action in ('prefer', 'merge') and not self.other:
            raise ValueError('Select the claim or entity for this decision.')
        return self


def _quiet(function, *args):
    try:
        function(*args)
    except Exception:
        pass  # the caller that needs the KB reports the error


def brief_tables(state):
    return kb_release(state)[2] if state.kb_dir else {}


def create_app(data_dir=None, models_factory=LocalModels, kb_dir=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.pilot = Pilot.from_environment()
        store = Store(data_dir or os.environ.get('SPANDAN_DATA_DIR', 'data'))
        with _worker_lock(store.folder):
            store.recover()
            with store.connection() as conn:
                install_guidance(conn, bool(app.state.pilot))
                install_investigation(conn)
                install_accounts(conn)
                install_quality(conn)
            app.state.kb_dir = kb_dir or os.environ.get('SPANDAN_KB_DIR')
            models = models_factory()
            if hasattr(models, 'cache') and os.environ.get('SPANDAN_MODEL_CACHE', '1') != '0':
                models.cache = ResponseCache(store.folder / 'model_cache.sqlite3')
            app.state.store, app.state.models = store, models
            app.state.pipeline = Pipeline(store, models, {
                'analyze': lambda case_id, request: run_analysis(app.state, case_id, request),
                'check_impact': lambda case_id, request: run_impact_check(app.state, case_id, request),
            }, kb=lambda: brief_tables(app.state),
                auto=lambda case_id: auto_analysis_request(app.state, case_id))
            if app.state.kb_dir:  # v2: validate the KB once in the background, so the first brief does not wait for it
                threading.Thread(target=lambda: _quiet(brief_tables, app.state), name='spandan-kb-warm', daemon=True).start()
            app.state.pipeline.start()
            try:
                yield
            finally:
                app.state.pipeline.stop()
                models.close()

    app = FastAPI(title='SPANDAN', version='0.3.0', lifespan=lifespan, docs_url=None, redoc_url=None)
    app.include_router(guidance_router)
    app.include_router(investigation_router)
    app.include_router(impact_router)
    app.include_router(chargesheet_router)
    app.include_router(command_router)
    app.include_router(supervision_router)
    app.include_router(workspace_router)
    app.include_router(brief_router)
    app.include_router(case_views_router)
    app.include_router(accounts_router)
    app.include_router(quality_router)
    app.include_router(evidence_router)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])
    app.mount('/assets', StaticFiles(directory=WEB, check_dir=False), name='assets')

    @app.middleware('http')
    async def local_request(request, call_next):
        origin = request.headers.get('origin')
        fetch_site = request.headers.get('sec-fetch-site')
        if fetch_site == 'cross-site' or (origin and origin != f'{request.url.scheme}://{request.headers.get("host")}'):
            return JSONResponse({'detail': 'Open the app from its local address.'}, status_code=403)
        pilot = request.app.state.pilot
        path = request.url.path
        if pilot and (path == '/' or path.startswith('/api/')):
            def identify():
                with request.app.state.store.connection() as conn:
                    return session_principal(pilot, conn, request) or pilot.authenticate(
                        request.headers.get('authorization', ''), conn)

            principal = await run_in_threadpool(identify)
            public = path.rstrip('/') == '/api/session' or (
                path == '/' and any(a['role'] == 'admin' for a in pilot.accounts.values()))
            if not principal and not public:
                headers = {'Cache-Control': 'no-store'}
                if not any(a['role'] == 'admin' for a in pilot.accounts.values()):
                    headers['WWW-Authenticate'] = 'Basic realm="SPANDAN Pilot", charset="UTF-8"'
                return JSONResponse({'detail': 'Pilot sign-in required.'}, status_code=401,
                                    headers=headers)
            request.state.principal = principal
            parts = path.rstrip('/').split('/')
            if parts[1:3] == ['api', 'cases']:
                role = principal['role']
                if (len(parts) == 3 and (role == 'admin' or
                        request.method == 'POST' and role != 'officer')) or (
                        len(parts) >= 4 and not allows_case_route(role, request.method, parts[4:])):
                    return JSONResponse({'detail': 'This action is restricted to the assigned workspace role.'},
                                        status_code=403, headers={'Cache-Control': 'no-store'})
                if len(parts) >= 4:
                    with request.app.state.store.connection() as conn:
                        if not can_open_case(conn, parts[3], principal):
                            return JSONResponse({'detail': 'Case not found.'}, status_code=404,
                                                headers={'Cache-Control': 'no-store'})
        if request.method == 'POST':
            length = request.headers.get('content-length')
            if length is None or not length.isdecimal():
                return JSONResponse({'detail': 'A valid request length is required.'}, status_code=411)
            if int(length) > MAX_UPLOAD + 64 * 1024:
                return JSONResponse({'detail': 'The upload limit is 10 MB.'}, status_code=413)
        response = await call_next(request)
        parts = path.rstrip('/').split('/')
        if request.method in ('POST', 'PATCH') and len(parts) >= 4 and parts[1:3] == ['api', 'cases']                 and response.status_code < 400:
            request.app.state.pipeline.notify(parts[3])  # an officer acted: move the case graph forward
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        # v3: the Documents tab previews an authorised case file in a same-origin frame; nothing else may be framed.
        framed = "'self'" if '/documents/' in path and path.endswith('/file') else "'none'"
        response.headers['Content-Security-Policy'] = (
            f"default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors {framed}; form-action 'self'"
        )
        return response

    @app.exception_handler(Conflict)
    @app.exception_handler(Busy)
    def conflict_handler(_, error):
        return JSONResponse({'detail': str(error)}, status_code=409)

    @app.get('/api/pipeline')
    def pipeline_graph(request: Request):
        """The compiled LangGraph (nodes, edges, steps, models), drawn by the workspace's pipeline view."""
        return describe_pipeline(request.app.state.models)

    @app.get('/api/cases/{case_id}/pipeline')
    def pipeline_status(request: Request, case_id: str):
        """Where the case sits in the LangGraph pipeline, with its recent node history."""
        case_or_404(request, case_id)
        return request.app.state.pipeline.status(request.app.state.pipeline.root(case_id))

    @app.get('/', include_in_schema=False)
    def index():
        return FileResponse(WEB / 'index.html')

    @app.get('/api/status')
    def status(request: Request):
        from .build_info import application_revision
        models = request.app.state.models
        available = models.inventory()
        required = list(dict.fromkeys((models.a, models.b)))
        nli = all((NLI_DIR / file).is_file() for file in NLI_FILES)
        configured = models_available(models, available)
        return {'ready': nli and configured and all(model in available for model in required),
                'application_revision': application_revision(),
                'models': [{'name': model, 'ready': model in available} for model in required],
                'nli': nli, 'single_model': single_model(models), 'validator_version': VALIDATOR_VERSION,
                'capabilities': {'typed_intake': True, 'ocr': bool(shutil.which('tesseract')),
                                 'pdf_rasterizer': bool(shutil.which('pdftoppm')),
                                 'vision_model': os.environ.get('SPANDAN_OCR_MODEL') or None,
                                 'kb_configured': request.app.state.kb_dir is not None},
                'claim_version': CLAIMS_VERSION, 'graph_version': GRAPH_VERSION}

    @app.get('/api/cases')
    def cases(request: Request):
        principal = request.state.principal if request.app.state.pilot else None
        store = request.app.state.store
        rows = store.list(principal['id'] if principal else None,
                          station_scoped=bool(principal and principal['role'] == 'officer'),
                          station=principal['station'] if principal else None)
        if principal and principal['role'] not in ('officer', 'approver'):
            return rows
        with store.connection() as conn:
            conn.execute('BEGIN')
            if principal:
                rows = [row for row in rows if can_open_case(conn, row['id'], principal)]
            for row in rows:
                row['next_work'] = next_work(case_summary(conn, row['id']))
        return rows

    @app.post('/api/cases', status_code=202)
    def create_case(request: Request, file: UploadFile = File(), case_ref: str = Form('', max_length=100),
                    mode: Literal['live', 'deferred'] = Form('live'),
                    officer_language: Literal['en', 'hi', 'gu'] = Form('en'),
                    parent_case: str = Form('', max_length=32), reporter: str = Form('', max_length=100),
                    source_language: UploadLanguage = Form(''),
                    document_status: Literal['complaint', 'draft_fir', 'registered_fir', 'uncertain'] | None = Form(None),
                    statement_date: date | None = Form(None)):
        store = request.app.state.store
        principal = request.state.principal if request.app.state.pilot else None
        if parent_case:
            if not reporter.strip():
                raise HTTPException(422, 'Enter the witness name or reference.')
            with store.connection() as conn:
                if principal and not can_open_case(conn, parent_case, principal):
                    raise HTTPException(404, 'Parent complaint not found.')
                root = conn.execute('''
                    SELECT 1 FROM documents d WHERE d.id=? AND NOT EXISTS (
                        SELECT 1 FROM witness_statements WHERE document_id=d.id
                    )
                ''', (parent_case,)).fetchone()
                if root is None:
                    raise HTTPException(404, 'Parent complaint not found.')
        data = file.file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, 'The upload limit is 10 MB.')
        filename = Path((file.filename or '').replace('\\', '/')).name
        if not filename or len(filename) > 255:
            raise HTTPException(422, 'Supply a valid document filename.')
        try:
            scanned_pages = set()
            blocks = extract(filename, data, scanned_pages=scanned_pages, language=source_language, defer_ocr=True)
            passages = segment(blocks, scanned_pages=scanned_pages)
            if not passages:
                raise IntakeError('No passages could be extracted.')
            if len(passages) > 250:
                raise IntakeError('Split documents longer than 250 passages into smaller files.')
        except IntakeError as error:
            raise HTTPException(422, str(error)) from error
        def assign_station(conn, case_id):
            if principal and principal['station'] and not parent_case:
                conn.execute('INSERT INTO case_stations VALUES (?, ?)', (case_id, principal['station']))

        if document_status is not None and document_status not in DOCUMENT_STATUSES:
            raise HTTPException(422, 'Choose a supported document status.')
        key = store.create(filename, data, case_ref.strip(), mode, officer_language, blocks, passages,
                           parent_case or None, reporter.strip(), source_language or None,
                           owner=principal['id'] if principal else None, on_create=assign_station,
                           statement_date=statement_date, defer_ocr=True, document_status=document_status)
        request.app.state.pipeline.notify(key)
        return {'id': key, 'passages': len(passages)}

    def case_or_404(request, case_id):
        case = request.app.state.store.document(case_id)
        if case is None:
            raise HTTPException(404, 'Case not found.')
        for passage in case['passages']:
            if passage['status'] == 'pass' and historical_translation_issue(
                    passage['effective_source'], passage['result'] or {}):
                passage['status'] = 'needs_recheck'
        return case

    @app.get('/api/cases/{case_id}')
    def case_detail(request: Request, case_id: str):
        case = case_or_404(request, case_id)
        if request.app.state.pilot:
            with request.app.state.store.connection() as conn:
                conn.execute('BEGIN')
                index = {row['id']: row for row in translation_entries(conn, case_id, include_statements=False)}
                for passage in case['passages']:
                    item = index.get(passage['id'])
                    if item and item['revision'] == passage['revision']:
                        passage['translation_reviews'] = review_rows(
                            conn, 'translation', case_id + ':' + passage['id'], item['fingerprint'])
        return case

    @app.get('/api/cases/{case_id}/original')
    def original(request: Request, case_id: str):
        row = request.app.state.store.original(case_id)
        if row is None:
            raise HTTPException(404, 'Case not found.')
        return Response(row['original'], media_type='application/octet-stream',
                        headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(row['filename'])}"})

    @app.get('/api/cases/{case_id}/image')
    def original_image(request: Request, case_id: str):
        row = request.app.state.store.original(case_id)
        suffix = Path(row['filename']).suffix.lower() if row else ''
        signature = IMAGE_SIGNATURES.get(suffix)
        if not signature or not row['original'].startswith(signature):
            raise HTTPException(404, 'Original image not found.')
        return Response(row['original'], media_type='image/png' if suffix == '.png' else 'image/jpeg')

    @app.get('/api/cases/{case_id}/handoff')
    def handoff(request: Request, case_id: str, finalize: bool = False):
        case = case_or_404(request, case_id)
        checked, pending = [], []
        for passage in case['passages']:
            result = passage['result']
            if passage['status'] == 'pass' and result and passed_all_layers(result):
                checked.append({'id': passage['id'], 'english': result['checked_english'], 'page': passage['page'],
                                'start': passage['start'], 'end': passage['end'], 'revision': passage['revision'],
                                'source_hash': result['evidence']['source_hash'],
                                'validator_version': result['validator_version']})
            elif passage['status'] != 'form':  # form lines are held in the case brief, not the translation
                pending.append({'id': passage['id'], 'status': passage['status']})
        if finalize and pending:
            raise HTTPException(409, 'Finalization is blocked until every passage passes verification.')
        return {'document_id': case_id, 'document_sha256': case['sha256'], 'output_language': 'en',
                'complete': not pending, 'passages': checked, 'pending': pending}

    def graph_or_404(conn, case_id):
        snapshot = case_rows(conn, case_id)
        if snapshot is None:
            raise HTTPException(404, 'Complaint not found.')
        return build_graph(snapshot)

    @app.get('/api/cases/{case_id}/graph')
    def graph(request: Request, case_id: str):
        with request.app.state.store.connection() as conn:
            conn.execute('BEGIN')
            result = graph_or_404(conn, case_id)
        result.pop('runs')
        return result

    @app.get('/api/cases/{case_id}/graph/audit')
    def graph_audit(request: Request, case_id: str):
        with request.app.state.store.connection() as conn:
            conn.execute('BEGIN')
            result = graph_or_404(conn, case_id)
            runs = audit_runs(conn, case_id)
        return {'runs': runs, 'decisions': result['decisions'], 'graph_version': result['graph_version']}

    @app.get('/api/cases/{case_id}/graph/handoff')
    def graph_handoff(request: Request, case_id: str, finalize: bool = False):
        with request.app.state.store.connection() as conn:
            conn.execute('BEGIN')
            result = graph_or_404(conn, case_id)
        checked = [c for c in result['claims'] if c['handoff']]
        ids = {c['id'] for c in checked}
        links = [link for link in result['order_links'] if set(link['claim_ids']) <= ids]
        ordered = {endpoint for link in links for endpoint in (link['from'], link['to'])}
        events = [{**{k: v for k, v in event.items() if k != 'english'}, 'unordered': event['id'] not in ordered}
                  for event in result['events'] if event['claim_id'] in ids]
        lane_ids = {event['lane_id'] for event in events}
        entities = [{**entity, 'claim_ids': [i for i in entity['claim_ids'] if i in ids],
                     'mentions': [m for m in entity['mentions'] if m['claim_id'] in ids]}
                    for entity in result['entities'] if set(entity['claim_ids']) & ids]
        pending = result['pending']
        review = [c['id'] for c in result['claims'] if not c['handoff'] and c.get('disposition') != 'other_account_preserved']
        issue_ids = [i['id'] for i in result['issues'] if not i['decision'] or i['decision']['action'] == 'unresolved']
        complete = not (pending or review or issue_ids)
        if finalize and not complete:
            raise HTTPException(409, 'Pending passages, claims or issues need review.')
        return {'case_id': case_id, 'complete': complete, 'version': result['version'], 'claims': checked,
                'entities': entities, 'events': events, 'order_links': links,
                'lanes': [lane for lane in result['lanes'] if lane['id'] in lane_ids],
                'entity_links': [link for link in result['entity_links'] if set(link['claim_ids']) <= ids],
                'pending': pending, 'review': review, 'issues': issue_ids}

    @app.post('/api/cases/{case_id}/graph/decisions', status_code=201)
    def graph_decision(request: Request, case_id: str, body: ClaimDecision):
        with request.app.state.store.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = graph_or_404(conn, case_id)
            if result['version'] != body.version:
                raise Conflict('The graph changed. Reload it before recording a decision.')
            detail = body.model_dump(exclude={'version', 'target'})
            if request.app.state.pilot:
                detail['officer'] = request.state.principal['id']
            try:
                validate_decision(result, body.target, detail)
            except (ValueError, ValidationError) as error:
                raise HTTPException(422, str(error)) from error
            key = record_decision(conn, case_id, body.target, detail)
            if body.action == 'retry':
                retry_run(conn, detail['run'], key)
        return {'id': key}

    @app.get('/api/cases/{case_id}/passages/{passage_id}/history')
    def history(request: Request, case_id: str, passage_id: str):
        history = request.app.state.store.history(case_id, passage_id)
        if history is None:
            raise HTTPException(404, 'Passage not found.')
        return history

    @app.post('/api/cases/{case_id}/passages/{passage_id}/review', status_code=202)
    def review(request: Request, case_id: str, passage_id: str, body: Review):
        detail = body.model_dump()
        if request.app.state.pilot:
            detail['officer'] = request.state.principal['id']
        update = request.app.state.store.review(case_id, passage_id, detail)
        if update is None:
            raise HTTPException(404, 'Passage not found.')
        return update

    @app.get('/api/cases/{case_id}/questions')
    def questions(request: Request, case_id: str):
        with request.app.state.store.connection() as conn:
            conn.execute('BEGIN')
            card = question_card.compose(conn, case_id)
        if card is None:
            raise HTTPException(404, 'Case not found.')
        return card

    @app.post('/api/cases/{case_id}/questions/answers')
    def question_answers(request: Request, case_id: str, body: CardAnswers):
        store = request.app.state.store
        officer = request.state.principal['id'] if request.app.state.pilot else body.officer
        with store.connection() as conn:
            conn.execute('BEGIN')
            card = question_card.compose(conn, case_id)
        if card is None:
            raise HTTPException(404, 'Case not found.')
        open_items = {(i['document_id'], i['passage_id']) for g in card['groups'] for i in g['items']}
        results = []
        for answer in body.answers:
            key = {'document_id': answer.document_id, 'passage_id': answer.passage_id}
            if (answer.document_id, answer.passage_id) not in open_items:
                results.append({**key, 'ok': False, 'error': 'This item is not open on the case card. Reload it.'})
                continue
            try:
                detail = Review(**question_card.review_from_answer(answer.model_dump(), officer)).model_dump()
                detail['via'] = 'question_card'
                if answer.action == 'confirm' and not answer.answer:
                    detail['prefilled'] = True
                update = store.review(answer.document_id, answer.passage_id, detail)
                results.append({**key, 'ok': update is not None, **(update or {'error': 'Passage not found.'})})
            except (ValueError, ValidationError, Conflict) as error:
                results.append({**key, 'ok': False, 'error': str(error).replace('Value error, ', '')})
        return {'results': results, 'applied': sum(r['ok'] for r in results)}

    @app.post('/api/cases/{case_id}/passages/{passage_id}/feedback', status_code=201)
    def feedback(request: Request, case_id: str, passage_id: str, body: Feedback):
        detail = body.model_dump()
        if request.app.state.pilot:
            detail['officer'] = request.state.principal['id']
        key = request.app.state.store.add_feedback(case_id, passage_id, **detail)
        if key is None:
            raise HTTPException(404, 'Passage not found.')
        return {'id': key}

    return app


app = create_app()
