"""The deep local evidence pipeline: facts with roles, dates and provenance, extracted from a whole document.

Every document of a case (the complaint and each witness statement, whatever its format: PDF, Word, TXT or a scan an
officer has transcribed) is read from the *checked English* of its verified passages. The passages are grouped into
overlapping chunks. Model A extracts facts from each chunk; model B and the NLI model verify each fact against its
exact quote; rules ground every value in the quote and protect identifiers and ⟦TAG⟧ placeholders. The chunk results
are then reconciled: a fact read twice in an overlap is merged, a fact read two ways is kept both ways, and facts that
disagree across passages or documents are linked as conflicts, never merged away.

Fact records are immutable and versioned. The machine writes version 1. An officer's confirmation, correction or
rejection writes a new version; nothing is updated or deleted (triggers in store.EVIDENCE_SCHEMA refuse it). The case
has a monotonically increasing evidence revision, and a correction names the revision it was made against.

Only local models are used (the same providers as translation and claims). The contract for callers is
spandan/evidence_api.py and the `extract_evidence` row in docs/ARCHITECTURE.md.
"""

import collections
import itertools
import json
import logging
import os
import re
from typing import Literal
from uuid import uuid4

import regex
from pydantic import Field

from .claims import action_key
from .models import ModelError, ModelOutputLimit, NLIInputTooLong, Response, models_available, single_model
from .rules import TOKEN, Masker, digest, digit_numbers, value_anchors
from .store import Conflict, classification, encode, now
from .validation import (_fold, _locate, historical_translation_issue, passed_all_layers, placeholder_problems, placeholder_roles,
                         protective_checks)

LOGGER = logging.getLogger('spandan.evidence')

EVIDENCE_VERSION = 'evidence-v2.1'  # Phase 1: NLI veto fails closed
ENABLED = os.environ.get('SPANDAN_EVIDENCE', '1') != '0'
CHUNK_CHARS = max(300, int(os.environ.get('SPANDAN_EVIDENCE_CHUNK', '1800')))  # characters of English per chunk
OVERLAP_CHARS = max(0, int(os.environ.get('SPANDAN_EVIDENCE_OVERLAP', '400')))  # repeated at the start of the next
VERIFY_GROUP = 6  # facts per verification call
MAX_FACTS = 30  # facts per extraction call; a longer answer is split by passage
CONTRADICTION_LIMIT = 0.8  # NLI contradiction probability that sends a fact to review (as in translation)
BUSY = ('queued', 'running', 'review', 'ocr_pending')  # passage states that still have automatic work

KINDS = ('person', 'event', 'property', 'amount', 'date', 'time', 'place', 'relationship', 'identifier')
ROLES = ('complainant', 'accused', 'suspect', 'victim', 'witness', 'officer', 'other')
MACHINE_STATUSES = ('verified', 'needs_review')
OFFICER_STATUSES = ('confirmed', 'corrected', 'rejected')
IDENTIFIER_SUBTYPES = {'PHONE': 'phone', 'EMAIL': 'email', 'VEHICLE': 'vehicle_registration', 'ACCOUNT': 'account_number',
                       'ID': 'id_number', 'DOB': 'date_of_birth'}
EXPORT_KINDS = {'vehicle_registration': 'vehicle', 'phone': 'mobile', 'email': 'email', 'account_number': 'account',
                'id_number': 'id_number', 'date_of_birth': 'date_of_birth'}
TRUST_BLOCKERS = ('quote_not_in_original', 'source_verification_failed', 'invented_placeholder',
                  'damaged_placeholder', 'placeholder_not_in_quote')

Kind = Literal['person', 'event', 'property', 'amount', 'date', 'time', 'place', 'relationship']
Role = Literal['complainant', 'accused', 'suspect', 'victim', 'witness', 'officer', 'other']


class Mention(Response):
    passage: str = Field(min_length=1, max_length=20)
    quote: str = Field(min_length=1, max_length=600)
    kind: Kind
    value: str = Field(min_length=1, max_length=300)
    role: Role | None
    subject: str | None = Field(max_length=120)
    actor: str | None = Field(max_length=180)
    act: str | None = Field(max_length=80)
    target: str | None = Field(max_length=180)
    certainty: Literal['stated', 'approximate', 'uncertain']


class ExtractedChunk(Response):
    facts: list[Mention] = Field(max_length=MAX_FACTS)


class Verdict(Response):
    id: str
    supported: bool
    value_exact: bool
    role_correct: bool
    reason: str = Field(min_length=1, max_length=250)


class Verdicts(Response):
    verdicts: list[Verdict] = Field(max_length=20)


EXTRACT = (
    'Extract the material facts from these passages of an Indian police document. They can be checked English or '
    'original-language form fields. Copy the words as written and keep field labels attached to their values. Each passage has an '
    'id. For every fact return the id of the passage it comes from and an exact continuous quote copied from that '
    'passage, preserving case and punctuation. Kinds: person (a named or described person, with the role the passage '
    'states: complainant, accused, suspect, victim, witness or officer, otherwise null; never list a pronoun as a '
    'person), event (who did what to whom: actor, act as one plain base verb, target), property (an item, vehicle or '
    'document, with its description), amount (money or a count; subject says what it counts), date, time, place '
    '(subject says what happened there) and relationship (actor is the first person, act the relation such as '
    '"father of" or "employee of", target the second person). Never infer a role, identity, date, place or link that '
    'the quote does not state, and never swap the actor and the person acted on. Copy value, actor and target as they '
    'are written in the quote. Keep ⟦TAG1⟧-style tokens exactly as written and never invent one. Use subject for what '
    'a date, time, place or amount describes, for example occurrence start, occurrence end, police receipt, '
    'or cash stolen. For an interval label its start and end separately. Use null for every '
    'field that is not stated. certainty is stated unless the quote says approximately, about or around '
    '(approximate) or maybe, perhaps, I think (uncertain). One fact per item; do not combine facts. '
    'Example for passage H02 "Ramesh Patel took my bag on 12 March 2026.": '
    '{"facts":[{"passage":"H02","quote":"Ramesh Patel took my bag on 12 March 2026.","kind":"event",'
    '"value":"Ramesh Patel took my bag","role":null,"subject":null,"actor":"Ramesh Patel","act":"take",'
    '"target":"my bag","certainty":"stated"},{"passage":"H02","quote":"12 March 2026","kind":"date",'
    '"value":"12 March 2026","role":null,"subject":"incident","actor":null,"act":null,"target":null,'
    '"certainty":"stated"}]}.'
)
VERIFY = (
    'Independently judge each extracted fact against its exact quote and the passage it comes from. supported: the '
    'quote and original-language passage both support the fact. Check actors and relationships against the original '
    'even when the English appears internally consistent. value_exact: the value, actor and target use only words, names and numbers that are in '
    'the quote, with nothing added or changed. role_correct: the role, actor and target agree with the quote, for '
    'example the person called the accused really is the accused in the quote and the actor really did the act to '
    'the target rather than the reverse; true when the fact has no role. Reject anything inferred, any swapped actor '
    'and target, and any number that differs from the quote. If unsure set the flag to false. Return the fact id and '
    'a short reason. Example: {"verdicts":[{"id":"F1","supported":true,"value_exact":true,"role_correct":true,'
    '"reason":"The quote says so."}]}.'
)


# ---------------------------------------------------------------- text helpers

HONORIFIC = regex.compile(r'^(?:shri|shree|sri|smt|shrimati|mr|mrs|ms|miss|dr|sh|km|kumari)$')
DETERMINER = {'the', 'a', 'an', 'my', 'his', 'her', 'their', 'our', 'your', 'this', 'that', 'said'}
UNNAMED = {'he', 'she', 'they', 'him', 'them', 'it', 'i', 'we', 'me', 'someone', 'somebody', 'unknown', 'unknown person',
           'an unknown person', 'a man', 'a woman', 'a person', 'the person', 'the man', 'the woman'}
INCIDENT = {'incident', 'offence', 'offense', 'crime', 'theft', 'robbery', 'burglary', 'event', 'occurrence', 'case',
            'chain snatching', 'snatching'}


def norm(value):
    """A comparison key: case, spacing, punctuation and a leading article do not matter."""
    value = regex.sub(r'\s+', ' ', (value or '').casefold()).strip(' \t.,;:!?"\'“”‘’()')
    return regex.sub(r'^(?:the|a|an|my|his|her|their|our)\s+', '', value)


def words(text):
    return [word.casefold() for word in regex.findall(r'[\p{L}\p{M}\p{N}]+', text or '')]


def name_tokens(value):
    return {word for word in words(value) if word not in DETERMINER and not HONORIFIC.match(word)}


def same_name(first, second):
    """Two names refer to the same party when one's words are all in the other ('Ramesh' within 'Ramesh Patel')."""
    one, two = name_tokens(first), name_tokens(second)
    return bool(one and two and (one <= two or two <= one) and any(len(word) >= 3 for word in one & two))


def _within(phrase, quote):
    needed = [word for word in words(phrase) if word not in DETERMINER]
    available = set(words(quote))
    return all(word in available for word in needed)


def locate(text, quote):
    """Find a quote in a text. Returns (start, end, exact): exact when it matches character for character,
    otherwise a match on letters and digits only (a model changed punctuation or spacing)."""
    at = text.find(quote)
    if at >= 0:
        return at, at + len(quote), True
    span = _locate(_fold(text), _fold(quote).strip(' .,;:!?'))
    return (span[0], span[1], False) if span else None


def when(kind, value):
    """The normalised date ('2026-03-12', '?-03-12' without a year) or time ('21:30') a date or time fact states."""
    if kind not in ('date', 'time'):
        return None
    return next((found for role, found in value_anchors(value) if role == kind), None)


def fact_id(document_id, passage_id, revision, kind, value, role):
    return 'ev_' + digest([EVIDENCE_VERSION, document_id, passage_id, revision, kind, norm(value), role or ''])[:20]


def _sentence(text, start, end):
    """The sentence around a span, capped at 300 characters, as the quote of a rule-found fact."""
    left = max([0, *[m.end() for m in re.finditer(r'[.।!?\n]\s+', text[:start])]])
    right = next((m.end() for m in re.finditer(r'[.।!?]|\n', text[end:])), len(text) - end) + end
    sentence = text[left:right].strip()
    if len(sentence) > 300:
        return text[max(0, start - 100):min(len(text), end + 100)].strip()
    return sentence


# ---------------------------------------------------------------- what is queued

def documents(conn, case_id):
    """The case's documents in upload order: the complaint first, then each witness statement."""
    return [dict(row) for row in conn.execute('''
        SELECT d.id, d.filename, CASE WHEN w.document_id IS NULL THEN 'complaint' ELSE 'statement' END AS kind,
            w.reporter
        FROM documents d LEFT JOIN witness_statements w ON w.document_id=d.id
        WHERE (d.id=? AND w.document_id IS NULL) OR w.case_id=? ORDER BY d.rowid
    ''', (case_id, case_id))]


def root_case(conn, any_id):
    """A case id from a case or a witness-statement id; None when there is no such document."""
    row = conn.execute('''SELECT COALESCE((SELECT case_id FROM witness_statements WHERE document_id=d.id), d.id) AS id
                          FROM documents d WHERE d.id=?''', (any_id,)).fetchone()
    return row['id'] if row else None


def _state(conn, document_id):
    rows = conn.execute('SELECT id, ordinal, revision, status, effective_source, result FROM passages '
                        'WHERE document_id=? ORDER BY ordinal',
                        (document_id,)).fetchall()
    passed = []
    for row in rows:
        if row['status'] == 'form':
            passed.append([row['id'], row['revision'], 'form'])
            continue
        if row['status'] != 'pass':
            continue
        result = json.loads(row['result'] or '{}')
        if passed_all_layers(result) and not historical_translation_issue(row['effective_source'], result):
            passed.append([row['id'], row['revision']])
    return {'busy': any(row['status'] in BUSY for row in rows), 'passed': passed,
            'signature': digest([EVIDENCE_VERSION, passed]),
            'passages': {row['id']: {'ordinal': row['ordinal'], 'revision': row['revision'], 'status': row['status']}
                         for row in rows}}


def work(conn, case_id):
    """Documents whose evidence extraction is waiting or part way through, oldest first.

    A document is ready once none of its passages still has automatic work and at least one passage passed the
    translation checks. A run is current when it was made from exactly the passages (and revisions) that pass now.
    pipeline.route() and EvidenceExtractor.advance() both use this, so they always agree."""
    if not ENABLED:
        return []
    queue = []
    for document in documents(conn, case_id):
        state = _state(conn, document['id'])
        if state['busy'] or not state['passed']:
            continue
        run = conn.execute('SELECT id, input_hash, status FROM evidence_runs WHERE document_id=? '
                           'ORDER BY rowid DESC LIMIT 1', (document['id'],)).fetchone()
        if run and run['input_hash'] == state['signature'] and run['status'] in ('running', 'complete', 'failed'):
            if run['status'] != 'running':
                continue
        queue.append({**document, **state, 'run': run})
    return queue


def load_units(conn, document_id):
    """The verified passages of a document as extraction units, in reading order."""
    units = []
    for row in conn.execute("SELECT * FROM passages WHERE document_id=? AND status IN ('pass','form') ORDER BY ordinal",
                            (document_id,)):
        result = json.loads(row['result'] or '{}')
        source = row['effective_source'] or row['source']
        if row['status'] == 'form':
            english = source
        else:
            if not passed_all_layers(result) or historical_translation_issue(source, result):
                continue
            english = result['checked_english']
        units.append({'id': row['id'], 'ordinal': row['ordinal'], 'revision': row['revision'], 'english': english,
                      'source': source, 'start': row['start'], 'end': row['end'], 'page': row['page'],
                      'source_hash': (result.get('evidence') or {}).get('source_hash'),
                      # Offsets into the original text are exact only when the English is the source, character for
                      # character (an English document). Otherwise a fact is located to its passage.
                      'exact': english == source})
    return units


def plan_chunks(units, size=CHUNK_CHARS, overlap=OVERLAP_CHARS):
    """Group units into chunks of about `size` characters; each chunk repeats the last passages (at least `overlap`
    characters, never the whole previous chunk) of the one before it, so a fact that spans a boundary is read whole."""
    chunks, start = [], 0
    while start < len(units):
        end, total = start, 0
        while end < len(units) and (end == start or total + len(units[end]['english']) <= size):
            total += len(units[end]['english'])
            end += 1
        chunks.append({'idx': len(chunks), 'ids': [unit['id'] for unit in units[start:end]], 'from': start, 'to': end})
        if end >= len(units):
            break
        back, carried = end, 0
        while back > start + 1 and carried < overlap:
            back -= 1
            carried += len(units[back]['english'])
        start = back  # always greater than the old start, so planning ends
    for index, chunk in enumerate(chunks):
        previous = chunks[index - 1]['to'] if index else chunk['from']
        chunk['overlap'] = max(0, previous - chunk['from'])  # leading passages repeated from the previous chunk
        chunk['hash'] = chunk_hash([unit for unit in units[chunk['from']:chunk['to']]])
    return chunks


def chunk_hash(units):
    return digest([EVIDENCE_VERSION, [[unit['id'], digest(unit['english'])] for unit in units]])


def verify_source_facts(facts, units_by_id):
    """Compare each fact's value and identifiers against the original passage. Marks source_verified on the fact."""
    for fact in facts:
        unit = units_by_id.get(fact['passage_id'])
        if unit is None:
            continue
        if fact['verification'] is None:
            fact['verification'] = {}
        if unit['exact']:
            fact.setdefault('verification', {})['source_verified'] = True
            continue
        source = unit['source']
        located = locate(source, fact['quote'])
        if located is None and unit.get('english') is not None:
            # The verifier receives the original passage for a cross-language comparison. v6: when that independent
            # comparison already passed (a second run over the reconciled facts), it stands; it is not reset here.
            v = fact.setdefault('verification', {})
            if not (v.get('method') == 'model_b' and v.get('independent') and v.get('source_verified')):
                v['source_verified'] = False
            continue
        original_span = source[located[0]:located[1]] if located else source
        failed = [item['name'] for item in protective_checks(original_span, fact['value'])
                  if not item['ok']]
        if failed:
            fact['problems'].append('source_verification_failed')
            for name in failed:
                fact['problems'].append(f'source_check:{name}')
            fact.setdefault('verification', {})['source_verified'] = False
            fact['status'] = 'needs_review'
        else:
            fact.setdefault('verification', {})['source_verified'] = True


# ---------------------------------------------------------------- extraction

def ground(mentions, passages, units_by_id, masker):
    """Turn the model's mentions into candidate facts, or drop them, using rules only.

    Every candidate's quote is a true substring of its passage (the model's wording is never stored), every value is
    checked against that quote, and a placeholder the passage does not contain is a hard drop. Candidates that fail a
    softer check are kept with the reason and wait for an officer."""
    texts = {passage['id']: passage['text'] for passage in passages}
    facts, dropped = [], []
    for mention in mentions:
        def drop(reason, mention=mention):
            dropped.append({'reason': reason, 'passage': mention.passage, 'kind': mention.kind,
                            'value': mention.value[:120], 'quote': mention.quote[:160]})
        problems = []
        passage_id = mention.passage
        text = texts.get(passage_id)
        found = locate(text, mention.quote) if text is not None else None
        if found is None:
            matches = [(pid, hit) for pid, body in texts.items() if (hit := locate(body, mention.quote)) and hit[2]]
            if len(matches) != 1:
                drop('quote_not_found')
                continue
            passage_id, found = matches[0]
            text = texts[passage_id]
            problems.append('passage_reattributed')
        start, end, exact = found
        masked_quote = text[start:end]
        if not exact:
            problems.append('quote_loosely_matched')
        fields = [mention.value, mention.subject, mention.actor, mention.target]
        used = {token for field in fields if field for token in TOKEN.findall(field)}
        if used - set(TOKEN.findall(text)):
            drop('invented_placeholder')
            continue
        if set(TOKEN.findall(mention.value)) - set(TOKEN.findall(masked_quote)):
            drop('placeholder_not_in_quote')
            continue
        if any(placeholder_problems(masked_quote, field) for field in fields if field):
            drop('damaged_placeholder')
            continue
        restore = masker.restore
        quote = restore(masked_quote)
        value = restore(mention.value).strip()
        actor, act, target, subject = (restore(field).strip() if field else None
                                       for field in (mention.actor, mention.act, mention.target, mention.subject))
        kind = mention.kind
        if kind in ('event', 'relationship'):
            if not act or not (actor or target) or (kind == 'relationship' and not (actor and target)):
                drop('incomplete_event')
                continue
            # The structured fields can omit negation, attribution, or uncertainty.
            # Preserve the supported wording as the event's value.
            value = quote
            for label, phrase in (('actor', actor), ('target', target)):
                if phrase and not _within(phrase, quote):
                    problems.append(f'{label}_not_in_quote')
            if not _within(act, quote) and action_key(act) not in {action_key(word) for word in words(quote)}:
                problems.append('act_not_in_quote')
        elif kind in ('date', 'time', 'amount'):
            if digit_numbers(value) - digit_numbers(quote) or not _within(value, quote):
                problems.append('value_not_in_quote')
        elif not _within(value, quote):
            problems.append('value_not_in_quote')
        if not value:
            drop('empty_value')
            continue
        english = units_by_id[passage_id]['english']
        spans = [[m.start(), m.end()] for m in re.finditer(re.escape(quote), english)][:5]
        if not spans and (hit := locate(english, quote)):
            spans = [[hit[0], hit[1]]]
        if not spans:
            problems.append('span_unlocated')
        attributes = {'subject': subject, 'actor': actor, 'act': act, 'target': target, 'certainty': mention.certainty}
        if kind == 'amount':
            attributes['amounts'] = [found for role, found in value_anchors(value) if role in ('amount', 'quantity')]
        facts.append({'passage_id': passage_id, 'kind': kind, 'value': value,
                      'role': mention.role if kind == 'person' else None, 'date': when(kind, value), 'quote': quote,
                      'spans': spans, 'exact_quote': exact, 'attributes': attributes, 'problems': problems,
                      'verification': None, 'status': None,
                      '_masked': {'quote': masked_quote, 'value': mention.value, 'context': text,
                                  'actor': mention.actor, 'act': mention.act, 'target': mention.target}})
    return facts, dropped


def identifier_facts(units, masker, masked):
    """Phones, e-mail addresses, vehicle registrations, accounts, ID numbers and dates of birth, found by the same
    rules that protect them in translation. The value is the exact original text; no model is involved."""
    facts = []
    for token, value in masker.vault.items():
        kind = re.match(r'⟦([A-Z]+)', token)[1]
        if kind not in IDENTIFIER_SUBTYPES:
            continue
        for unit in units:
            spans = [[m.start(), m.end()] for m in re.finditer(re.escape(value), unit['english'])]
            if not spans:
                continue
            owners = placeholder_roles(masked[unit['id']]).get(token, [])
            owner = next((role for role in owners if role), None)
            facts.append({'passage_id': unit['id'], 'kind': 'identifier', 'value': value, 'role': owner,
                          'date': None, 'quote': _sentence(unit['english'], *spans[0]), 'spans': spans[:5],
                          'exact_quote': True, 'problems': [],
                          'attributes': {'subtype': IDENTIFIER_SUBTYPES[kind], 'owner_basis': 'nearest role word'
                                         if owner else None},
                          'verification': {'method': 'rules', 'exact': True, 'independent': False},
                          'status': 'verified'})
    return facts


class EvidenceExtractor:
    """Model A extracts, model B and the NLI model verify, rules ground. One chunk of one document per step."""

    def __init__(self, models):
        self.models = models

    def advance(self, store, case_id, chunks=1, stopping=None):
        """Run up to `chunks` chunks of the oldest queued document of a case; finish the document when its last
        chunk is done. Returns the number of chunks processed. Every call either processes a chunk, finishes or
        fails a run, or supersedes a stale one, so a caller that loops while work() is non-empty always ends."""
        with store.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            queue = work(conn, case_id)
            if not queue:
                return 0
            document = queue[0]
            units = load_units(conn, document['id'])
            run = self._open(conn, case_id, document, units)
            done_chunks = {row['idx'] for row in conn.execute('SELECT idx FROM evidence_chunks WHERE run_id=?',
                                                               (run['id'],))}
        plan = json.loads(run['plan'])
        by_id = {unit['id']: unit for unit in units}
        if not units or any(chunk['hash'] != chunk_hash([by_id[i] for i in chunk['ids'] if i in by_id])
                            for chunk in plan):
            # Terminal on purpose: a run that bails out as 'superseded' with an unchanged signature would be queued
            # again for ever. A real change of the passages changes the signature, and work() then starts a new run.
            self._finish(store, run['id'], 'failed', {'error': 'The verified text changed while extraction was queued.'})
            return 1
        masker = Masker([text for unit in units for text in (unit['english'], unit['source'])])
        masked = {unit['id']: masker.mask(unit['english']) for unit in units}
        inventory = self.models.inventory()
        identity = [self.models.a, inventory.get(self.models.a), self.models.b, inventory.get(self.models.b)]
        processed = 0
        for chunk in [c for c in plan if c['idx'] not in done_chunks][:max(1, chunks)]:
            if stopping is not None and stopping.is_set():
                return processed
            result = self._chunk(store, run, chunk, [by_id[i] for i in chunk['ids']], masker, masked, inventory,
                                 digest([chunk['hash'], identity]))
            processed += 1
            done_chunks.add(chunk['idx'])
            if result['status'] == 'failed':
                self._finish(store, run['id'], 'failed', {'error': result['error'], 'chunk': chunk['idx']})
                return processed
        if len(done_chunks) == len(plan):
            self._complete(store, case_id, document, run, units, masker, masked, identity, inventory)
        return processed

    # -- run bookkeeping

    @staticmethod
    def _open(conn, case_id, document, units):
        run = document['run']
        if run and run['input_hash'] == document['signature'] and run['status'] == 'running':
            return conn.execute('SELECT * FROM evidence_runs WHERE id=?', (run['id'],)).fetchone()
        conn.execute("UPDATE evidence_runs SET status='superseded', finished_at=? WHERE document_id=? AND status='running'",
                     (now(), document['id']))
        attempt = conn.execute('SELECT COALESCE(MAX(attempt), 0) + 1 FROM evidence_runs WHERE document_id=? '
                               'AND input_hash=?', (document['id'], document['signature'])).fetchone()[0]
        key = uuid4().hex
        conn.execute('INSERT INTO evidence_runs (id, case_id, document_id, input_hash, attempt, version, status, plan, '
                     "created_at) VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)",
                     (key, case_id, document['id'], document['signature'], attempt, EVIDENCE_VERSION,
                      encode(plan_chunks(units)), now()))
        return conn.execute('SELECT * FROM evidence_runs WHERE id=?', (key,)).fetchone()

    @staticmethod
    def _finish(store, run_id, status, summary):
        with store.connection() as conn:
            conn.execute("UPDATE evidence_runs SET status=?, summary=?, finished_at=? WHERE id=? AND status='running'",
                         (status, encode(summary), now(), run_id))

    # -- one chunk

    def _chunk(self, store, run, chunk, units, masker, masked, inventory, reuse_key):
        with store.connection() as conn:
            cached = conn.execute('''
                SELECT c.result FROM evidence_chunks c JOIN evidence_runs r ON r.id=c.run_id
                WHERE c.reuse_key=? AND c.status='done' AND r.document_id=? ORDER BY c.rowid DESC LIMIT 1
            ''', (reuse_key, run['document_id'])).fetchone()
        if cached:
            result = {**json.loads(cached['result']), 'idx': chunk['idx'], 'reused': True}
        else:
            result = self._read(chunk, units, masker, masked, inventory)
        with store.connection() as conn:
            conn.execute('INSERT OR IGNORE INTO evidence_chunks VALUES (?, ?, ?, ?, ?, ?)',
                         (run['id'], chunk['idx'], reuse_key, result['status'], encode(result), now()))
        return result

    def _read(self, chunk, units, masker, masked, inventory):
        result = {'idx': chunk['idx'], 'ids': chunk['ids'], 'overlap': chunk.get('overlap', 0), 'status': 'done',
                  'error': None, 'facts': [], 'dropped': [], 'calls': [], 'reused': False,
                  'models': {'a': self.models.a, 'b': self.models.b, 'independent': not single_model(self.models)}}
        trace = []
        try:
            if not models_available(self.models, inventory):
                raise ModelError('The configured local models are unavailable, or model B duplicates model A.')
            passages = [{'id': unit['id'], 'text': masked[unit['id']]} for unit in units]
            units_by_id = {unit['id']: unit for unit in units}
            mentions = self._extract(passages, inventory, trace)
            facts, dropped = ground(mentions, passages, units_by_id, masker)
            verify_source_facts(facts, units_by_id)
            for fact in facts:
                unit = units_by_id[fact['passage_id']]
                if not unit['exact']:
                    fact['_masked']['original'] = masker.mask(unit['source'])
            self._verify(facts, inventory, trace)
            result.update(facts=[{k: v for k, v in fact.items() if k != '_masked'} for fact in facts], dropped=dropped)
        except ModelError as error:
            result.update(status='failed', error=str(error))
        except Exception as error:
            LOGGER.error('Evidence chunk failed internally (%s).', type(error).__name__)
            result.update(status='failed', error='An internal error prevented extraction. Retry this document.')
        result['calls'] = [{key: call.get(key) for key in ('role', 'model', 'milliseconds', 'cached', 'error')
                            if key in call} for call in trace]
        return result

    def _extract(self, passages, inventory, trace):
        data = {'passages': passages}
        try:
            return self.models.chat(self.models.a, 'Evidence extraction', EXTRACT, data, ExtractedChunk, trace,
                                    inventory, 2700).facts
        except ModelOutputLimit:
            if len(passages) < 2:
                raise
            middle = len(passages) // 2  # a long answer: read each half on its own
            return (self._extract(passages[:middle], inventory, trace)
                    + self._extract(passages[middle:], inventory, trace))

    def _verify(self, facts, inventory, trace):
        independent = not single_model(self.models)
        ready = []
        for fact in facts:
            if fact['problems']:
                fact.update(status='needs_review', verification={'method': 'rules', 'skipped': 'rule checks failed',
                                                                  'independent': False})
            else:
                ready.append(fact)
        for offset in range(0, len(ready), VERIFY_GROUP):
            group = ready[offset:offset + VERIFY_GROUP]
            prepared = [{'id': f'F{index}', 'kind': fact['kind'], 'value': fact['_masked']['value'],
                         'role': fact['role'], 'actor': fact['_masked']['actor'], 'act': fact['_masked']['act'],
                         'target': fact['_masked']['target'], 'quote': fact['_masked']['quote'],
                         'passage': fact['_masked']['context'],
                         'original': fact['_masked'].get('original', fact['_masked']['context'])}
                        for index, fact in enumerate(group, 1)]
            verdicts = self.models.chat(self.models.b, 'Evidence verification', VERIFY, {'facts': prepared}, Verdicts,
                                        trace, inventory, 1400).verdicts
            scores = self._contradictions(group)
            for index, fact in enumerate(group, 1):
                matches = [v for v in verdicts if v.id == f'F{index}']
                verdict = matches[0] if len(matches) == 1 else None
                score = scores.get(index - 1)
                ok = bool(verdict and verdict.supported and verdict.value_exact and verdict.role_correct)
                if not ok:
                    fact['problems'].append('verifier_rejected: ' + (verdict.reason if verdict else 'no verdict'))
                if score and 'unavailable' in score:
                    fact['problems'].append('nli_unchecked: ' + score['unavailable'])
                elif score and score['contradiction'] >= CONTRADICTION_LIMIT:
                    fact['problems'].append('nli_contradiction')
                fact['verification'] = {
                    'method': 'model_b', 'model': self.models.b, 'independent': independent,
                    'source_verified': ok and (independent or fact['verification'].get('source_verified', False)),
                    'supported': verdict.supported if verdict else False,
                    'value_exact': verdict.value_exact if verdict else False,
                    'role_correct': verdict.role_correct if verdict else False,
                    'reason': verdict.reason if verdict else 'The verifier returned no verdict.', 'nli': score}
                fact['status'] = 'needs_review' if fact['problems'] else 'verified'

    def _contradictions(self, group):
        """NLI as a second opinion that only vetoes: a fact whose quote contradicts it is held for an officer.

        Phase 1: fails closed. A pair the NLI model cannot score (unavailable, or too long) maps to
        {'unavailable': reason}, and the caller holds that fact for review instead of letting the verifier's verdict
        stand alone. Pairs are retried one by one so one long quote does not hold the whole group."""
        pairs = {}
        for index, fact in enumerate(group):
            masked = fact['_masked']
            if fact['kind'] == 'person' and fact['role'] and fact['role'] != 'other':
                pairs[index] = (masked['quote'], f'{masked["value"]} is the {fact["role"]}.')
            elif fact['kind'] in ('event', 'relationship'):
                pairs[index] = (masked['quote'], ' '.join(p for p in (masked['actor'], masked['act'], masked['target']) if p) + '.')
        if not pairs:
            return {}
        try:
            return dict(zip(pairs, self.models.entailment(list(pairs.values()))))
        except ModelError:
            pass
        scores = {}
        for index, pair in pairs.items():
            try:
                scores[index] = self.models.entailment([pair])[0]
            except NLIInputTooLong:
                scores[index] = {'unavailable': 'too_long'}
            except ModelError:
                scores[index] = {'unavailable': 'nli_unavailable'}
        return scores

    # -- finishing a document

    def _complete(self, store, case_id, document, run, units, masker, masked, identity, inventory):
        with store.connection() as conn:
            rows = conn.execute('SELECT result FROM evidence_chunks WHERE run_id=? ORDER BY idx', (run['id'],)).fetchall()
        results = [json.loads(row['result']) for row in rows]
        by_id = {unit['id']: unit for unit in units}
        facts = reconcile(document['id'], units, results, identifier_facts(units, masker, masked))
        verify_source_facts(facts, by_id)
        summary = {'chunks': len(results), 'reused_chunks': sum(bool(r.get('reused')) for r in results),
                   'facts': len(facts), 'needs_review': sum(f['status'] == 'needs_review' for f in facts),
                   'dropped': sum(len(r['dropped']) for r in results),
                   'dropped_reasons': dict(collections.Counter(d['reason'] for r in results for d in r['dropped'])),
                   'overlap_merged': sum(len(f['reads']) > 1 for f in facts)}
        models = {'a': self.models.a, 'a_version': identity[1], 'b': self.models.b, 'b_version': identity[3],
                  'independent': not single_model(self.models)}
        with store.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute('SELECT status FROM evidence_runs WHERE id=?', (run['id'],)).fetchone()['status'] != 'running':
                return
            for fact in facts:
                save_machine_fact(conn, case_id, document['id'], run['id'], fact, by_id[fact['passage_id']])
                conn.execute('INSERT OR IGNORE INTO evidence_run_facts VALUES (?, ?)', (run['id'], fact['id']))
            conn.execute("UPDATE evidence_runs SET status='complete', summary=?, models=?, finished_at=? WHERE id=?",
                         (encode(summary), encode(models), now(), run['id']))
            bump(conn, case_id, 'extraction', None, {'document_id': document['id'], 'run_id': run['id'],
                                                     'facts': len(facts)})


def reconcile(document_id, units, results, extra=()):
    """Merge the chunks' candidate facts into one list for the document.

    - The same fact read in two chunks (an overlap) becomes one fact that remembers every read.
    - The same quote read two different ways stays two facts, each flagged `conflicting_read`.
    - A fact read twice keeps the weaker verdict: if either read needs review, so does the fact."""
    by_id = {unit['id']: unit for unit in units}
    merged = {}
    for result in results:
        for fact in result.get('facts', []):
            _merge(merged, document_id, by_id, fact, result['idx'])
    for fact in extra:
        _merge(merged, document_id, by_id, fact, None)
    groups = collections.defaultdict(list)
    for fact in merged.values():
        subject = norm((fact['attributes'] or {}).get('subject'))
        if fact['kind'] not in ('person', 'identifier') and subject:
            groups[(fact['passage_id'], fact['kind'], subject)].append(fact)
    for group in groups.values():
        for one, two in itertools.combinations(group, 2):
            if set(one['reads']).isdisjoint(two['reads']) and one['reads'] and two['reads']:
                for mine, other in ((one, two), (two, one)):
                    mine['problems'].append('conflicting_read:' + other['id'])
                    mine['status'] = 'needs_review'
    return list(merged.values())


def _merge(merged, document_id, by_id, fact, read):
    unit = by_id.get(fact['passage_id'])
    if unit is None:
        return
    key = fact_id(document_id, unit['id'], unit['revision'], fact['kind'], fact['value'], fact['role'])
    reads = [read] if read is not None else []
    if key not in merged:
        merged[key] = {**fact, 'id': key, 'reads': reads, 'spans': [list(span) for span in fact['spans']],
                       'problems': list(fact['problems'])}
        return
    existing = merged[key]
    existing['reads'] = sorted(set(existing['reads'] + reads))
    for span in fact['spans']:
        if list(span) not in existing['spans']:
            existing['spans'].append(list(span))
    for problem in fact['problems']:
        if problem not in existing['problems']:
            existing['problems'].append(problem)
    if fact['status'] == 'needs_review' or existing['problems']:
        existing['status'] = 'needs_review'


# ---------------------------------------------------------------- storing facts

def provenance(unit, fact, run_id):
    first = fact['spans'][0] if fact['spans'] else None
    if first and unit['exact']:
        span, basis = [unit['start'] + first[0], unit['start'] + first[1]], 'document'
    else:
        span, basis = [unit['start'], unit['end']], 'passage'
    return {'document_span': span, 'span_basis': basis, 'english_span': first, 'mentions': fact['spans'],
            'page': unit['page'], 'passage_revision': unit['revision'], 'source_hash': unit['source_hash'],
            'reads': fact['reads'], 'read_in_overlap': len(fact['reads']) > 1, 'run_id': run_id,
            'exact_quote': fact['exact_quote']}


def save_machine_fact(conn, case_id, document_id, run_id, fact, unit):
    """Write version 1 of a fact, or a new machine version if a re-extraction changed it and no officer has acted."""
    verification = {**(fact['verification'] or {}), 'problems': fact['problems']}
    record = {'value': fact['value'], 'role': fact['role'], 'date': fact['date'], 'source': fact['quote'],
              'attributes': fact['attributes'], 'provenance': provenance(unit, fact, run_id),
              'verification': verification, 'status': fact['status']}
    latest = conn.execute('SELECT * FROM evidence_facts WHERE fact_id=? ORDER BY version DESC LIMIT 1',
                          (fact['id'],)).fetchone()
    if latest is not None and (latest['origin'] != 'machine' or (
            latest['status'], latest['value'], latest['role'], latest['date'], latest['source']) == (
            record['status'], record['value'], record['role'], record['date'], record['source'])):
        return
    conn.execute('''
        INSERT INTO evidence_facts (fact_id, version, case_id, document_id, passage_id, passage_revision, kind, value,
            role, date, source, attributes, provenance, verification, status, origin, action, actor, reason, changes,
            run_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'machine', ?, NULL, NULL, NULL, ?, ?)
    ''', (fact['id'], 1 if latest is None else latest['version'] + 1, case_id, document_id, fact['passage_id'],
          unit['revision'], fact['kind'], record['value'], record['role'], record['date'], record['source'],
          encode(record['attributes']), encode(record['provenance']), encode(record['verification']),
          record['status'], 'extract' if latest is None else 'reextract', run_id, now()))


def current_revision(conn, case_id):
    return conn.execute('SELECT COALESCE(MAX(revision), 0) FROM evidence_revisions WHERE case_id=?',
                        (case_id,)).fetchone()[0]


def bump(conn, case_id, cause, actor, detail):
    revision = current_revision(conn, case_id) + 1
    conn.execute('INSERT INTO evidence_revisions VALUES (?, ?, ?, ?, ?, ?)',
                 (case_id, revision, now(), cause, actor, encode(detail)))
    return revision


# ---------------------------------------------------------------- conflicts

EXCLUSIVE_ROLES = ({'accused', 'suspect'}, {'complainant', 'victim', 'witness', 'officer'})


def _subject(fact):
    subject = norm((fact['attributes'] or {}).get('subject'))
    subject = regex.sub(r'^(?:the|this|that)\s+', '', subject)
    return 'incident' if subject in INCIDENT else subject


def _time_differs(one, two):
    if not one or not two or one == two:
        return False
    if ':' in one and ':' in two and '-' not in one and '-' not in two:
        (h1, m1), (h2, m2) = (re.match(r'(\d{2}):(\d{2})', one).groups(), re.match(r'(\d{2}):(\d{2})', two).groups())
        if 'unspecified' in one or 'unspecified' in two:
            return (int(h1) % 12, m1) != (int(h2) % 12, m2)
        return (h1, m1) != (h2, m2)
    return False


def _date_differs(one, two):
    if not one or not two or one == two:
        return False
    first, second = one.split('-'), two.split('-')
    if len(first) != 3 or len(second) != 3:
        return False
    if first[1:] != second[1:]:
        return True
    return '?' not in (first[0], second[0]) and first[0] != second[0]


def _amount_differs(one, two):
    left = set((one['attributes'] or {}).get('amounts') or [found for role, found in value_anchors(one['value'])
                                                            if role in ('amount', 'quantity')])
    right = set((two['attributes'] or {}).get('amounts') or [found for role, found in value_anchors(two['value'])
                                                             if role in ('amount', 'quantity')])
    return bool(left and right and left != right)


def _same_thing(one, two):
    first, second = name_tokens(one), name_tokens(two)
    return bool(first and second and (first <= second or second <= first))


def _named(actor):
    return bool(actor) and norm(actor) not in UNNAMED


def conflicting_pairs(facts):
    """Pairs of live facts that disagree, with the reason. Facts an officer rejected or whose source changed do not
    take part. Nothing here changes a fact: conflicts are derived, so both sides always stay on the record."""
    live = [fact for fact in facts if fact['status'] not in ('rejected', 'stale')]
    pairs = []
    ids = {fact['id'] for fact in live}
    for fact in live:  # two readings of one quote that disagreed (recorded when the document was reconciled)
        for problem in (fact['verification'] or {}).get('problems', []):
            if problem.startswith('conflicting_read:') and problem.split(':', 1)[1] in ids:
                pairs.append((fact['id'], problem.split(':', 1)[1], 'conflicting_read'))
    for one, two in itertools.combinations(live, 2):
        reason = _pair_reason(one, two)
        if reason:
            pairs.append((one['id'], two['id'], reason))
    return pairs


def _pair_reason(one, two):
    if one['kind'] == two['kind'] == 'person' and one['role'] and two['role'] and same_name(one['value'], two['value']):
        sides = [next(i for i, group in enumerate(EXCLUSIVE_ROLES) if fact['role'] in group)
                 if any(fact['role'] in group for group in EXCLUSIVE_ROLES) else None for fact in (one, two)]
        if None not in sides and sides[0] != sides[1]:
            return 'role_conflict'
    if one['kind'] == two['kind'] and one['kind'] in ('date', 'time', 'place', 'amount'):
        subject = _subject(one)
        if not subject or subject != _subject(two):
            return None
        if one['kind'] == 'date' and _date_differs(one['date'], two['date']):
            return 'date_conflict'
        if one['kind'] == 'time' and _time_differs(one['date'], two['date']):
            return 'time_conflict'
        if one['kind'] == 'place' and not _same_thing(one['value'], two['value']):
            return 'place_conflict'
        if one['kind'] == 'amount' and _amount_differs(one, two):
            return 'amount_conflict'
    if one['kind'] in ('event', 'relationship') and two['kind'] == one['kind']:
        a, b = one['attributes'] or {}, two['attributes'] or {}
        if not (a.get('act') and b.get('act')) or action_key(a['act']) != action_key(b['act']):
            return None
        if _named(a.get('actor')) and _named(a.get('target')) and _named(b.get('actor')) and _named(b.get('target')):
            if (_same_thing(a['actor'], b['target']) and _same_thing(a['target'], b['actor'])
                    and not _same_thing(a['actor'], a['target']) and not _same_thing(a['actor'], b['actor'])):
                return 'actor_reversal'
        if (_named(a.get('actor')) and _named(b.get('actor')) and a.get('target') and b.get('target')
                and _same_thing(a['target'], b['target']) and not _same_thing(a['actor'], b['actor'])):
            return 'actor_conflict'
    return None


def conflict_groups(facts):
    """Connected groups of conflicting facts: {fact id: {'group', 'reasons', 'with'}}."""
    parent = {}

    def find(item):
        parent.setdefault(item, item)
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    reasons = collections.defaultdict(set)
    pairs = conflicting_pairs(facts)
    for first, second, reason in pairs:
        parent[find(first)] = find(second)
    members = collections.defaultdict(set)
    for first, second, reason in pairs:
        for item in (first, second):
            members[find(item)].add(item)
            reasons[find(item)].add(reason)
    result = {}
    for root, group in members.items():
        name = 'cg_' + digest(sorted(group))[:16]
        for item in group:
            result[item] = {'group': name, 'reasons': sorted(reasons[root]), 'with': sorted(group - {item})}
    return result


# ---------------------------------------------------------------- reading a case

def _decode(row):
    return {**dict(row), 'attributes': json.loads(row['attributes']), 'provenance': json.loads(row['provenance']),
            'verification': json.loads(row['verification']), 'changes': json.loads(row['changes'] or 'null')}


def _latest_runs(conn, case_id):
    return conn.execute('''
        SELECT * FROM evidence_runs WHERE rowid IN (SELECT MAX(rowid) FROM evidence_runs WHERE case_id=? GROUP BY document_id)
    ''', (case_id,)).fetchall()


def case_evidence(conn, case_id):
    """The whole evidence picture of a case: current facts, conflicts, coverage and status. See the contract."""
    docs = documents(conn, case_id)
    states = {document['id']: _state(conn, document['id']) for document in docs}
    order = {document['id']: index for index, document in enumerate(docs)}
    complete = conn.execute('''
        SELECT id, document_id FROM evidence_runs WHERE rowid IN (
            SELECT MAX(rowid) FROM evidence_runs WHERE case_id=? AND status='complete' GROUP BY document_id)
    ''', (case_id,)).fetchall()
    run_ids = [row['id'] for row in complete]
    rows = []
    if run_ids:
        rows = conn.execute(f'''
            SELECT f.*, (SELECT MIN(x.rowid) FROM evidence_facts x WHERE x.fact_id=f.fact_id) AS first_rowid
            FROM evidence_facts f
            JOIN (SELECT fact_id, MAX(version) AS version FROM evidence_facts WHERE case_id=? GROUP BY fact_id) m
              ON m.fact_id=f.fact_id AND m.version=f.version
            WHERE f.fact_id IN (SELECT fact_id FROM evidence_run_facts WHERE run_id IN ({','.join('?' * len(run_ids))}))
        ''', (case_id, *run_ids)).fetchall()
    corrections = {row['fact_id']: row['n'] for row in conn.execute(
        "SELECT fact_id, COUNT(*) AS n FROM evidence_facts WHERE case_id=? AND origin='officer' GROUP BY fact_id",
        (case_id,))}
    facts = []
    for row in rows:
        fact = _decode(row)
        passage = states.get(fact['document_id'], {'passages': {}})['passages'].get(fact['passage_id'])
        current = bool(passage and passage['status'] in ('pass', 'form')
                       and passage['revision'] == fact['passage_revision'])
        officer = fact['status'] in OFFICER_STATUSES
        fact['stored_status'] = fact['status']
        fact['status'] = 'stale' if not current else fact['status']
        fact['current'] = current
        fact['corrections'] = corrections.get(fact['fact_id'], 0)
        fact['officer'] = officer
        facts.append(fact)
    facts.sort(key=lambda f: (order.get(f['document_id'], 99), states[f['document_id']]['passages']
                              .get(f['passage_id'], {'ordinal': 10 ** 9})['ordinal'], f['first_rowid']))
    shaped = [{**fact, 'id': fact['fact_id']} for fact in facts]
    conflicts = conflict_groups(shaped)
    view = []
    for fact in shaped:
        link = conflicts.get(fact['id'])
        status = fact['status']
        if link and status != 'stale':
            status = 'conflict'
        view.append({
            'id': fact['id'], 'version': fact['version'], 'kind': fact['kind'], 'value': fact['value'],
            'role': fact['role'], 'date': fact['date'], 'source': fact['source'],
            'document_id': fact['document_id'], 'passage_id': fact['passage_id'], 'status': status,
            'attributes': fact['attributes'], 'provenance': fact['provenance'],
            'verification': fact['verification'], 'conflict': link, 'corrections': fact['corrections'],
            'review': ({'state': fact['stored_status'], 'by': fact['actor'], 'at': fact['created_at'],
                        'reason': fact['reason'], 'action': fact['action']} if fact['origin'] == 'officer' else None),
            'machine_status': fact['stored_status'] if fact['origin'] == 'machine' else None,
        })
    issues, documents_view = [], []
    latest = {row['document_id']: row for row in _latest_runs(conn, case_id)}
    pending = {item['id'] for item in work(conn, case_id)}
    for document in docs:
        state = states[document['id']]
        run = latest.get(document['id'])
        summary = json.loads(run['summary']) if run and run['summary'] else {}
        chunks = len(json.loads(run['plan'])) if run else 0
        done = conn.execute('SELECT COUNT(*) FROM evidence_chunks WHERE run_id=?', (run['id'],)).fetchone()[0] if run else 0
        documents_view.append({
            'id': document['id'], 'kind': document['kind'], 'reporter': document['reporter'],
            'filename': document['filename'], 'document_status': classification(conn, document['id']),
            'run': ({'status': run['status'], 'attempt': run['attempt'], 'chunks': chunks, 'chunks_done': done,
                     'current': run['input_hash'] == state['signature'], 'error': summary.get('error'),
                     'facts': summary.get('facts')} if run else None)})
        for passage_id, passage in state['passages'].items():
            if passage['status'] in ('clarify', 'unresolved'):
                issues.append({'code': 'uncovered_passage', 'document_id': document['id'], 'passage_id': passage_id,
                               'detail': 'This passage has not passed verification, so no fact comes from it.'})
        current_run = run and run['input_hash'] == state['signature']
        if current_run and run['status'] == 'failed':
            issues.append({'code': 'extraction_failed', 'document_id': document['id'], 'passage_id': None,
                           'detail': summary.get('error') or 'Extraction failed. Retry it.'})
        if current_run and run['status'] == 'complete' and not any(
                f['document_id'] == document['id'] and f['status'] != 'stale' for f in view):
            issues.append({'code': 'no_facts', 'document_id': document['id'], 'passage_id': None,
                           'detail': 'Extraction finished but found no facts. Check the passages.'})
    busy = any(state['busy'] for state in states.values()) or bool(pending)
    failed = any(issue['code'] == 'extraction_failed' for issue in issues)
    open_conflicts = any(f['status'] == 'conflict' for f in view)
    if busy:
        status = 'pending'
    elif failed:
        status = 'failed'
    elif issues or open_conflicts or not any(_trusted_for_acceptance(fact) for fact in view):
        status = 'needs_review'
    else:
        status = 'ready'
    return {'facts': view, 'revision': current_revision(conn, case_id), 'status': status,
            'version': EVIDENCE_VERSION, 'issues': issues, 'documents': documents_view,
            'conflicts': [{'group': name, 'reasons': link['reasons'], 'facts': sorted([fid, *link['with']])}
                          for name, (fid, link) in {l['group']: (f, l) for f, l in conflicts.items()}.items()],
            'counts': dict(collections.Counter(f['status'] for f in view))}


def fact_history(conn, case_id, fact_id):
    rows = conn.execute('SELECT * FROM evidence_facts WHERE case_id=? AND fact_id=? ORDER BY version',
                        (case_id, fact_id)).fetchall()
    if not rows:
        return None
    return [{'version': row['version'], 'origin': row['origin'], 'action': row['action'], 'status': row['status'],
             'value': row['value'], 'role': row['role'], 'date': row['date'], 'actor': row['actor'],
             'reason': row['reason'], 'changes': json.loads(row['changes']) if row['changes'] else None,
             'at': row['created_at'], 'run_id': row['run_id']} for row in rows]


# ---------------------------------------------------------------- officer corrections

DATE_FORMAT = regex.compile(r'^(?:(?:\d{4}|\?)-\d{2}-\d{2}|\d{2}:\d{2})$')
ATTRIBUTES = ('subject', 'actor', 'act', 'target')


def correct(store, case_id, fact_id, change):
    """Apply an officer's decision on a fact as a new immutable version.

    `change` holds: revision (the evidence revision the officer read), version (optional, the fact version they
    read), officer, action (confirm | correct | reject | reopen), reason, and for `correct` any of value, role, date
    and attributes. Raises LookupError (no such fact), ValueError (invalid), Conflict (stale revision or version)."""
    with store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        revision = current_revision(conn, case_id)
        if change['revision'] != revision:
            raise Conflict('The evidence changed. Reload it before recording a decision.')
        view = case_evidence(conn, case_id)
        fact = next((item for item in view['facts'] if item['id'] == fact_id), None)
        if fact is None:
            raise LookupError('Fact not found.')
        if change.get('version') is not None and change['version'] != fact['version']:
            raise Conflict('This fact changed. Reload it before recording a decision.')
        if fact['status'] == 'stale':
            raise Conflict('The source passage changed after this fact was read. Wait for the new extraction.')
        latest = conn.execute('SELECT * FROM evidence_facts WHERE fact_id=? ORDER BY version DESC LIMIT 1',
                              (fact_id,)).fetchone()
        action = change['action']
        stored = latest['status']
        values = {'value': latest['value'], 'role': latest['role'], 'date': latest['date']}
        attributes = json.loads(latest['attributes'])
        changes, status = {}, None
        if action == 'confirm':
            if stored not in MACHINE_STATUSES:
                raise Conflict('Only a fact that has not had a decision can be confirmed.')
            status = 'confirmed'
        elif action == 'reject':
            if stored == 'rejected':
                raise Conflict('This fact is already rejected.')
            status = 'rejected'
        elif action == 'reopen':
            if stored not in OFFICER_STATUSES:
                raise Conflict('Only a decided fact can be reopened.')
            machine = conn.execute("SELECT * FROM evidence_facts WHERE fact_id=? AND origin='machine' "
                                   'ORDER BY version DESC LIMIT 1', (fact_id,)).fetchone()
            values = {'value': machine['value'], 'role': machine['role'], 'date': machine['date']}
            attributes = json.loads(machine['attributes'])
            status = machine['status']
        elif action == 'correct':
            if stored == 'rejected':
                raise Conflict('Reopen a rejected fact before correcting it.')
            values, attributes, changes = _apply_correction(latest, values, attributes, change)
            if not changes:
                raise ValueError('Nothing differs from the current record.')
            status = 'corrected'
        else:
            raise ValueError('Unknown action.')
        if action != 'correct':
            changes = {key: {'from': latest[key], 'to': values[key]} for key in values if latest[key] != values[key]}
        version = latest['version'] + 1
        conn.execute('''
            INSERT INTO evidence_facts (fact_id, version, case_id, document_id, passage_id, passage_revision, kind,
                value, role, date, source, attributes, provenance, verification, status, origin, action, actor, reason,
                changes, run_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'officer', ?, ?, ?, ?, ?, ?)
        ''', (fact_id, version, case_id, latest['document_id'], latest['passage_id'], latest['passage_revision'],
              latest['kind'], values['value'], values['role'], values['date'], latest['source'], encode(attributes),
              latest['provenance'], latest['verification'], status, action, change['officer'], change['reason'],
              encode(changes), latest['run_id'], now()))
        new_revision = bump(conn, case_id, 'correction', change['officer'],
                            {'fact_id': fact_id, 'action': action, 'version': version})
        after = case_evidence(conn, case_id)
        return {'id': fact_id, 'version': version, 'revision': new_revision,
                'status': next(item['status'] for item in after['facts'] if item['id'] == fact_id),
                'fact': next(item for item in after['facts'] if item['id'] == fact_id),
                'evidence_status': after['status']}


def _apply_correction(latest, values, attributes, change):
    kind = latest['kind']
    values, attributes, changes = dict(values), dict(attributes), {}
    value = change.get('value')
    if value is not None and value.strip() and value.strip() != values['value']:
        changes['value'] = {'from': values['value'], 'to': value.strip()}
        values['value'] = value.strip()
    if 'role' in change and change['role'] is not None:
        role = change['role'] or None
        if role is not None and role not in ROLES:
            raise ValueError('Choose a supported role.')
        if role is not None and kind not in ('person', 'identifier'):
            raise ValueError('Only a person or an identifier has a role.')
        if role != values['role']:
            changes['role'] = {'from': values['role'], 'to': role}
            values['role'] = role
    for key in ATTRIBUTES:
        supplied = (change.get('attributes') or {}).get(key)
        if supplied is None:
            continue
        if kind not in ('event', 'relationship', 'date', 'time', 'place', 'amount'):
            raise ValueError('This kind of fact has no such detail to correct.')
        if key in ('actor', 'act', 'target') and kind not in ('event', 'relationship'):
            raise ValueError('Only an event or relationship has an actor, act or target.')
        if supplied.strip() != (attributes.get(key) or ''):
            changes['attributes.' + key] = {'from': attributes.get(key), 'to': supplied.strip() or None}
            attributes[key] = supplied.strip() or None
    if kind in ('event', 'relationship') and any(key.startswith('attributes.') for key in changes) and 'value' not in changes:
        composed = ' '.join(part for part in (attributes.get('actor'), attributes.get('act'), attributes.get('target')) if part)
        if composed and composed != values['value']:
            changes['value'] = {'from': values['value'], 'to': composed}
            values['value'] = composed
    if 'date' in change and change['date'] is not None:
        date = change['date'] or None
        if date is not None and (kind not in ('date', 'time') or not DATE_FORMAT.match(date)):
            raise ValueError('Give a date as YYYY-MM-DD (or ?-MM-DD) or a time as HH:MM, on a date or time fact.')
        if date != values['date']:
            changes['date'] = {'from': values['date'], 'to': date}
            values['date'] = date
    elif 'value' in changes and kind in ('date', 'time'):
        recomputed = when(kind, values['value'])
        if recomputed != values['date']:
            changes['date'] = {'from': values['date'], 'to': recomputed}
            values['date'] = recomputed
    return values, attributes, changes


def export_kind(fact):
    if fact['kind'] == 'identifier':
        subtype = (fact.get('attributes') or {}).get('subtype')
        return EXPORT_KINDS.get(subtype, 'identifier')
    return fact['kind']


def _trusted_for_acceptance(fact):
    """Whether a fact from the evidence record may feed FIR, plan, report or Q&A."""
    status = fact['status']
    if status in ('stale', 'rejected', 'conflict'):
        return False
    if status in ('confirmed', 'corrected'):
        return True
    if status != 'verified':
        return False
    verification = fact.get('verification') or {}
    if verification.get('source_verified') is False:
        return False
    problems = verification.get('problems') or []
    if any(problem.split(':', 1)[0] in TRUST_BLOCKERS or problem in TRUST_BLOCKERS for problem in problems):
        return False
    if problems:
        return False
    return True


def case_facts(conn, case_id):
    """Facts accepted for drafting and investigation. Each row uses status 'accepted' and the component3 contract keys."""
    case = root_case(conn, case_id) or case_id
    view = case_evidence(conn, case)
    rows = []
    for fact in view['facts']:
        if not _trusted_for_acceptance(fact):
            continue
        kind = export_kind(fact)
        rows.append({'fact_id': fact['id'], 'version': fact['version'], 'role': fact['role'],
                     'kind': kind, 'value': fact['value'], 'source': fact['source'],
                     'document_id': fact['document_id'], 'passage_id': fact['passage_id'], 'status': 'accepted'})
    return rows


def retry_failed(store, case_id):
    """Queue a fresh attempt for every document whose current extraction run failed. Returns how many."""
    with store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        count = 0
        for document in documents(conn, case_id):
            state = _state(conn, document['id'])
            run = conn.execute('SELECT * FROM evidence_runs WHERE document_id=? ORDER BY rowid DESC LIMIT 1',
                               (document['id'],)).fetchone()
            if not (run and run['status'] == 'failed' and run['input_hash'] == state['signature']):
                continue
            attempt = conn.execute('SELECT MAX(attempt) + 1 FROM evidence_runs WHERE document_id=? AND input_hash=?',
                                   (document['id'], run['input_hash'])).fetchone()[0]
            conn.execute('INSERT INTO evidence_runs (id, case_id, document_id, input_hash, attempt, version, status, '
                         "plan, created_at) VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)",
                         (uuid4().hex, case_id, document['id'], run['input_hash'], attempt, run['version'],
                          run['plan'], now()))
            count += 1
        return count
