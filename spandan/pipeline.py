"""The SPANDAN case pipeline: one LangGraph state machine per case.

Every complaint is a LangGraph thread (thread_id = case id). Automatic nodes do
the model work and write their results to SQLite. Officer gates pause the graph
with ``interrupt()`` until someone acts in the workspace. Every officer action
returns to ``route``, which sends any new or corrected text through translation
and its checks before anything downstream runs. The checkpointer saves the
graph position, so a restarted app continues each case where it stopped.

    START -> route --next_gate()--> brief -> route                      (v2: rules-only case sheet, < 1 s)
                                --> translate -> check_translation -> extract_claims -> extract_evidence -> route
                                --> officer gate --interrupt/resume--> route | analyze_sections | assess_impact
    analyze_sections, assess_impact -> route
"""

import itertools
import logging
import operator
import os
import queue
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from . import events, shadow
from .claim_store import next_batch, save_batch
from .case_commands import existing_outcome, finish, install as install_commands, pending
from .claims import ClaimExtractor, failed_runs
from .intake import MAX_PASSAGE
from .rules import Masker
from .validation import QUESTIONS, VALIDATOR_VERSION, Validator, passed_all_layers

LOGGER = logging.getLogger('spandan.pipeline')

# Officer gates in lifecycle order. The text is shown in the workspace and the docs.
GATES = {
    'review_text': 'Officer clarifies passages that failed the translation check',
    'review_claims': 'Officer resolves escalated claims and timeline conflicts',
    'review_fir': 'Officer runs section analysis, drafts the FIR; approver signs the exact draft; officer registers it',
    'start_plan': 'Officer starts the investigation plan from the registered FIR',
    'investigate': 'Officer completes plan steps and checks the impact of new statements',
    'police_report': 'Officer prepares the police report and sends it for review',
    'supervisory_review': 'Reviewer recommends approval or returns the report',
    'court_follow_up': 'Approved report is filed; court follow-up is recorded',
}
AUTOMATIC = {
    'brief': 'Rules read the form header, cite the KB for each section, build the checklist and skip form lines',
    'read_case': 'Model B reads the facts the rules could not settle, from the sentences that matter; checklist refines',
    'route': 'next_gate() reads the case from SQLite: brief, then the case reading, queued text, claims, then the earliest open gate',
    'translate': 'Model A identifies the language and translates each queued passage; rules check L0 and L1',
    'check_translation': 'Model B and the NLI model check every translated passage (L2, L3, second translation)',
    'extract_claims': 'Model A extracts quoted claims; model B and NLI verify them',
    'extract_evidence': 'Model A extracts source-backed facts; model B, NLI and rules verify them against the original',
    'analyze_sections': 'Retrieve BNS candidates from the signed KB and verify each legal element',
    'assess_impact': 'Re-run the legal check for a new statement and compare with the baseline',
}
ACTIONS = {'analyze': 'analyze_sections', 'check_impact': 'assess_impact'}
# What the officer is told when an action waits on an earlier step, in the words and tab names of the workspace.
BLOCKED = {
    'review_text': 'Some wording failed a check. Decide those sections on the Text tab first; then run this step.',
    'review_claims': 'A few account details still need a decision. Decide them on the Accounts tab first; then run this step.',
    'supervisory_review': 'The report is waiting for supervisory review.',
    'court_follow_up': 'The report is approved; record court follow-up on the Court tab.',
}
MODEL_NODES = ['read_case', 'translate', 'check_translation', 'extract_claims', 'extract_evidence']
GRAPH_REVISION = 5  # bump when node names change, so old checkpoints are not resumed into missing nodes
# Which officer gates may start which automatic action.
ALLOWED = {'review_fir': ('analyze', 'check_impact'), 'start_plan': ('check_impact',), 'investigate': ('check_impact',),
           'police_report': ('check_impact',)}


def _recent(old, new):
    return (old + new)[-60:]


class CaseState(TypedDict, total=False):
    case_id: str
    stage: str
    request: dict | None
    outcome: dict | None
    log: Annotated[list[dict], _recent]


@dataclass(frozen=True)
class Context:
    store: Any
    validator: Validator
    extractor: ClaimExtractor
    evidence: Any
    stopping: threading.Event
    actions: dict  # action name -> callable(case_id, request) returning a saved record
    kb: Any = None  # callable returning the KB tables, or None when no KB is loaded
    # v3: callable(case_id) -> True when this run has done a model batch and another case or an officer action is
    # waiting for the model worker. callable(case_id) `worked` records that a model batch ran.
    should_yield: Any = None
    worked: Any = None
    reader: Any = None  # v6: spandan.reader.CaseReader


# v3: how much model work one pass through translate -> check_translation -> extract_claims may do before the case
# returns to Route. Route then hands the worker to a waiting case or officer action. Small batches cost a little more
# total time (one more Route pass per batch) and cut how long anyone waits behind a long case.
TRANSLATE_BATCH = max(1, int(os.environ.get('SPANDAN_TRANSLATE_BATCH', '4')))
REVIEW_BATCHES = max(1, int(os.environ.get('SPANDAN_REVIEW_BATCHES', '1')))
CLAIM_BATCHES = max(1, int(os.environ.get('SPANDAN_CLAIM_BATCHES', '1')))
EVIDENCE_BATCHES = max(1, int(os.environ.get('SPANDAN_EVIDENCE_BATCHES', '1')))


# ---------------------------------------------------------------- routing

def case_summary(conn, case_id):
    """Count what is still open for a case. Used by the router and the case overview."""
    from .chargesheet import context, report_evidence_blockers
    from .component3_api import get_record, snapshot
    from .investigation import applicability, current_plan, history

    graph = snapshot(conn, case_id)
    briefed = conn.execute("SELECT 1 FROM guidance_records WHERE case_id=? AND kind='case_brief' LIMIT 1",
                           (case_id,)).fetchone() is not None
    registered = get_record(conn, case_id, 'registration')
    plan = current_plan(conn, case_id)
    draft = get_record(conn, case_id, 'police_report')
    approval = get_record(conn, case_id, 'police_report_approval')
    review = get_record(conn, case_id, 'report_review:' + draft['id']) if draft else None
    approved = bool(draft and approval and approval['draft_id'] == draft['id'])
    stale = bool(draft and not approved and draft['context_version'] != context(conn, case_id)['version'])
    # A passage the officer left open (with a reason) does not stop the case: it is excluded from claims, listed as
    # open on the FIR page, and in pilot mode it still blocks FIR approval (component3_api.approvable).
    text = [item for item in graph['pending'] if item['status'] in ('clarify', 'needs_recheck')]
    service = [item for item in text if item.get('service_pending')]
    text.sort(key=lambda item: item.get('service_pending', False))
    # Escalated claims and issues wait for an officer decision. Once the officer has decided (even 'unresolved', with
    # a reason) the case moves on; in pilot mode FIR approval still refuses open items (component3_api.approvable).
    claims = [item for item in graph['claims'] if item['status'] == 'escalated' and not item.get('decision')
              and item.get('disposition') != 'other_account_preserved']
    issues = [item for item in graph['issues'] if not item.get('decision')]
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
    updates_open = conn.execute("""
        SELECT COUNT(*) FROM guidance_records AS u
        WHERE u.case_id=? AND u.kind='officer_update' AND NOT EXISTS (
            SELECT 1 FROM guidance_records AS r WHERE r.case_id=u.case_id AND r.kind='update_impact:' || u.id
            AND r.rowid=(SELECT MAX(l.rowid) FROM guidance_records AS l WHERE l.case_id=r.case_id AND l.kind=r.kind)
            AND json_extract(r.body, '$.status') != 'verification_pending'
            AND (json_extract(u.body, '$.kind')='attachment' OR json_extract(r.body, '$.graph_version')=?)
        )
    """, (case_id, graph['version'])).fetchone()[0]
    from .evidence import ENABLED as EVIDENCE_ENABLED, work as evidence_work
    from .reader import reading_queued
    evidence_queued = len(evidence_work(conn, case_id)) if EVIDENCE_ENABLED else 0
    return {
        'title': graph['case']['case_ref'] or graph['case']['filename'],
        'received_at': graph['case']['received_at'], 'briefed': briefed,
        'registered': bool(registered), 'fir_number': registered['fir_number'] if registered else None,
        'has_plan': bool(plan), 'has_report': bool(draft),
        'graph_version': graph['version'],
        'report_evidence_left_open': (
            [b for b in report_evidence_blockers(graph) if b['role'] != 'system']
            if registered and not approved else []),
        'report_approved': approved, 'report_stale': stale,
        'report_review': review['state'] if review else None,
        'text_to_review': len(text), 'first_text_review': text[0] if text else None,
        'service_to_retry': len(service),
        'claims_to_review': bool(claims or issues),
        'text_queued': sum(item['status'] in ('queued', 'running') for item in graph['pending']),
        'text_translated': sum(item['status'] == 'review' for item in graph['pending']),
        'ocr_pending': sum(item['status'] == 'ocr_pending' for item in graph['pending']),
        'claims_queued': sum(item['status'] == 'claim_queue' for item in graph['pending']),
        'evidence_queued': evidence_queued,
        'reading_queued': briefed and reading_queued(conn, case_id),
        'processing': len(graph['pending']) - len(text),
        'tasks_open': open_steps, 'tasks_required': required,
        'tasks_overdue': overdue, 'updates_to_review': updates_open,
    }


def route(summary):
    """Pick the next node: automatic work first, then the earliest open officer gate."""
    if not summary.get('briefed', True):
        return 'brief'  # v2: the case sheet comes first, before any model runs
    if summary.get('reading_queued'):
        return 'read_case'  # v6: the checklist is what the officer acts on first
    if summary['text_queued']:
        return 'translate'
    if summary.get('text_translated'):
        return 'check_translation'  # translated but not yet checked, for example after a restart
    if summary['claims_queued']:
        return 'extract_claims'
    if summary.get('evidence_queued'):
        return 'extract_evidence'
    if summary['text_to_review']:
        return 'review_text'
    if summary['claims_to_review']:
        return 'review_claims'
    if not summary['registered']:
        return 'review_fir'
    if not summary['has_plan']:
        return 'start_plan'
    if summary['tasks_required'] or summary['updates_to_review']:
        return 'investigate'
    if summary['report_approved']:
        return 'court_follow_up'
    if summary['has_report'] and not summary['report_stale'] and summary['report_review'] in ('submitted', 'recommended'):
        return 'supervisory_review'
    return 'police_report'


def next_work(summary):
    """The workspace's 'next action' card, derived from the same route the graph takes."""
    if summary['text_to_review']:
        if summary.get('service_to_retry') == summary['text_to_review']:
            return 'retry_checks'
        return 'review_text'
    if summary.get('ocr_pending'):
        return 'wait_for_checks'
    stage = route(summary)
    if stage == 'police_report':
        if summary.get('report_evidence_left_open'):
            return 'revisit_report_evidence'
        if not summary['has_report']:
            return 'prepare_report'
        if summary['report_review'] == 'returned' and not summary['report_stale']:
            return 'correct_report'
        return 'check_report'
    return {'brief': 'wait_for_checks', 'read_case': 'wait_for_checks', 'translate': 'wait_for_checks', 'check_translation': 'wait_for_checks',
            'extract_claims': 'wait_for_checks', 'extract_evidence': 'wait_for_checks',
            'review_claims': 'review_accounts', 'investigate': 'work_investigation'}.get(stage, stage)


# ---------------------------------------------------------------- nodes

# Phase 1: log entries carry a millisecond time and a process-wide sequence number. With whole seconds, two nodes that
# finished in the same second could not be ordered (and tests/test_v3_scheduler.py compared equal timestamps).
_SEQUENCE = itertools.count(1)


def _log(node, **detail):
    return [{'node': node, 'at': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
             'seq': next(_SEQUENCE), **detail}]


def _validate(validator, passage, peers):
    try:
        masker = Masker([p['effective_source'] for p in peers])
        context = [{'id': p['id'], 'source': masker.mask(p['effective_source'][:MAX_PASSAGE])}
                   for p in peers if abs(p['ordinal'] - passage['ordinal']) == 1]
        result = validator.run(passage, masker, context, passage['officer_language'])
        if result['verdict'] == 'pass' and not passed_all_layers(result):
            raise RuntimeError('A passing result is missing required verification.')
        return result
    except Exception as error:
        LOGGER.error('Passage validation failed internally (%s).', type(error).__name__)
        return {'verdict': 'clarify', 'slot': 'service', 'validator_version': VALIDATOR_VERSION,
                'reason': 'An internal error prevented verification. Recheck this passage.',
                'question': QUESTIONS[passage['officer_language']]['service'], 'attempts': []}


def brief(state: CaseState, runtime: Runtime[Context]):
    """Rules only, no model: read the form header, look up the cited sections in the KB, build the checklist, and
    mark the header and closing lines the brief already captures so the models spend their time on the narrative."""
    from .brief_api import make_brief
    ctx = runtime.context
    record = make_brief(ctx.store, state['case_id'], ctx.kb)
    return {'stage': 'brief', 'log': _log('brief', fields=record['field_count'], sections=len(record['sections']),
                                         skipped=len(record['skip']))}


def translate(state: CaseState, runtime: Runtime[Context]):
    """Model A (the writer): language, translation and the rule checks L0-L1 for every queued passage.

    A passage that clears them is saved with status 'review' for check_translation; one that fails is held."""
    ctx, counts = runtime.context, {'translated': 0, 'held': 0}
    if ctx.worked:
        ctx.worked(state['case_id'])
    while (not ctx.stopping.is_set() and sum(counts.values()) < TRANSLATE_BATCH
           and (job := ctx.store.claim(state['case_id']))):
        passage, peers = job
        result = _validate(ctx.validator, passage, peers)
        ctx.store.finish(passage, result)
        counts['translated' if result['verdict'] in ('review', 'pass') else 'held'] += 1
    update = {'stage': 'translate'}
    if any(counts.values()):
        update['log'] = _log('translate', **counts)
    return update


def check_translation(state: CaseState, runtime: Runtime[Context]):
    """Model B (the checker) and the NLI model review every translated passage in one pass (L3, L2, second
    translation). Running all of model A's work first, then all of model B's, keeps model swaps to a minimum."""
    ctx, checked, rounds = runtime.context, {'passed': 0, 'held': 0, 'repairing': 0}, 0
    if ctx.worked:
        ctx.worked(state['case_id'])
    while not ctx.stopping.is_set() and rounds < REVIEW_BATCHES and (batch := ctx.store.claim_review(state['case_id'])):
        rounds += 1
        try:
            ctx.validator.review([result for _, result in batch])
        except Exception as error:
            LOGGER.error('Independent review failed internally (%s).', type(error).__name__)
        for passage, result in batch:
            if result['verdict'] == 'review':  # review did not complete
                result.update(verdict='clarify', slot='service', question=QUESTIONS[passage['officer_language']]['service'],
                              reason='The independent review could not complete. Recheck this passage.')
            if result['verdict'] == 'repair':  # v7.2: back to the writer with typed defects, not to the officer
                ctx.store.requeue_for_repair(passage, result)
                checked['repairing'] += 1
                continue
            ctx.store.finish(passage, result)
            checked['passed' if result['verdict'] == 'pass' else 'held'] += 1
            if shadow.active():  # v7.8: what an accepted, not yet applied change would have decided (logged only)
                with ctx.store.connection() as conn:
                    shadow.record(conn, state['case_id'], passage['id'], result, shadow.active())
    update = {'stage': 'check_translation'}
    if any(checked.values()):
        update['log'] = _log('check_translation', **checked)
    return update


def read_case(state: CaseState, runtime: Runtime[Context]):
    """v6: model B reads the situation facts the rules left to the text (spandan.reader), once per change of the
    case file. The checklist is recomputed from it on every view."""
    ctx = runtime.context
    update = {'stage': 'read_case'}
    if ctx.reader is not None and not ctx.stopping.is_set():
        if ctx.worked:
            ctx.worked(state['case_id'])
        try:
            if ctx.reader.advance(ctx.store, state['case_id']):
                last = getattr(ctx.reader, 'last', None) or {}
                answered = sum(r.get('answer') in ('yes', 'no') for r in (last.get('facts') or {}).values())
                update['log'] = _log('read_case', asked=len(last.get('asked') or []), answered=answered)
        except Exception as error:
            LOGGER.error('Case reading failed internally (%s).', type(error).__name__)
    return update


def extract_evidence(state: CaseState, runtime: Runtime[Context]):
    from .evidence import ENABLED
    ctx, processed, rounds = runtime.context, 0, 0
    if ENABLED and ctx.evidence is not None:
        if ctx.worked:
            ctx.worked(state['case_id'])
        while (not ctx.stopping.is_set() and rounds < EVIDENCE_BATCHES
               and (n := ctx.evidence.advance(ctx.store, state['case_id'], chunks=1, stopping=ctx.stopping))):
            rounds += 1
            processed += n
    update = {'stage': 'extract_evidence'}
    if processed:
        update['log'] = _log('extract_evidence', chunks=processed)
    return update


def extract_claims(state: CaseState, runtime: Runtime[Context]):
    ctx, passages, rounds = runtime.context, 0, 0
    if ctx.worked:
        ctx.worked(state['case_id'])
    while not ctx.stopping.is_set() and rounds < CLAIM_BATCHES and (batch := next_batch(ctx.store, state['case_id'])):
        rounds += 1
        try:
            results = ctx.extractor.process(batch)
        except Exception as error:
            LOGGER.error('Claim batch failed internally (%s).', type(error).__name__)
            results = failed_runs(batch)
        save_batch(ctx.store, batch, results)
        passages += len(batch)
    update = {'stage': 'extract_claims'}
    if passages:
        update['log'] = _log('extract_claims', passages=passages)
    return update


def route_node(state: CaseState):
    """The hub every path returns to. The decision itself is the conditional edge next_gate()."""
    return {'stage': 'route'}


def next_gate(state: CaseState, runtime: Runtime[Context]):
    if runtime.context.stopping.is_set():
        return END  # the app is shutting down; the case restarts from START next time
    with runtime.context.store.connection() as conn:
        conn.execute('BEGIN')
        target = route(case_summary(conn, state['case_id']))
    # v3: between bounded batches, give the worker to a waiting case or officer action. The case ends this run here
    # (as it does at shutdown) and the runner queues it again; Route rebuilds its position from the case records.
    should_yield = runtime.context.should_yield
    if target in MODEL_NODES and should_yield and should_yield(state['case_id']):
        return END
    return target


def _action_node(name):
    def node(state: CaseState, runtime: Runtime[Context]):
        request = state.get('request') or {}
        try:
            with runtime.context.store.connection() as conn:
                outcome = existing_outcome(conn, request)
            if outcome is None:
                record = runtime.context.actions[request['action']](state['case_id'], request)
                outcome = {'request_id': request.get('id'), 'record_id': record['id']}
        except Exception as error:
            status = getattr(error, 'status_code', 500)
            if status == 500:
                LOGGER.exception('Pipeline action %s failed.', name)
            detail = getattr(error, 'detail', 'The action could not complete.')
            outcome = {'request_id': request.get('id'), 'error': {'status': status, 'detail': detail}}
        with runtime.context.store.connection() as conn:
            finish(conn, request.get('id'), outcome)
        return {'stage': name, 'request': None, 'outcome': outcome,
                'log': _log(name, ok='error' not in outcome, by=request.get('officer'))}
    node.__name__ = name
    return node


def _gate(name):
    def node(state: CaseState):
        decision = interrupt({'stage': name, 'waiting_for': GATES[name]}) or {}
        action = decision.get('action', 'recheck')
        if action == 'recheck':
            return Command(goto='route', update={'stage': name})
        if action not in ALLOWED.get(name, ()):
            refused = {'request_id': decision.get('id'), 'error': {
                'status': 409, 'detail': BLOCKED.get(name, f'Finish "{GATES[name]}" before running this step.')}}
            return Command(goto='route', update={'stage': name, 'outcome': refused})
        return Command(goto=ACTIONS[action], update={'stage': name, 'request': decision,
                                                      'log': _log(name, action=action, by=decision.get('officer'))})
    node.__name__ = name
    return node


def _recorded(fn):
    """Phase 2 (O1): every log entry a node returns is also appended to the case database's hash-chained event log,
    which is never truncated (the checkpointed `log` keeps only the last 60 entries, for the workspace view)."""
    import inspect
    takes_runtime = len(inspect.signature(fn).parameters) > 1

    def node(state: CaseState, runtime: Runtime[Context]):
        result = fn(state, runtime) if takes_runtime else fn(state)
        update = result.update if isinstance(result, Command) else result
        entries = update.get('log') if isinstance(update, dict) else None
        if entries:
            with runtime.context.store.connection() as conn:
                for entry in entries:
                    events.append(conn, 'graph', state.get('case_id'), entry)
        return result
    node.__name__ = fn.__name__
    return node


def build():
    graph = StateGraph(CaseState, context_schema=Context)
    graph.add_node('route', route_node)
    graph.add_node('brief', _recorded(brief))
    graph.add_node('read_case', _recorded(read_case))
    graph.add_node('translate', _recorded(translate))
    graph.add_node('check_translation', _recorded(check_translation))
    graph.add_node('extract_claims', _recorded(extract_claims))
    graph.add_node('extract_evidence', _recorded(extract_evidence))
    for name in ACTIONS.values():
        graph.add_node(name, _recorded(_action_node(name)))
        graph.add_edge(name, 'route')
    for name in GATES:
        actions = tuple(ACTIONS[action] for action in ALLOWED.get(name, ()))
        graph.add_node(name, _recorded(_gate(name)), destinations=('route', *actions))
    graph.add_edge(START, 'route')
    graph.add_conditional_edges('route', next_gate,
                                 ['brief', 'read_case', 'translate', 'check_translation', 'extract_claims', 'extract_evidence',
                                  *GATES, END])
    graph.add_edge('brief', 'route')
    graph.add_edge('read_case', 'route')
    graph.add_edge('translate', 'check_translation')
    graph.add_edge('check_translation', 'extract_claims')
    graph.add_edge('extract_claims', 'extract_evidence')
    graph.add_edge('extract_evidence', 'route')
    return graph


# ---------------------------------------------------------------- runtime

class Busy(RuntimeError):
    """The case graph is already running (for example, still translating)."""


class Pipeline:
    """Runs case graphs: in the background after uploads and officer actions, or inline for AI actions."""

    def __init__(self, store, models, actions, path=None, kb=None, auto=None):
        from .evidence import ENABLED, EvidenceExtractor
        from .reader import ENABLED as READER_ENABLED, CaseReader
        self.store = store
        with store.connection() as conn:
            install_commands(conn)
        self.stopping = threading.Event()
        evidence = EvidenceExtractor(models) if ENABLED else None
        self.context = Context(store, Validator(models), ClaimExtractor(models), evidence, self.stopping, actions, kb,
                               should_yield=self._should_yield, worked=self._worked,
                               reader=CaseReader(models) if READER_ENABLED else None)
        self.wanted = defaultdict(int)  # officer actions waiting for each case's lock
        self.batched = set()  # cases that ran a model batch in their current run (the run may then yield)
        self.no_yield = set()  # cases run inline for an officer action: they go on to the gate
        connection = sqlite3.connect(path or store.folder / 'pipeline.sqlite3', check_same_thread=False)
        self.saver = SqliteSaver(connection)
        self.graph = build().compile(checkpointer=self.saver)
        self.locks = defaultdict(threading.Lock)
        # v7.6: callable(case_id) -> request or None, for actions the officer used to start by hand (section analysis)
        self.auto, self.auto_tried = auto, set()
        self.queue, self.queued = queue.Queue(), set()
        self.guard = threading.Lock()
        self.thread = threading.Thread(target=self._loop, name='spandan-pipeline', daemon=True)
        # v2: a second worker for rules-only work. It runs a new case's graph through the brief node and stops before
        # the first model node, so every upload in a batch gets its brief at once instead of waiting behind the model
        # work of the cases before it. The model worker then continues the same LangGraph thread.
        self.fast = queue.Queue()
        self.fast_thread = threading.Thread(target=self._fast_loop, name='spandan-brief', daemon=True)

    def start(self):
        with self.store.connection() as conn:
            cases = [row['id'] for row in conn.execute('''
                SELECT id FROM documents d WHERE NOT EXISTS (SELECT 1 FROM witness_statements WHERE document_id=d.id)
                ORDER BY rowid''')]
        for case_id in cases:
            self.notify(case_id)
        self.thread.start()
        self.fast_thread.start()

    def stop(self):
        self.stopping.set()
        self.queue.put(None)
        self.fast.put(None)
        self.thread.join()
        if self.fast_thread.is_alive():
            self.fast_thread.join()
        self.saver.conn.close()

    def root(self, document_id):
        with self.store.connection() as conn:
            row = conn.execute('SELECT case_id FROM witness_statements WHERE document_id=?', (document_id,)).fetchone()
        return row['case_id'] if row else document_id

    def notify(self, document_id):
        """Ask the background runner to move this case forward."""
        case_id = self.root(document_id)
        if not self._briefed(case_id):
            self.fast.put(case_id)  # the brief worker queues it for the model worker when it is done
            return
        with self.guard:
            if case_id in self.queued:
                return
            self.queued.add(case_id)
        self.queue.put(case_id)

    def act(self, case_id, action, timeout=None, **detail):
        return self._act(case_id, {'id': uuid4().hex, 'action': action, **detail}, timeout)

    def _act(self, case_id, request, timeout=None):
        """Run an officer-requested AI action inline and return its outcome.

        v3: the officer no longer gets "checks are still running": the model worker finishes its current bounded batch
        and yields the case lock, so the action waits for at most one batch."""
        timeout = float(os.environ.get('SPANDAN_ACTION_WAIT', '180')) if timeout is None else timeout
        lock = self.locks[case_id]
        with self.guard:
            self.wanted[case_id] += 1
        try:
            acquired = lock.acquire(timeout=timeout)
        finally:
            with self.guard:
                self.wanted[case_id] -= 1
                if not self.wanted[case_id]:
                    del self.wanted[case_id]
        if not acquired:
            raise Busy('Checks are still running for this case. Try again when they finish.')
        try:
            with self.guard:
                self.no_yield.add(case_id)  # finish any queued work and reach the gate this action resumes
            self._advance(case_id)
            values = self.graph.invoke(Command(resume=request), self._config(case_id), context=self.context)
        finally:
            with self.guard:
                self.no_yield.discard(case_id)
            lock.release()
        outcome = values.get('outcome') or {}
        if outcome.get('request_id') != request['id']:
            raise Busy('The case could not accept this action. Refresh and try again.')
        return outcome

    def status(self, case_id):
        snapshot = self.graph.get_state(self._config(case_id))
        waiting = [item.value for item in snapshot.interrupts]
        stage = waiting[0]['stage'] if waiting else (snapshot.next[0] if snapshot.next else 'route')
        return {'stage': stage, 'waiting': bool(waiting), 'running': self.locks[case_id].locked(),
                'description': GATES.get(stage) or AUTOMATIC.get(stage, ''), 'log': snapshot.values.get('log', [])}

    def _config(self, case_id):
        # The graph revision is part of the thread id: a case checkpointed by an older graph starts a fresh thread,
        # and the router rebuilds its position from the case records in SQLite.
        # v3: bounded batches take more Route passes than v2's one-node loops, so a long case needs more steps.
        return {'configurable': {'thread_id': f'{case_id}:{GRAPH_REVISION}'}, 'recursion_limit': 2000}

    def _advance(self, case_id):
        """Run until the case waits at an officer gate. Caller holds the case lock."""
        config = self._config(case_id)
        snapshot = self.graph.get_state(config)
        if snapshot.interrupts:
            payload = Command(resume={'action': 'recheck'})
        elif snapshot.next:
            payload = None  # continue a run that a crash interrupted mid-node
        else:
            payload = {'case_id': case_id}  # new case, or a run that ended at shutdown
        with self.guard:
            self.batched.discard(case_id)  # every run does at least one batch before it may yield
        self.graph.invoke(payload, config, context=self.context)

    def _worked(self, case_id):
        with self.guard:
            self.batched.add(case_id)

    def _should_yield(self, case_id):
        # Only after this run did a batch: two cases that both want the model cannot hand the worker back and forth
        # without either doing any work.
        with self.guard:
            return (case_id in self.batched and case_id not in self.no_yield
                    and (case_id in self.wanted or bool(self.queued - {case_id})))

    def _model_work_left(self, case_id):
        with self.store.connection() as conn:
            conn.execute('BEGIN')
            return route(case_summary(conn, case_id)) in MODEL_NODES

    def _briefed(self, case_id):
        with self.store.connection() as conn:
            return conn.execute("SELECT 1 FROM guidance_records WHERE case_id=? AND kind='case_brief' LIMIT 1",
                                (case_id,)).fetchone() is not None

    def _fast_loop(self):
        while not self.stopping.is_set():
            case_id = self.fast.get()
            if case_id is None:
                break
            try:
                with self.locks[case_id]:
                    if not self._briefed(case_id):
                        config = self._config(case_id)
                        snapshot = self.graph.get_state(config)
                        payload = None if snapshot.next else {'case_id': case_id}
                        self.graph.invoke(payload, config, context=self.context, interrupt_before=MODEL_NODES)
            except Exception:
                LOGGER.exception('Case brief failed for one case.')
            with self.guard:
                if case_id in self.queued:
                    continue
                self.queued.add(case_id)
            self.queue.put(case_id)

    def _loop(self):
        while not self.stopping.is_set():
            case_id = self.queue.get()
            if case_id is None:
                break
            with self.guard:
                self.queued.discard(case_id)
            try:
                with self.locks[case_id]:
                    processed_scan = self.store.process_ocr_page(case_id)
                    self._advance(case_id)
                    yielded = self._model_work_left(case_id)
                if (yielded or processed_scan) and not self.stopping.is_set():
                    self.notify(case_id)  # back of the queue: the waiting case or officer action goes first
                elif not self.stopping.is_set():
                    self._run_command(case_id)
                    self._run_auto(case_id)
            except Exception:
                LOGGER.exception('Case pipeline failed for one case.')

    def _run_auto(self, case_id):
        """v7.6: once per case version, start the automatic action the gate allows (see component3_api)."""
        if not self.auto:
            return
        snapshot = self.graph.get_state(self._config(case_id))
        stage = next((item.value['stage'] for item in snapshot.interrupts), None)
        if stage != 'review_fir':
            return
        request = self.auto(case_id)
        if not request or (case_id, request.get('version')) in self.auto_tried:
            return
        self.auto_tried.add((case_id, request.get('version')))
        try:
            outcome = self._act(case_id, request, timeout=0)
        except Busy:
            self.auto_tried.discard((case_id, request.get('version')))
            self.notify(case_id)
            return
        if 'error' in outcome:
            LOGGER.warning('Automatic section analysis did not run (%s).', outcome['error'].get('status'))

    def _run_command(self, case_id):
        with self.store.connection() as conn:
            request = pending(conn, case_id)
        if not request:
            return
        try:
            outcome = self._act(case_id, request, timeout=0)
        except Busy:
            self.notify(case_id)
            return
        with self.store.connection() as conn:
            finish(conn, request['id'], outcome)
            more = pending(conn, case_id)
        if more:
            self.notify(case_id)


# ---------------------------------------------------------------- explainer

# What the pipeline view shows. The graph itself (nodes, edges) is read from the compiled LangGraph; the steps
# inside each automatic node are listed here, each pointing at the function that does it. tests/test_pipeline.py
# fails if a listed function no longer exists, so the view cannot drift far from the code.
# Step kinds: rules (deterministic code), model_a (writer), model_b (checker, other model family), nli (small
# entailment model), search (keyword and embedding retrieval), data (bookkeeping).

def _step(title, kinds, code, does, holds=None):
    return {'title': title, 'kinds': kinds, 'code': code, 'does': does, 'holds': holds}


STEPS = {
    'brief': [
        _step('Read the form header', ['rules'], 'brief:extract_fields',
              'Crime number, police station, sections, complainant, accused, time and place of offence and of report, '
              'officers, brief facts, vehicles, mobiles and amounts, each with its exact source quote.'),
        _step('Cite the KB', ['rules'], 'brief:resolve_sections',
              'Each cited section is looked up in the KB: offence, punishment, cognizable, bailable, court, elements.',
              'IPC cited after 1 July 2024 (or BNS before) is flagged.'),
        _step('Checklist and gaps', ['rules'], 'brief:checklist',
              'Investigation steps from the sections, accused and property; header facts the form does not show.'),
        _step('Skip form lines', ['rules', 'data'], 'brief:triage',
              'Header and closing lines the brief already holds are marked as form lines and skip the models; the '
              'officer can send any of them for translation.'),
    ],
    'read_case': [
        _step('Facts the rules left open', ['rules'], 'checklist:situation',
              'Only facts not settled by the form, the cited sections, accepted evidence or the officer are read.'),
        _step('Find the sentences', ['search'], 'reader:Index.top',
              'bge-m3 (multilingual) picks the five sentences of the case file most relevant to each question.'),
        _step('Ask one question', ['model_b'], 'reader:read_facts',
              'Model B answers yes, no or not stated about those sentences and names the sentence; the quote is that '
              'sentence, so it is in the document.', 'A model failure is an abstention, never a guess.'),
        _step('Trust or ask', ['rules'], 'checklist:situation',
              'Answers the model was measured to get right (reader_trust.json, dev split) update the checklist; '
              'others that disagree with the rules become a question with the quoted sentence.'),
    ],
    'route': [
        _step('Count open work', ['data'], 'pipeline:case_summary',
              'Counts what is open in SQLite: brief, case reading, queued or translated text, queued claims, open reviews, FIR, plan, '
              'report and review state.'),
        _step('Pick the next node', ['rules'], 'pipeline:route',
              'No brief goes to Case brief, a changed case file to Read the case, queued text to Translate, translated '
              'text to Check translation, queued claims to Extract claims; otherwise the earliest officer gate with open work.'),
    ],
    'translate': [
        _step('Identify language', ['rules', 'model_a'], 'validation:_script_language',
              'The script decides when it is clear (Gujarati, Latin); otherwise model A names the language.',
              'Language unclear: the officer chooses it.'),
        _step('Translate', ['model_a'], 'validation:Validator._write',
              'English passes through unchanged. Other languages are translated by model A with police vocabulary; '
              'names and numbers are masked so they cannot change.'),
        _step('L0 shape', ['rules'], 'validation:_structure',
              'English script, plausible length, not romanised, every masked value returned unchanged.',
              'Retried once, then held.'),
        _step('L1 anchors', ['rules'], 'rules:check_anchors',
              'Every number written in digits and every amount survives; negation, uncertainty and reported speech '
              'survive.', 'Names the value or marker that was lost.'),
    ],
    'check_translation': [
        _step('L3 statements', ['model_b', 'rules'], 'validation:_coverage',
              'Model B splits the English into statements, each with an exact quote. Every word must be covered, '
              'except titles and letter lines.', 'Quotes the words no statement accounts for.'),
        _step('L2 review', ['model_b'], 'validation:Validator._check',
              'Model B, from a different model family, compares source and English and lists material differences.',
              'Shows the difference it found.'),
        _step('Second translation', ['model_b', 'nli'], 'validation:Validator._check',
              'Model B writes its own English; the NLI model must not find the two versions contradicting each other '
              'in both directions.', 'Shows both versions for the officer to settle.'),
    ],
    'extract_evidence': [
        _step('Queued documents', ['data'], 'evidence:work',
              'Documents whose passages have finished translation, oldest first.'),
        _step('Plan chunks', ['rules'], 'evidence:plan_chunks',
              'Group verified English into overlapping chunks so a fact on a boundary is read whole.'),
        _step('Extract facts', ['model_a'], 'evidence:EvidenceExtractor._extract',
              'Model A reads each chunk and returns exact quotes for people, events, amounts, dates and places.'),
        _step('Ground in quotes', ['rules'], 'evidence:ground',
              'Every value must be a substring of its quote; placeholders and identifiers are protected.'),
        _step('Verify against original', ['rules'], 'evidence:verify_source_facts',
              'Identifiers, roles and registrations in a fact are checked against the original passage, not English alone.',
              'Unsafe translations cannot seed verified facts.'),
        _step('Verify', ['model_b', 'nli'], 'evidence:EvidenceExtractor._verify',
              'Model B judges each grounded fact; the NLI model vetoes contradictions.'),
        _step('Reconcile', ['rules'], 'evidence:reconcile',
              'Overlap reads are merged; conflicting reads and cross-passage disagreements stay visible.'),
    ],
    'extract_claims': [
        _step('Queue sections', ['data'], 'claim_store:next_batch', 'Checked sections are queued, up to 25 per run.'),
        _step('Extract claims', ['model_a'], 'claims:ClaimExtractor._attempt',
              'Model A writes claims: exact quote, who did what to whom, where, when, how sure, first-hand or told.'),
        _step('Rule checks', ['rules'], 'claims:rule_checks',
              'Quote is exact; fields come from the quote; negation agrees; hearsay stays hearsay; one fact per claim; '
              'numbers keep their precision; suspicion stays attributed; pronouns are resolved.',
              'Claim escalated with the failed check.'),
        _step('Verify', ['nli', 'model_b'], 'claims:ClaimExtractor._verify',
              'The quote must entail the claim (NLI ≥ 0.75) and model B must judge it supported, without seeing '
              'model A\'s reasoning.', 'Claim escalated.'),
        _step('Repair', ['model_a'], 'claims:ClaimExtractor.process',
              'Up to two repair rounds, feeding the failure reasons back to model A.'),
        _step('Claim graph', ['rules'], 'claim_graph:build',
              'People and things, a timeline from normalised times, event order, conflicts between accounts, and '
              'statements no claim covers.', 'Questions and conflicts for the officer.'),
    ],
    'analyze_sections': [
        _step('Law gate', ['rules'], 'component3:law_gate',
              'The offence date decides which law applies (BNS from 1 July 2024) and whether the case is in scope.',
              'Out of scope: no sections are suggested.'),
        _step('Search the KB', ['search'], 'retrieval:rank',
              'Keyword (BM25) and bge-m3 embedding search over sections, legal elements and retrieval aids; the '
              'rankings are fused.'),
        _step('Re-rank', ['search', 'nli'], 'retrieval:rerank',
              'Candidates move up when the checked claims cover more of their legal elements.'),
        _step('Propose elements', ['model_a'], 'component3:assess',
              'For each candidate, model A says which checked claims meet each element and possible exception.'),
        _step('Blind check', ['model_b', 'nli'], 'component3:assess',
              'Model B checks each proposal without seeing model A\'s reasoning; the NLI model must find the quote '
              'entails the element (≥ 0.75).'),
        _step('Findings', ['rules'], 'component3:analyze',
              'Element checklist, exceptions and the punishment schedule decide: possible, question to resolve, or '
              'withheld. Special laws and similar cases are flagged.', 'Questions for the officer to ask.'),
    ],
    'assess_impact': [
        _step('Re-run the legal check', ['search', 'model_a', 'model_b', 'nli'], 'impact:assess_update',
              'The same section analysis, with the new statement, restricted to the incident.'),
        _step('Compare', ['rules'], 'impact:comparison',
              'Section by section against the registered FIR: no change, evidence change or material change.'),
        _step('Related steps', ['rules'], 'impact:related_steps',
              'Points to the investigation steps the change affects.'),
    ],
}
LANES = {'auto': 'Automatic', 'action': 'Automatic (started by the officer)', 'gate': 'Officer', 'router': 'Router'}
# Which models a node runs, in the order they act. Derived from its steps so the two cannot disagree.
MODEL_KINDS = ('model_a', 'model_b', 'nli', 'search')


def node_models(key):
    used = {kind for step in STEPS.get(key, []) for kind in step['kinds']}
    return [kind for kind in MODEL_KINDS if kind in used]
TITLES = {'brief': 'Case brief', 'read_case': 'Read the case', 'route': 'Route', 'translate': 'Translate', 'check_translation': 'Check translation',
          'extract_claims': 'Extract claims', 'extract_evidence': 'Extract evidence',
          'analyze_sections': 'Analyse sections', 'assess_impact': 'Assess impact',
          'review_text': 'Clarify text', 'review_claims': 'Review accounts', 'review_fir': 'Sections and FIR',
          'start_plan': 'Start plan', 'investigate': 'Investigate', 'police_report': 'Police report',
          'supervisory_review': 'Supervisory review', 'court_follow_up': 'Court follow-up'}


def describe(models=None):
    """The compiled LangGraph (nodes, edges) with titles, the steps inside each node and the models it runs."""
    import os
    from .models import NLI_REVISION
    drawn = build().compile().get_graph()
    nodes = []
    for key in drawn.nodes:
        if key in ('__start__', '__end__'):
            nodes.append({'id': key, 'kind': 'terminal', 'title': 'Start' if key == '__start__' else 'End'})
            continue
        kind = ('router' if key == 'route' else 'gate' if key in GATES else 'action' if key in ACTIONS.values()
                else 'auto')
        nodes.append({'id': key, 'kind': kind, 'lane': LANES[kind], 'title': TITLES[key],
                      'does': GATES.get(key) or AUTOMATIC.get(key, ''), 'steps': STEPS.get(key, []),
                      'models': node_models(key), 'can_start': [ACTIONS[a] for a in ALLOWED.get(key, ())]})
    edges = [{'source': e.source, 'target': e.target, 'conditional': e.conditional} for e in drawn.edges]
    names = {'model_a': getattr(models, 'a', None) or os.environ.get('SPANDAN_MODEL_A', 'gemma3:4b'),
             'model_b': getattr(models, 'b', None) or os.environ.get('SPANDAN_MODEL_B', 'qwen3:4b'),
             'nli': 'MiniLM NLI (ONNX) ' + NLI_REVISION[:7],
             'search': os.environ.get('SPANDAN_EMBED_MODEL', 'bge-m3') + ' + BM25'}
    return {'nodes': nodes, 'edges': edges, 'gates': list(GATES), 'models': names,
            'router': {'function': 'next_gate() → route()',
                       'rule': 'Case brief first, then queued text, then translated text, then queued claims; otherwise the earliest '
                               'officer gate that still has open work.'}}
