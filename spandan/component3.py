"""Evidence-linked section findings and FIR working drafts."""

import json
import hashlib
import math
import os
import re
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field

from .kb.io import load_tables
from .kb.validate import validate_kb
from .models import ModelError, NLI_REVISION, Response, models_available
from .rules import digest

VERSION = 'component3-v1'
CUTOFF = date(2024, 7, 1)  # Project scope boundary.
POSSIBLE = {'possible', 'possible_with_inference'}


def active(row, day):
    return (row.get('status') not in ('conflict', 'deprecated')
            and row['effective_from'] <= day
            and (not row['effective_to'] or day <= row['effective_to']))


def load_release(path, pilot=None):
    root = Path(path).resolve()
    manifest = (root / 'RELEASE.json').read_bytes()
    release = pilot.verify_release(root, manifest) if pilot else json.loads(manifest)
    if not validate_kb(root).ok:
        raise ValueError('The configured KB did not pass validation.')
    if pilot:
        from .kb.schema import REGISTRY, RuleRow

        tables = {}
        for key, model in REGISTRY.items():
            payload = (root / key).read_bytes()
            if hashlib.sha256(payload).hexdigest() != release['checksums'].get(key):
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


def tokens(text):
    return re.findall(r'[^\W_]+', text.casefold())


@lru_cache(maxsize=4)
def _keyword_index(units):
    docs = {key: Counter(tokens(text)) for key, text, _ in units}
    lengths = {key: sum(words.values()) for key, words in docs.items()}
    avg = sum(lengths.values()) / max(1, len(docs))
    postings = defaultdict(list)
    for key, words in docs.items():
        for term, count in words.items():
            postings[term].append((key, count * 2.2 / (count + 1.2 * (.25 + .75 * lengths[key] / (avg or 1)))))
    return {term: [(key, weight * math.log1p((len(docs) - len(entries) + .5) / (len(entries) + .5)))
                   for key, weight in entries] for term, entries in postings.items()}


def retrieve(queries, units, exact, semantic=None):
    """BM25 and explicit section matching, fused with reciprocal ranks."""
    units = tuple(units)
    postings = _keyword_index(units)
    targets = {key: target for key, _, target in units}
    explicit = sorted(key for key, target in targets.items() if target in exact and key == target)[:12]
    traces, merged = [], []
    for claim_id, query in queries:
        scores = defaultdict(float)
        for term in sorted(set(tokens(query))):
            for key, weight in postings.get(term, ()):
                scores[key] += weight
        keyword = sorted(scores, key=lambda k: (-scores[k], k))[:12]
        meaning = semantic.get(query, []) if semantic else []
        fused = defaultdict(float)
        for ranking in (keyword, meaning, explicit):
            for rank, key in enumerate(ranking, 1):
                fused[targets[key]] += 1 / (60 + rank)
        order = sorted(fused, key=lambda k: (-fused[k], k))[:10]
        traces.append({'claim_id': claim_id, 'query': query, 'keyword': keyword, 'meaning': meaning,
                       'exact': explicit, 'sections': order})
        merged.extend(order)
    return list(dict.fromkeys(merged)), traces


def semantic_rank(queries, units, models):
    model = os.environ.get('SPANDAN_EMBED_MODEL')
    if not model or not queries or not units:
        return {}, {'status': 'not_configured' if not model else 'no_input'}
    inventory = models.inventory()
    try:
        query_texts = list(dict.fromkeys(text for _, text in queries))
        vectors = models.embed(model, query_texts, inventory)
        scores = defaultdict(list)
        for offset in range(0, len(units), 32):
            batch = units[offset:offset + 32]
            compared = vectors @ models.embed(model, [text for _, text, _ in batch], inventory).T
            for query, similarities in zip(query_texts, compared):
                scores[query].extend((float(score), row[0]) for score, row in zip(similarities, batch) if score > 0)
        return {query: [key for _, key in sorted(items, key=lambda item: (-item[0], item[1]))[:12]]
                for query, items in scores.items()}, {'status': 'used', 'model': model, 'digest': inventory[model]}
    except (ModelError, ValueError):
        return {}, {'status': 'unavailable', 'model': model}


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


def assess(rows, claims, models, trace, pilot=False):
    results = {row['id']: {'id': row['id'], 'status': 'verification_unavailable' if pilot else 'missing',
                           'claim_ids': [], 'quotes': [],
                           'reason': 'Support has not been verified.'} for row in rows}
    inventory = models.inventory() if rows else {}
    if not claims or not models_available(models, inventory):
        return results
    evidence = [{'id': c['id'], 'quote': c['quote'], 'kind': c['kind'], 'polarity': c['polarity'],
                 'evidentiality': c['evidentiality'], 'certainty': c['certainty']} for c in claims.values()]
    # Bound prompt size. Cases with many claims require officer review for unmatched elements.
    evidence = evidence[:24]
    visible = {c['id'] for c in evidence}
    for offset in range(0, len(rows), 6):
        pending = {row['id']: row for row in rows[offset:offset + 6]}
        for _ in range(3):
            if not pending:
                break
            payload = {'items': [{'id': row['id'], 'statement': row['element'],
                                  'inference_basis': row.get('inference_basis')} for row in pending.values()],
                       'claims': evidence}
            try:
                proposals = models.chat(models.a, 'Element proposals',
                                        'For each element propose its status, exact claim IDs and a brief reason. '
                                        'Use missing when evidence is insufficient. Never decide a section.',
                                        payload, Assessments, trace, inventory, 1200).items
                verdicts = models.chat(models.b, 'Blind element verification',
                                       'Judge each element independently. Cite an exact continuous quote and claim ID. '
                                       'Do not turn a denial, hearsay, suspicion or uncertainty into affirmative support. '
                                       'Return undetermined if unsure. Check stated inference bases.',
                                       payload, Judgments, trace, inventory, 1200).items
                for key, row in list(pending.items()):
                    p = [item for item in proposals if item.id == key]
                    v = [item for item in verdicts if item.id == key]
                    if len(p) != 1 or len(v) != 1:
                        continue
                    p, v = p[0], v[0]
                    if v.verdict == 'undetermined':
                        if p.status == 'missing':
                            results[key].update(status='missing', reason='Neither model identified support.')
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
                    elif any(claims[i]['polarity'] != 'affirmed' or claims[i]['evidentiality'] != 'direct'
                             or claims[i]['kind'] in ('suspicion', 'opinion') or claims[i]['certainty'] == 'uncertain' for i in ids):
                        continue
                    elif p.status == 'reported' and row['must_be'] != 'inferred' and all(by_id[i]['entailment'] >= .75 for i in ids):
                        status = 'reported'
                    elif (not pilot and p.status == 'inferred' and row['may_be_inferred']
                          and row['must_be'] != 'reported' and p.reason.strip()):
                        status = 'inferred'
                    else:
                        continue
                    linked = [claims[i] for i in ids]
                    results[key].update(status=status, claim_ids=ids, quotes=[c['quote'] for c in linked],
                                        reason=p.reason, verifier=v.model_dump(), nli=[by_id[i] for i in ids],
                                        evidence=[{'claim_id': c['id'], 'quote': c['quote'],
                                                   'document_id': c.get('document_id'),
                                                   'passage_id': c.get('passage_id')} for c in linked])
                    del pending[key]
            except ModelError:
                continue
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
              'special_laws': [], 'similar_cases': [], 'routes': [], 'jurisdiction': jurisdiction}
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
    units = [(key, ' '.join([provisions[key]['title'], provisions[key]['text'],
                             *provisions[key]['illustrations']]), key) for key in schedules]
    for row in elements:
        if row['provision'] in provisions:
            for target in section_targets[provisions[row['provision']]['section']]:
                units.append((row['id'] + '@' + target, row['element'], target))
    for chunk in rows('corpus/chunks.jsonl'):
        for key in chunk['provisions']:
            if key in provisions:
                for target in section_targets[provisions[key]['section']]:
                    units.append((chunk['chunk_id'] + '@' + target, chunk['text'], target))
    queries = [(e['claim_id'], claims[e['claim_id']]['quote']) for e in events]
    supplied = set(exact)
    for claim in claims.values():
        supplied.update(re.findall(r'\bBNS\s*[: ]\s*(\d+[A-Za-z]?)', claim['quote'], re.I))
    exact_targets = {key for key in schedules if key in supplied or provisions[key]['section'] in supplied}
    semantic, result['semantic_search'] = semantic_rank(queries, units, models)
    candidate_ids, result['retrieval'] = retrieve(queries or [(None, '')], units, exact_targets, semantic)
    candidate_ids = list(dict.fromkeys([*sorted(exact_targets), *candidate_ids]))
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
    result['questions'] = list(dict.fromkeys(result['questions']))
    result['routes'] = routing(result['findings'], rows('procedure/procedure_rules.jsonl'), jurisdiction)
    # Pilot releases contain approved rows only (see load_release). A demo may use a draft template, which the
    # workspace labels as not legally approved.
    result['fir_fields'] = [r for r in rows('fir/fir_fields.jsonl') if r['status'] in ('approved', 'draft', 'ready_for_review')]
    result['drafting_rules'] = [r for r in rows('fir/drafting_rules.jsonl')
                                if r['status'] in ('approved', 'draft', 'ready_for_review')]
    result['template_approved'] = all(r['status'] == 'approved' for r in result['fir_fields'] + result['drafting_rules'])
    return result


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


def draft(graph, analysis, sections, officer_fields):
    claims = cleared(graph)
    if analysis.get('incident'):
        claims = {key: claims[key] for key in analysis['incident']['claim_ids']}
    if not claims:
        raise ValueError('The case has no cleared claims.')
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
    narratives = [{'text': f"{claims[i]['reporter']} states: “{claims[i]['quote']}”",
                   'claim_ids': [i], 'quote': claims[i]['quote'],
                   'order_known': any(e['claim_id'] == i and not e['unordered'] for e in graph['events'])}
                  for i in dict.fromkeys([*ordered, *claims])]
    values = {
        'approved_sections': (sections, []),
        'offence_date': (analysis['law_gate']['offence_date'], []),
        'received_at': (graph['case']['received_at'], []),
        'narrative': ([row['text'] for row in narratives], list(claims)),
    }
    locations = [(event['place'], event['claim_id']) for event in graph['events']
                 if event['claim_id'] in claims and event.get('place') and event['polarity'] == 'affirmed'
                 and (not analysis.get('incident') or event['id'] == analysis['incident']['anchor_event'])]
    if locations and len({place for place, _ in locations}) == 1:
        values['occurrence_place'] = (locations[0][0], list(dict.fromkeys(i for _, i in locations)))
    fields = []
    for row in sorted(analysis['fir_fields'], key=lambda item: item['order']):
        value, ids = values.get(row['filled_from'], (None, []))
        officer_value = officer_fields.get(row['id'])
        fields.append({'rule': row, 'value': value if value is not None else officer_value,
                       'claim_ids': ids, 'basis': row['filled_from'] if value is not None else 'officer'})
    return {'output_language': 'en', 'fields': fields, 'sections': sections, 'narrative': narratives,
            'missing': [f['rule']['if_missing'] for f in fields if f['rule']['required'] and not f['value']],
            'check': 'exact_claim_quotes', 'drafting_rules': analysis['drafting_rules']}
