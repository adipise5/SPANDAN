"""Evidence-linked section findings and FIR working drafts."""

import json
import hashlib
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import Field

from .kb.io import content_digest, load_tables
from .kb.validate import validate_kb
from .models import ModelError, NLI_REVISION, Response, models_available
from .retrieval import build_units, rank, rerank, tokens
from .rules import digest, digit_numbers

# Phase 2: named so the prompt registry (spandan/prompts.py) can hash them; text unchanged.
ELEMENT_PROPOSAL_PROMPT = ('For each element propose its status, exact claim IDs and a brief reason. '
                           'Use missing when evidence is insufficient. Never decide a section.')
ELEMENT_VERIFY_PROMPT = ('Judge each element independently. Cite an exact continuous quote and claim ID. '
                         'Do not turn a denial, hearsay, suspicion or uncertainty into affirmative support. '
                         'Return undetermined if unsure. Check stated inference bases.')

# v7.6 counter-argument agent: model B argues against each possible section; only a verified objection counts.
COUNTER_PROMPT = ('You argue against a proposed legal section. For each element, look in the claims for evidence '
                  'that the element is contradicted: a denial, a different actor, object, time or place, or a statement '
                  'that the act did not happen. Cite one exact continuous quote and its claim ID. Return none when no '
                  'claim contradicts the element. Never invent facts and never decide the section.')

VERSION = 'component3-v2'
TOP_SECTIONS = 6  # re-ranked sections that go on to LLM element verification
CUTOFF = date(2024, 7, 1)  # Project scope boundary.
POSSIBLE = {'possible', 'possible_with_inference'}


def active(row, day):
    return (row.get('status') not in ('conflict', 'deprecated')
            and row['effective_from'] <= day
            and (not row['effective_to'] or day <= row['effective_to']))


_RELEASES = {}


def load_release(path, pilot=None):
    """Load and validate the KB. v2: the validated result is kept while no KB file changes.

    Validation re-reads the Gazette sources and checks every row (about 40 s on a laptop). v1 repeated it on every
    FIR page, analysis and plan request. The cache key covers every file's size and modification time, so any edit
    to the KB forces a full re-validation."""
    root = Path(path).resolve()
    files = tuple(sorted((str(f.relative_to(root)), f.stat().st_size, f.stat().st_mtime_ns)
                         for f in root.rglob('*') if f.is_file()))
    key = (str(root), id(pilot) if pilot else None, files)
    if key not in _RELEASES:
        _RELEASES.clear()
        _RELEASES[key] = _load_release(root, pilot)
    return _RELEASES[key]


def _load_release(root, pilot=None):
    manifest = (root / 'RELEASE.json').read_bytes()
    release = pilot.verify_release(root, manifest) if pilot else json.loads(manifest)
    if not validate_kb(root).ok:
        raise ValueError('The configured KB did not pass validation.')
    if pilot:
        from .kb.schema import REGISTRY, RuleRow

        tables = {}
        for key, model in REGISTRY.items():
            payload = (root / key).read_bytes()
            if content_digest(payload, key) != release['checksums'].get(key):
                raise ValueError('A pilot KB table changed after review.')
            rows = [model.model_validate_json(line) for line in payload.splitlines() if line.strip()]
            tables[key] = [row.model_dump(by_alias=True) for row in rows
                           if not isinstance(row, RuleRow) or row.status == 'approved']
    else:
        tables = {key: [row.model_dump(by_alias=True) for row in rows]
                  for key, rows in load_tables(root).items()}
    return release['kb_version'], digest(release), tables


def cleared(graph):
    return {c['id']: c for c in graph['claims'] if c['handoff']
            and c['status'] in ('verified', 'officer_confirmed')}


def law_gate(events, confirmed_date=None):
    observed = {date.fromisoformat(t[key][:10])
                for event in events if event['polarity'] == 'affirmed'
                for t in [event.get('time')] if t and t.get('start') and t.get('end')
                for key in ('start', 'end')}
    if confirmed_date and observed and any((day < CUTOFF) != (confirmed_date < CUTOFF) for day in observed):
        return {'status': 'question', 'question': 'The confirmed date and checked timeline need reconciliation. Review the source dates.'}
    if confirmed_date:
        dates = {confirmed_date}
    else:
        dates = set()
        times = [event['time'] for event in events if event['polarity'] == 'affirmed']
        if not times or any(not t or not t.get('start') or not t.get('end') for t in times):
            return {'status': 'question', 'question': 'What was the date of the alleged offence?'}
        for time in times:
            dates.update(date.fromisoformat(time[k][:10]) for k in ('start', 'end'))
    if max(dates) < CUTOFF:
        return {'status': 'outside_scope', 'reason': 'The incident predates the current-law project scope.'}
    if len(dates) != 1:
        return {'status': 'question', 'question': 'Which calendar date applies to the alleged offence?'}
    return {'status': 'in_scope', 'offence_date': next(iter(dates)).isoformat(),
            'date_basis': 'officer_confirmed' if confirmed_date else 'checked_timeline',
            'acts': ['BNS', 'BNSS', 'BSA']}


class Assessment(Response):
    id: str
    status: Literal['reported', 'inferred', 'missing', 'contradicted']
    claim_ids: list[str] = Field(max_length=8)
    reason: str = Field(max_length=400)


class Assessments(Response):
    items: list[Assessment] = Field(max_length=8)


class Judgment(Response):
    id: str
    verdict: Literal['supported', 'undetermined', 'contradicted']
    claim_id: str | None
    quote: str | None = Field(max_length=1200)


class Judgments(Response):
    items: list[Judgment] = Field(max_length=8)


class Objection(Response):
    id: str
    objection: Literal['contradicted', 'none']
    claim_id: str | None
    quote: str | None = Field(max_length=1200)
    reason: str = Field(max_length=400)


class Objections(Response):
    items: list[Objection] = Field(max_length=12)


def counter_check(findings, claims, models, trace, limit=.75):
    """v7.6: try to break each possible finding. Model B proposes, for each element, a claim that contradicts it;
    the objection counts only if its quote is an exact part of that claim and the NLI model finds the claim
    contradicts the element (>= `limit`, the element check's own contradiction bar). A verified objection turns the
    finding into a question to resolve; it never adds or accepts a section. Returns a summary for the record."""
    summary = {'checked': 0, 'objections': 0, 'unverified': 0, 'status': 'not_run'}
    targets = [f for f in findings if f['outcome'] in POSSIBLE]
    if not targets or not claims:
        return summary
    inventory = models.inventory()
    if not models_available(models, inventory):
        return {**summary, 'status': 'unavailable'}
    evidence = [{'id': c['id'], 'quote': c['quote'], 'polarity': c['polarity']} for c in list(claims.values())[:24]]
    summary['status'] = 'run'
    for finding in targets:
        rows = [item for item in finding['elements'] if item.get('rule')][:12]
        payload = {'section': finding['provision'].get('title'),
                   'items': [{'id': item['rule']['id'], 'statement': item['rule']['element']} for item in rows],
                   'claims': evidence}
        try:
            answer = models.chat(models.b, 'Counter-argument', COUNTER_PROMPT, payload, Objections, trace,
                                 inventory, 1200).items
        except ModelError:
            finding['counter'] = {'status': 'unavailable'}
            continue
        summary['checked'] += 1
        statements = {item['rule']['id']: item['rule']['element'] for item in rows}
        verified, unverified = [], []
        for item in answer:
            if item.objection != 'contradicted' or item.id not in statements:
                continue
            claim = claims.get(item.claim_id or '')
            if not claim or not item.quote or item.quote not in claim['quote']:
                unverified.append({'element': item.id, 'reason': 'quote not found in the cited claim'})
                continue
            try:
                score = models.entailment([(claim['quote'], statements[item.id])])[0]
            except ModelError:
                unverified.append({'element': item.id, 'reason': 'NLI unavailable'})
                continue
            entry = {'element': item.id, 'claim_id': claim['id'], 'quote': item.quote, 'reason': item.reason,
                     'contradiction': round(score['contradiction'], 4)}
            (verified if score['contradiction'] >= limit else unverified).append(entry)
        finding['counter'] = {'status': 'run', 'verified': verified, 'unverified': unverified}
        summary['objections'] += len(verified)
        summary['unverified'] += len(unverified)
        if verified:
            finding['outcome'] = 'question_to_resolve'
            finding['reason'] = ('Counter-argument: a checked claim contradicts an element ('
                                 + '; '.join(f"\"{v['quote']}\"" for v in verified[:2]) + ').')
            finding['questions'].append('A statement appears to contradict this section. Which account is correct?')
    return summary


def assess(rows, claims, models, trace, pilot=False):
    limit = 24
    omitted = max(0, len(claims) - limit)
    scope_note = f' Claims left out of verification: {omitted}.' if omitted else ''
    results = {row['id']: {'id': row['id'], 'status': 'verification_unavailable' if pilot else 'missing',
                           'claim_ids': [], 'quotes': [],
                           'reason': 'Support has not been verified.' + scope_note} for row in rows}
    inventory = models.inventory() if rows else {}
    if not claims or not models_available(models, inventory):
        return results
    ranked = sorted(claims.values(), key=lambda c: (
        c['polarity'] != 'affirmed', c['evidentiality'] != 'direct', c['kind'] != 'event'))
    evidence = [{'id': c['id'], 'quote': c['quote'], 'kind': c['kind'], 'polarity': c['polarity'],
                 'evidentiality': c['evidentiality'], 'certainty': c['certainty']} for c in ranked[:limit]]
    visible = {c['id'] for c in evidence}
    for offset in range(0, len(rows), 6):
        pending = {row['id']: row for row in rows[offset:offset + 6]}
        attempts = 3
        ineligible = Counter()
        for _ in range(attempts):
            if not pending:
                break
            payload = {'items': [{'id': row['id'], 'statement': row['element'],
                                  'inference_basis': row.get('inference_basis')} for row in pending.values()],
                       'claims': evidence}
            try:
                proposals = models.chat(models.a, 'Element proposals', ELEMENT_PROPOSAL_PROMPT,
                                        payload, Assessments, trace, inventory, 1200).items
                verdicts = models.chat(models.b, 'Blind element verification', ELEMENT_VERIFY_PROMPT,
                                       payload, Judgments, trace, inventory, 1200).items
                for key, row in list(pending.items()):
                    p = [item for item in proposals if item.id == key]
                    v = [item for item in verdicts if item.id == key]
                    if len(p) != 1 or len(v) != 1:
                        continue
                    p, v = p[0], v[0]
                    if v.verdict == 'undetermined':
                        if p.status == 'missing':
                            results[key].update(status='missing', reason='Neither model identified support.' + scope_note)
                            del pending[key]
                        continue
                    if v.claim_id not in visible or not v.quote or v.quote not in claims[v.claim_id]['quote']:
                        continue
                    ids = [v.claim_id] if v.verdict == 'contradicted' else list(dict.fromkeys(p.claim_ids))
                    if not ids or v.claim_id not in ids or not set(ids) <= visible:
                        continue
                    checked_ids = [item['id'] for item in evidence] if pilot else ids
                    scores = models.entailment([(claims[i]['quote'], row['element']) for i in checked_ids])
                    if len(scores) != len(checked_ids):
                        continue
                    by_id = dict(zip(checked_ids, scores))
                    contradictions = [i for i in checked_ids if by_id[i]['contradiction'] >= .75]
                    if v.verdict == 'contradicted' or contradictions:
                        status = 'contradicted'
                        ids = list(dict.fromkeys([*([v.claim_id] if v.verdict == 'contradicted' else []), *contradictions]))
                    else:
                        if p.status == 'reported':
                            ids = [v.claim_id]
                        if any(claims[i]['polarity'] != 'affirmed' or claims[i]['evidentiality'] != 'direct'
                               or claims[i]['kind'] in ('suspicion', 'opinion') or claims[i]['certainty'] == 'uncertain'
                               for i in ids):
                            if p.status in ('reported', 'inferred'):
                                ineligible[key] += 1
                            continue
                        if p.status == 'reported' and row['must_be'] != 'inferred' and by_id[v.claim_id]['entailment'] >= .75:
                            status = 'reported'
                        elif (not pilot and p.status == 'inferred' and row['may_be_inferred']
                              and row['must_be'] != 'reported' and p.reason.strip()):
                            status = 'inferred'
                        else:
                            continue
                    linked = [claims[i] for i in ids]
                    results[key].update(status=status, claim_ids=ids, quotes=[c['quote'] for c in linked],
                                        reason=p.reason + scope_note, verifier=v.model_dump(), nli=[by_id[i] for i in ids],
                                        evidence=[{'claim_id': c['id'], 'quote': c['quote'],
                                                   'document_id': c.get('document_id'),
                                                   'passage_id': c.get('passage_id')} for c in linked])
                    del pending[key]
            except ModelError:
                continue
        for key in pending:
            if ineligible[key] == attempts:
                results[key]['reason'] = 'The cited evidence did not qualify as support.' + scope_note
            else:
                results[key].update(status='verification_unavailable',
                                    reason='Verification could not reach a decision after three attempts.' + scope_note)
    return results


def analyze(graph, release, models, confirmed_date=None, exact=(), jurisdiction='unknown', incident=None,
            strict_verification=False):
    version, fingerprint, tables = release
    claims = cleared(graph)
    if incident:
        claims = {key: claims[key] for key in incident['claim_ids']}
    events = [event for event in graph['events'] if event['claim_id'] in claims]
    gate = law_gate(events, confirmed_date)
    result = {'graph_version': graph['version'], 'kb_version': version, 'kb_digest': fingerprint, 'incident': incident,
              'pipeline_version': VERSION, 'nli_version': NLI_REVISION, 'law_gate': gate,
              'findings': [], 'questions': [], 'retrieval': [], 'model_calls': [],
              'section_relevance': {'cited': [], 'supported': [], 'weak_trace': []},
              'special_laws': [], 'similar_cases': [], 'routes': [], 'jurisdiction': jurisdiction,
              'counter_arguments': {'checked': 0, 'objections': 0, 'unverified': 0, 'status': 'not_run'}}
    if gate['status'] != 'in_scope':
        if gate.get('question'):
            result['questions'].append(gate['question'])
        return result
    day = date.fromisoformat(gate['offence_date'])

    def rows(path):
        return [row for row in tables[path] if active(row, day)]

    provisions = {row['id']: row for row in rows('law/provisions.jsonl') if row['act'] == 'BNS'}
    schedules = defaultdict(list)
    for row in rows('law/schedule.jsonl'):
        if row['provision'] in provisions:
            schedules[row['provision']].append(row)
    elements = rows('law/elements.jsonl')
    section_targets = defaultdict(list)
    for key in schedules:
        section_targets[provisions[key]['section']].append(key)
    units = build_units(provisions, schedules, elements, rows('corpus/chunks.jsonl'), section_targets)
    queries = [(e['claim_id'], claims[e['claim_id']]['quote']) for e in events]
    supplied = set(exact)
    in_statements = set()
    for claim in claims.values():
        in_statements.update(re.findall(r'\bBNS\s*[: ]\s*(\d+[A-Za-z]?)', claim['quote'], re.I))
    supplied.update(in_statements)
    exact_targets = {key for key in schedules if key in supplied or provisions[key]['section'] in supplied}
    # A provision somebody cited (the officer, or a checked statement) is separate from one only retrieval surfaced.
    cited_by = {key: 'officer' if {key, provisions[key]['section']} & set(exact) else 'statement'
                for key in exact_targets}
    # Hybrid retrieval (BM25 + dense, fused over the incident's claims), then element-coverage re-ranking.
    ordered, fused, result['retrieval'], result['semantic_search'] = rank(
        queries or [(None, '')], units, exact_targets, models)
    by_target = defaultdict(list)
    for row in elements:
        by_target[row['provision']].append(row)
    ordered, result['reranking'] = rerank(ordered, fused, by_target, [c['quote'] for c in claims.values()], models)
    candidate_ids = list(dict.fromkeys([*sorted(exact_targets), *ordered[:TOP_SECTIONS]]))
    neighbours = rows('law/neighbours.jsonl')
    candidate_sections = {provisions[key]['section'] for key in candidate_ids}
    for row in neighbours:
        for a, b in ((row['from'], row['to']), (row['to'], row['from'])):
            if a in provisions and b in provisions and provisions[a]['section'] in candidate_sections:
                candidate_ids.extend(section_targets[provisions[b]['section']])
    candidate_ids = list(dict.fromkeys(candidate_ids))
    checklist_targets = {key: {key, *schedules[key][0]['checklist_provisions']} for key in candidate_ids}
    needed = set().union(*checklist_targets.values())
    selected_elements = [row for row in elements if row['provision'] in needed and row['provision'] in provisions]
    exceptions = [row for row in rows('law/exceptions.jsonl') if needed.intersection(row['applies_to'])]
    checks = assess(selected_elements + [{**row, 'element': row['facts_that_raise_it'],
                    'must_be': 'reported', 'may_be_inferred': False} for row in exceptions],
                    claims, models, result['model_calls'], pilot=bool(incident) or strict_verification)
    for key in candidate_ids:
        provision = provisions[key]
        section = provision['section']
        targets = checklist_targets[key]
        checklist = [row for row in selected_elements if row['provision'] in targets]
        assessed = [{**checks[row['id']], 'rule': row} for row in sorted(checklist, key=lambda r: r['order'])]
        gaps = [item for item in assessed if item['status'] in ('missing', 'verification_unavailable')]
        possible_exceptions = [row for row in exceptions
                               if targets.intersection(row['applies_to'])
                               and checks[row['id']]['status'] != 'contradicted']
        questions = [item['rule']['question_if_missing'] or f"Can you clarify: {item['rule']['element']}?"
                     for item in gaps]
        questions.extend(f"Can you clarify: {row['facts_that_raise_it']}?" for row in possible_exceptions)
        comparisons = [row for row in neighbours if any(p in provisions and provisions[p]['section'] == section
                                                       for p in (row['from'], row['to']))]
        questions.extend(row['question_to_distinguish'] for row in comparisons if gaps)
        schedule = schedules[key][0] if len(schedules[key]) == 1 else None
        if not checklist or not schedule or any(item['status'] == 'contradicted' for item in assessed):
            outcome = 'withheld'
            reason = ('No unambiguous checklist or schedule is available.' if not checklist or not schedule
                      else 'A required element is contradicted.')
        elif gaps or possible_exceptions:
            outcome, reason = 'question_to_resolve', 'The checklist or a possible exception needs clarification.'
        elif not incident and not set.intersection(*(set(item['claim_ids']) for item in assessed)):
            outcome, reason = 'question_to_resolve', 'The checked support has not been linked to one occurrence.'
            questions.append('Which of these details refer to the same occurrence?')
        else:
            outcome = 'possible_with_inference' if any(i['status'] == 'inferred' for i in assessed) else 'possible'
            reason = 'The required elements passed evidence checks.'
        result['findings'].append({'provision': provision, 'outcome': outcome, 'reason': reason,
                                  'elements': assessed, 'schedule': schedule,
                                  'exceptions': [{'rule': row, 'assessment': checks[row['id']]}
                                                 for row in possible_exceptions],
                                  'neighbours': comparisons, 'questions': questions,
                                  'tier': 'A' if checklist and all(r['tier'] == 'A' and r['status'] == 'approved'
                                                                 for r in checklist) else 'B'})
        result['questions'].extend(questions)
        result['questions'].extend(row['ask'] for row in rows('fir/missing_info.jsonl')
                                   if key in row['applies_to'] or row['offence_group'].casefold() == provision['title'].casefold())
    text = ' '.join(tokens(' '.join(c['quote'] for c in claims.values())))
    for row in rows('law/special_law_detection.jsonl'):
        signals = [s for s in row['signals'] if tokens(s) and
                   f" {' '.join(tokens(s))} " in f' {text} ']
        if signals:
            result['special_laws'].append({'rule': row, 'matched_signals': signals})
    candidates = set(candidate_ids)
    similar = []
    for row in tables['cases/historical_cases.jsonl']:
        if not row['de_identified']:
            continue
        score = len(set(tokens(row['summary'])) & set(text.split())) + 3 * len(candidates & set(row['mapped_sections']))
        if score:
            similar.append((score, row))
    result['similar_cases'] = [row for _, row in sorted(similar, key=lambda pair: (
        not pair[1]['sections_confirmed_by_expert'], pair[1]['outcome'] == 'unknown', -pair[0], pair[1]['case_id']))[:5]]
    result['counter_arguments'] = counter_check(result['findings'], claims, models, result['model_calls'])
    result['questions'].extend(q for f in result['findings'] if f.get('counter', {}).get('verified')
                               for q in f['questions'][-1:])
    result['questions'] = list(dict.fromkeys(result['questions']))
    result['section_relevance'] = section_relevance(result['findings'], cited_by, fused, ordered)
    result['routes'] = routing(result['findings'], rows('procedure/procedure_rules.jsonl'), jurisdiction)
    # Pilot releases contain approved rows only (see load_release). A demo may use a draft template, which the
    # workspace labels as not legally approved.
    result['fir_fields'] = [r for r in rows('fir/fir_fields.jsonl') if r['status'] in ('approved', 'draft', 'ready_for_review')]
    result['drafting_rules'] = [r for r in rows('fir/drafting_rules.jsonl')
                                if r['status'] in ('approved', 'draft', 'ready_for_review')]
    result['template_approved'] = all(r['status'] == 'approved' for r in result['fir_fields'] + result['drafting_rules'])
    return result


def section_relevance(findings, cited_by, fused, ordered=()):
    """Sort the findings into provisions somebody cited, candidates the checked evidence supports, and a weak
    retrieval trace (surfaced by search or a neighbouring section, with no supported element set).

    Each finding is also tagged with its group in finding['relevance']. Only the first two groups are suggestions;
    the weak trace is shown as a trace so that a search hit is not read as legal relevance."""
    peak = max((fused or {}).values(), default=0) or 1
    rank = {key: n for n, key in enumerate(ordered, 1)}
    groups = {'cited': [], 'supported': [], 'weak_trace': []}
    for finding in findings:
        key = finding['provision']['id']
        supported = finding['outcome'] in POSSIBLE
        group = 'cited' if key in cited_by else 'supported' if supported else 'weak_trace'
        finding['relevance'] = group
        row = {'provision': key, 'outcome': finding['outcome'], 'supported': supported}
        if group == 'cited':
            row['cited_by'] = cited_by[key]
        if group == 'weak_trace':
            row.update(retrieval_score=round((fused or {}).get(key, 0) / peak, 4), retrieval_rank=rank.get(key),
                       reason=finding['reason'])
        groups[group].append(row)
    return groups


def routing(findings, rules, jurisdiction):
    options = [f['schedule'] for f in findings if f['outcome'] in POSSIBLE and f['schedule']]
    route = []
    triggers = []
    if options:
        if any(s['cognizable'] for s in options):
            route.append({'type': 'fir_guidance', 'rules': options})
        else:
            triggers.append('non_cognizable')
        if findings and all(f['schedule'] and f['schedule']['max_years'] is not None
                            and 3 <= f['schedule']['max_years'] < 7 for f in findings):
            triggers.append('preliminary_enquiry')
    if jurisdiction == 'outside':
        triggers.append('zero_fir')
    for trigger in triggers:
        matches = [r for r in rules if r['status'] == 'approved'
                   and r['trigger'] == {'type': trigger, 'value': True}]
        route.append({'type': trigger, 'rules': matches, 'guidance_available': bool(matches)})
    return route


DRAFT_SCHEMA = 3
"""Drafts prepared before schema 3 took the information-received time from the upload time and reduced the
occurrence interval to one date. They are never carried into a new approval; see untrusted_fields."""

FACT_KEYS = ('kind', 'value', 'source', 'document_id', 'passage_id', 'status')
NARRATIVE_FACT_KINDS = frozenset({'event', 'statement', 'claim'})


def accepted_facts(facts):
    """Evidence facts the evidence module accepted. Contract: kind, value, source, document_id, passage_id, status.

    A fact that is not accepted, or lacks any contract key, is ignored rather than guessed at."""
    out, seen = [], set()
    for fact in facts or ():
        if not isinstance(fact, dict) or fact.get('status') != 'accepted':
            continue
        row = {key: '' if fact.get(key) is None else str(fact[key]).strip() for key in FACT_KEYS}
        identity = (row['kind'], row['value'], row['document_id'], row['passage_id'])
        if all(row.values()) and identity not in seen:
            seen.add(identity)
            out.append(row)
    return out


def police_receipt(brief=None, facts=None):
    """When the police received the information, read from the police receipt field only.

    The sources are an accepted evidence fact of kind police_receipt, or the form's date-and-time-of-report field
    (ગુ.જા.તા.ટા.) in the case brief. The time a file was uploaded or imported, and the registration time, are
    different events and are never used here. Returns None when neither source states it."""
    for fact in accepted_facts(facts):
        if fact['kind'] == 'police_receipt':
            return {'value': fact['value'], 'basis': 'evidence_fact', 'source': fact['source'],
                    'document_id': fact['document_id'], 'passage_id': fact['passage_id']}
    reported = ((brief or {}).get('fields') or {}).get('reported') or {}
    stated = reported.get('value') or {}
    dates, times = stated.get('dates') or [], stated.get('times') or []
    if not dates:
        return None
    return {'value': dates[0] + (' ' + times[0] if times else ''), 'basis': 'police_receipt_field',
            'source': 'Case brief · date and time of report', 'quote': reported.get('quote'),
            'date': dates[0], 'time': times[0] if times else None}


def _instant(text):
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))


def interval_text(interval):
    start, end = (interval[key].replace('T', ' ') for key in ('start', 'end'))
    return start if start == end else f'{start} to {end}'


def occurrence_interval(graph, claims, gate, brief=None, scoped=False):
    """The offence's start and end, kept as an interval rather than collapsed to one date.

    Checked timeline events of the selected claims come first. Without them, the form's offence field is used,
    unless the analysis is scoped to one incident (the form cannot be assigned to that incident). The last resort is
    the single date the law gate settled on."""
    spans = [(event['time']['start'], event['time']['end'], event['claim_id']) for event in graph['events']
             if event['claim_id'] in claims and event['polarity'] == 'affirmed'
             and (event.get('time') or {}).get('start') and event['time'].get('end')]
    occurred = ((brief or {}).get('fields') or {}).get('occurred') or {}
    stated = occurred.get('value') or {}
    # v6: a timeline that only knows the day ("today" read against the statement date: 00:00 to 23:59) does not
    # replace the form's offence field when that field gives a time. An FIR written at 00:30 says "today" of the
    # evening before; the form's ગુ.બ.તા.ટા. is the precise record.
    whole_days = spans and all(str(s).endswith(('00:00:00+05:30', '00:00:00')) and str(e).endswith(('23:59:59+05:30', '23:59:59'))
                               for s, e, _ in spans)
    if whole_days and stated.get('dates') and stated.get('times') and not scoped:
        spans = []
    if spans:
        start = min(spans, key=lambda span: _instant(span[0]))[0]
        end = max(spans, key=lambda span: _instant(span[1]))[1]
        return {'start': start, 'end': end, 'basis': 'checked_timeline',
                'claim_ids': list(dict.fromkeys(span[2] for span in spans))}
    dates, times = stated.get('dates') or [], stated.get('times') or []
    if dates and not scoped:
        first, last = min(dates), max(dates)
        start = first + (' ' + times[0] if times else '')
        if first != last:
            end = last + (' ' + times[-1] if len(times) > 1 else '')
        elif len(times) > 1:
            end = first + ' ' + times[-1]
        else:
            end = start
        return {'start': start, 'end': end, 'basis': 'case_brief', 'claim_ids': [], 'quote': occurred.get('quote')}
    day = gate['offence_date']
    return {'start': day, 'end': day, 'basis': gate.get('date_basis', 'law_gate'), 'claim_ids': []}


def _same_words(a, b):
    return ' '.join(a.split()).casefold() == ' '.join(b.split()).casefold()


def fact_narrative(facts, claims, ordered, graph, incident):
    """Narrative rows from accepted evidence facts only. A row that matches a cleared claim keeps that claim id.

    Within a selected incident a fact that matches none of its claims is left out, because it cannot be linked."""
    unordered = {e['claim_id'] for e in graph['events'] if e['unordered']}
    rows = []
    for fact in facts:
        if fact['kind'] not in NARRATIVE_FACT_KINDS:
            continue
        match = next((i for i, c in claims.items()
                      if str(c.get('document_id')) == fact['document_id'] and str(c.get('passage_id')) == fact['passage_id']
                      and (_same_words(c['quote'], fact['value']) or fact['value'] in c['quote'])), None)
        if match is None and incident:
            continue
        who = claims[match]['reporter'] if match else None
        rows.append({'text': f"{who} states: “{fact['value']}”" if who else f"“{fact['value']}” ({fact['source']})",
                     'claim_ids': [match] if match else [], 'quote': fact['value'],
                     'order_known': bool(match) and match not in unordered, 'source': fact['source'],
                     'document_id': fact['document_id'], 'passage_id': fact['passage_id'], 'fact_kind': fact['kind']})
    position = {claim_id: n for n, claim_id in enumerate(ordered)}
    rows.sort(key=lambda row: position.get(row['claim_ids'][0], len(position)) if row['claim_ids'] else len(position))
    return rows


DRAFT_VERIFIER = 'draft-verifier-v1'


def verify_draft(value, graph, facts=None):
    """v7.6 draft verifier: every system-written narrative row must rest on a cleared claim or an accepted fact
    whose text contains the quoted words, and must carry no number that its support does not contain. Fields the
    officer typed are listed as officer-supplied (not machine-checked). Returns {ok, unsupported, officer_supplied}."""
    claims = {c['id']: c for c in graph.get('claims', [])}
    accepted = accepted_facts(facts) if facts is not None else []
    unsupported = []
    for n, row in enumerate(value.get('narrative') or []):
        support = [claims[i]['quote'] for i in row.get('claim_ids') or [] if i in claims]
        support += [f['value'] for f in accepted if f['value'] == row.get('quote')
                    and f.get('document_id') == row.get('document_id', f.get('document_id'))]
        quote = row.get('quote') or ''
        if not support or not any(quote in text for text in support):
            unsupported.append({'row': n, 'reason': 'no cleared claim or accepted fact contains the quoted words'})
            continue
        extra = digit_numbers(row.get('text') or '') - digit_numbers(' '.join(support))
        reporter_numbers = digit_numbers(' '.join(claims[i].get('reporter') or '' for i in row.get('claim_ids') or []
                                                  if i in claims))
        extra -= reporter_numbers
        if extra:
            unsupported.append({'row': n, 'reason': 'a number is not in the supporting evidence',
                                'numbers': sorted(extra)})
    for field in value.get('fields') or []:
        if field.get('basis') == 'occurrence_place' and isinstance(field.get('value'), str):
            support = ' '.join(claims[i]['quote'] for i in field.get('claim_ids') or [] if i in claims)
            if digit_numbers(field['value']) - digit_numbers(support):
                unsupported.append({'field': field['rule']['id'], 'reason': 'a number is not in the supporting claims'})
    officer = [f['rule']['id'] for f in value.get('fields') or [] if f.get('basis') == 'officer' and f.get('value')]
    return {'version': DRAFT_VERIFIER, 'ok': not unsupported, 'rows': len(value.get('narrative') or []),
            'unsupported': unsupported, 'officer_supplied': officer}


def untrusted_fields(frozen):
    """FIR field ids in an older frozen draft whose values cannot be trusted, with the reason.

    A frozen registration is never rewritten. These values are simply not copied into anything new."""
    if not frozen or frozen.get('draft_schema', 0) >= DRAFT_SCHEMA:
        return {}
    out = {}
    for field in frozen.get('fields', []):
        rule = field.get('rule') or {}
        if rule.get('filled_from') == 'received_at' and field.get('basis') == 'received_at':
            out[rule['id']] = 'The receipt time was the upload time, not the police receipt field.'
        elif rule.get('filled_from') == 'offence_date':
            out[rule['id']] = 'The occurrence interval was reduced to a single date.'
    return out


def effective_fields(frozen, supplements=()):
    """Frozen FIR field values with later supplements laid over them, each value labelled with where it came from.

    Untrusted legacy values are dropped. A supplement (oldest first) replaces a field's value only in this view;
    the frozen draft itself is unchanged."""
    blocked = untrusted_fields(frozen)
    values = {}
    for field in (frozen or {}).get('fields', []):
        rule_id = field['rule']['id']
        if field.get('value') and rule_id not in blocked:
            values[rule_id] = {'value': field['value'], 'basis': 'registered', 'untrusted': None}
    for supplement in supplements:
        for rule_id, change in (supplement.get('corrections') or {}).items():
            values[rule_id] = {'value': change['value'], 'basis': 'supplement', 'supplement_id': supplement.get('id'),
                               'source': change.get('source'), 'untrusted': None}
    return values


def draft(graph, analysis, sections, officer_fields, brief=None, facts=None):
    """The FIR working draft.

    brief: the case brief record. Only its police-receipt field supplies the information-received time.
    facts: evidence facts (see accepted_facts). When given, the narrative is built from accepted facts only; when
    None (the evidence module is not available) it is built from the cleared claims as before."""
    claims = cleared(graph)
    incident = analysis.get('incident')
    if incident:
        claims = {key: claims[key] for key in incident['claim_ids']}
    accepted = accepted_facts(facts) if facts is not None else None
    if not claims and not accepted:
        raise ValueError('The case has no accepted evidence facts.' if accepted is not None
                         else 'The case has no cleared claims.')
    events = {event['id']: event['claim_id'] for event in graph['events'] if event['claim_id'] in claims}
    incoming = Counter()
    outgoing = defaultdict(list)
    for link in graph['order_links']:
        a, b = link['from'], link['to']
        if a in events and b in events:
            incoming[b] += 1
            outgoing[a].append(b)
    ordered = []
    queue = [e for e in events if not incoming[e]]
    for event in queue:
        ordered.append(events[event])
        for successor in outgoing[event]:
            incoming[successor] -= 1
            if not incoming[successor]:
                queue.append(successor)
    if accepted is None:
        narratives = [{'text': f"{claims[i]['reporter']} states: “{claims[i]['quote']}”",
                       'claim_ids': [i], 'quote': claims[i]['quote'],
                       'order_known': any(e['claim_id'] == i and not e['unordered'] for e in graph['events'])}
                      for i in dict.fromkeys([*ordered, *claims])]
        narrative_ids = list(claims)
    else:
        narratives = fact_narrative(accepted, claims, list(dict.fromkeys(ordered)), graph, incident)
        if not narratives:
            raise ValueError('No checked fact describes what happened yet, so the FIR narrative cannot be written. On '
                             'the Case tab, open "Inspect extracted facts", confirm the facts that describe the offence, '
                             'then save again.')
        narrative_ids = list(dict.fromkeys(i for row in narratives for i in row['claim_ids']))
    receipt = police_receipt(brief, facts)
    interval = occurrence_interval(graph, claims, analysis['law_gate'], brief, scoped=bool(incident))
    values = {
        'approved_sections': (sections, []),
        'offence_date': (interval_text(interval), interval['claim_ids']),
        'narrative': ([row['text'] for row in narratives], narrative_ids),
    }
    if receipt:
        values['received_at'] = (receipt['value'], [])
    locations = [(event['place'], event['claim_id']) for event in graph['events']
                 if event['claim_id'] in claims and event.get('place') and event['polarity'] == 'affirmed'
                 and (not incident or event['id'] == incident['anchor_event'])]
    if locations and len({place for place, _ in locations}) == 1:
        values['occurrence_place'] = (locations[0][0], list(dict.fromkeys(i for _, i in locations)))
    provenance = {'received_at': receipt, 'offence_date': interval}
    fields = []
    for row in sorted(analysis['fir_fields'], key=lambda item: item['order']):
        value, ids = values.get(row['filled_from'], (None, []))
        officer_value = officer_fields.get(row['id'])
        fields.append({'rule': row, 'value': value if value is not None else officer_value,
                       'claim_ids': ids, 'basis': row['filled_from'] if value is not None else 'officer',
                       'source': provenance.get(row['filled_from']) if value is not None else None})
    return {'output_language': 'en', 'fields': fields, 'sections': sections, 'narrative': narratives,
            'missing': [f['rule']['if_missing'] for f in fields if f['rule']['required'] and not f['value']],
            'check': 'exact_claim_quotes' if accepted is None else 'accepted_evidence_facts',
            'narrative_basis': 'cleared_claims' if accepted is None else 'accepted_facts',
            'draft_schema': DRAFT_SCHEMA, 'occurrence': interval, 'police_receipt': receipt,
            'drafting_rules': analysis['drafting_rules']}
