"""v6 generic reader: retrieve the few sentences that matter, then ask a small model one narrow question.

v5 read the 24 situation facts and the "done" evidence with hand-written phrase lists fitted to one police
station's FIRs. This module reads the same things without phrase lists:

1. split every case document into sentences;
2. for each question, find the most relevant sentences with a multilingual embedding model (bge-m3 reads
   Gujarati and English), with a character n-gram fallback when no embedding model is available;
3. ask the small model one question about those numbered sentences: yes, no or not stated, and which sentence.

The answer's quote is the sentence the model points at, so it is in the document by construction. The model gets
a definition of each fact (what counts and what does not), not keywords. Rules still decide what the form and the
cited sections settle; officer answers still override everything (checklist.situation).

`embed(texts) -> unit vectors` and `ask(instruction, data, schema) -> dict` are supplied by the caller, so the app,
the benchmark and the tests can use different backends.

Small models agree too readily with a yes/no question (on dev FIRs gemma3:4b said yes to 47% of false facts). The
default style is therefore a forced choice between the fact's two statements, with "when in doubt, B".
"""

import hashlib
import math
from collections import Counter

import regex

READER_VERSION = 'reader-v6.1'  # Phase 1: trust keyed by model digest, lower confidence bound
TOP_K = 5
MAX_SENTENCE = 320

# What each fact means, as told to the model. These are the annotation guidelines of the benchmark
# (docs/v5/BENCHMARK.md section 2), not keywords. `search` is a short query for retrieval in English and Gujarati.
FACTS = {
    'accused_named': ('Is an accused person identified by name?',
                      'Yes if any accused or suspect is named. A complainant or witness does not count.',
                      'accused person named આરોપીનું નામ'),
    'accused_unknown': ('Is any offender not yet identified?',
                        'Yes if an offender is unknown or unidentified, including unnamed members of a crowd.',
                        'unknown person offender અજાણ્યો ઇસમ'),
    'accused_caught': ('Was an accused caught, detained or arrested?',
                       'Yes if police or the public caught, detained or arrested an accused, at the scene or later.',
                       'accused caught arrested detained પકડી પાડેલ અટક'),
    'accused_absconding': ('Did a named accused run away or could not be found?',
                           'Yes only if an accused who is identified fled, is absconding or was not found.',
                           'accused ran away absconding not found નાસી ગયેલ મળી આવેલ નથી'),
    'multiple_accused': ('Is there more than one accused?', 'Yes if two or more people are accused.',
                         'accused persons together આરોપીઓ'),
    'victim_injured': ('Was anyone hurt?', 'Yes if any person was injured or needed treatment.',
                       'injury hurt treatment hospital ઇજા સારવાર'),
    'victim_died': ('Did anyone die?', 'Yes if a person died in the incident.', 'died death મરણ મોત'),
    'victim_female': ('Is the victim of this offence a woman or girl?',
                      'Yes if the offence is against a woman or girl (her body, her modesty) or a missing girl. '
                      'A woman who is only the complainant or a witness does not count.',
                      'woman girl victim harassment દીકરી સ્ત્રી'),
    'victim_minor': ('Is the victim under 18?',
                     'Yes if the victim is a child under 18. A child mentioned in passing (a relative) does not count.',
                     'age years child minor ઉંમર વર્ષ સગીર'),
    'missing_person': ('Is a person missing or kidnapped?', 'Yes if someone is missing, taken away or kidnapped.',
                       'missing kidnapped taken away ગુમ ભગાડી'),
    'vehicle_involved': ('Was a vehicle driven, used or stolen in the offence?',
                         'Yes if a vehicle was part of the offence. A vehicle only mentioned (how someone travelled '
                         'to the police station) does not count.',
                         'vehicle driving motorcycle car વાહન ચલાવી મોટર સાયકલ'),
    'vehicle_stolen': ('Was a vehicle stolen?', 'Yes if the stolen property is a vehicle.',
                       'vehicle stolen theft વાહન ચોરી'),
    'property_lost': ('Was property or money taken from the victim?',
                      'Yes if property or money was stolen, robbed, extorted or cheated from the victim.',
                      'stolen robbed money taken ચોરી લઇ ગયેલ'),
    'property_seized': ('Did police seize any property?',
                        'Yes if police seized or took into custody articles, money, vehicles or samples.',
                        'seized muddamal panchnama કબ્જે મુદ્દામાલ'),
    'weapon_used': ('Was a weapon or object used to attack or threaten?',
                    'Yes if a weapon or an object (stick, knife, pistol, stone) was used to attack or threaten. '
                    'Objects only carried or found do not count.',
                    'weapon knife stick pistol attack હથિયાર ધારીયું લાકડી'),
    'digital_evidence': ('Is a phone, app or online activity part of the evidence?',
                         'Yes if calls, messages, apps or online activity are part of what happened or prove it. '
                         'A phone number in an address does not count.',
                         'mobile phone call message online app મોબાઇલ ફોન'),
    'financial_trail': ('Was money moved by bank, cheque or online transfer?',
                        'Yes if money moved through a bank account, cheque, UPI or online transfer.',
                        'bank account cheque online transfer UPI બેંક ખાતું'),
    'alcohol': ('Was the accused drunk?',
                'Yes only if the accused had been drinking. Liquor found or sold, without anyone drunk, does not count.',
                'drunk smell of alcohol drinking નશો કેફી પીધેલ'),
    'public_place': ('Did the offence happen on a road or in a public place?',
                     'Yes if the place of the offence is a road, market, bus, station or other public place. '
                     'An address mentioned for another reason does not count.',
                     'road public place market bus stand રોડ જાહેર'),
    'police_complainant': ('Is the complaint made by a police officer on behalf of the State?',
                           'Yes if the complainant is a police officer acting on duty.',
                           'complainant police officer on duty સરકાર તરફે ફરીયાદી પોલીસ'),
    'group_offence': ('Was the offence committed by a crowd or unlawful assembly?',
                      'Yes if a crowd or a group of five or more acted together.', 'crowd mob group ટોળું'),
    'road_accident': ('Was there a road accident?', 'Yes if vehicles collided or a vehicle hit a person or object.',
                      'accident collision hit અકસ્માત ટક્કર'),
    'hit_and_run': ('Did the driver leave the scene of the accident?',
                    'Yes if the driver drove away or fled after the accident.', 'driver fled after accident નાસી ગયો'),
    'threat': ('Was a threat made?', 'Yes if anyone threatened to kill, hurt or harm someone.',
               'threatened to kill ધમકી'),
}

FACT_INSTRUCTION = (
    'You read sentences from a Gujarat police case file (Gujarati or English) and answer one question about the case. '
    'Answer "yes" if the sentences show it, in any words (for example, police stopped and held the accused = caught). '
    'Answer "no" if the sentences describe what happened and it did not happen, or show the opposite. Answer '
    '"not_stated" only if the sentences are about something else and do not let you decide. Do not guess from what '
    'is usual for such cases. Follow the definition exactly. Give the number of the sentence your answer rests on.')

DONE_INSTRUCTION = (
    'You read sentences from a Gujarat police case file (Gujarati or English) and decide whether an investigation '
    'step has already been carried out. Answer "yes" only if a sentence records that it was done (past tense, by the '
    'police or a named officer, doctor or expert). An order, a plan, a request still pending, or a sentence that says '
    'it was not done is "no". Answer "not_stated" if the sentences do not mention it. Give the sentence number '
    '(0 if not stated).')

GLOSS = ' First write in "english" a plain English rendering of what the sentences say about the question (at most 40 words); then answer from that.'
ANSWER_SCHEMA = {'type': 'object', 'properties': {
    'english': {'type': 'string', 'maxLength': 300},
    'answer': {'type': 'string', 'enum': ['yes', 'no', 'not_stated']},
    'sentence': {'type': 'integer', 'minimum': 0, 'maximum': TOP_K}}, 'required': ['english', 'answer', 'sentence']}


# ---------------------------------------------------------------- sentences

# A sentence ends at a newline, at । ? !, or at a full stop after a word of three or more letters. Abbreviations
# such as મો.સા. or બ.નં. (one or two letters between dots) do not end a sentence.
_SPLIT = regex.compile(r'(?<=[।?!])\s+|(?<=(?:^|[\s(])[^\s.]{3,}\.)\s+|\n+')


def sentences(documents, english=None):
    """[{doc, doc_name, kind, text, english?}] for every sentence of every document; long lines are cut at
    ~MAX_SENTENCE. A document may bring its own `units` ([{text, english}], the app's checked passages) instead of
    being split. `english(text)` returns an English rendering of a sentence or None."""
    out = []
    for doc in documents:
        if doc.get('units') is not None:
            for unit in doc['units']:
                if len(regex.sub(r'[\W\d_]', '', unit.get('text') or '')) >= 12:
                    out.append({'doc': doc.get('id'), 'doc_name': doc.get('name'), 'kind': doc.get('kind'),
                                'text': unit['text'], 'english': unit.get('english')})
            continue
        for part in _SPLIT.split(doc.get('text') or ''):
            part = regex.sub(r'\s+', ' ', part).strip()
            while part:
                piece, part = part[:MAX_SENTENCE], part[MAX_SENTENCE:]
                if len(part) and ' ' in piece[-60:]:  # cut at a space, not inside a word
                    cut = piece.rfind(' ')
                    piece, part = piece[:cut], piece[cut:] + part
                piece, part = piece.strip(), part.strip()
                if len(regex.sub(r'[\W\d_]', '', piece)) >= 12:
                    out.append({'doc': doc.get('id'), 'doc_name': doc.get('name'), 'kind': doc.get('kind'),
                                'text': piece, 'english': english(piece) if english else None})
    return out


def _shown(sentence):
    """What the model reads: the English rendering when there is one, else the original."""
    return sentence.get('english') or sentence['text']


def fingerprint(documents):
    h = hashlib.sha256()
    for doc in documents:
        h.update((doc.get('id') or '').encode())
        h.update((doc.get('text') or '').encode())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- retrieval

def _grams(text, n=3):
    text = regex.sub(r'\s+', ' ', text.lower())
    return Counter(text[i:i + n] for i in range(max(0, len(text) - n + 1)))


class Index:
    """Sentences with embeddings (or character trigram vectors when `embed` is None)."""

    def __init__(self, sents, embed=None):
        self.sents = sents
        self.embed = embed
        self.vectors = embed([_shown(s) for s in sents]) if (embed and sents) else None
        self.grams = None if self.vectors is not None else [_grams(_shown(s)) for s in sents]
        if self.grams is not None:
            df = Counter(g for c in self.grams for g in c)
            self.idf = {g: math.log((1 + len(sents)) / (1 + n)) + 1 for g, n in df.items()}

    def top(self, query, k=TOP_K):
        if not self.sents:
            return []
        if self.vectors is not None:
            q = self.embed([query])[0]
            scores = self.vectors @ q
        else:
            qg = _grams(query)
            scores = []
            for c in self.grams:
                dot = sum(qg[g] * c[g] * self.idf.get(g, 1) ** 2 for g in qg if g in c)
                norm = math.sqrt(sum((v * self.idf.get(g, 1)) ** 2 for g, v in c.items())) or 1
                scores.append(dot / norm)
        order = sorted(range(len(self.sents)), key=lambda i: -scores[i])[:k]
        return sorted(order)  # keep document order, so the model reads them as a passage


# ---------------------------------------------------------------- asking

def _ask(ask, instruction, question, definition, context, picked):
    numbered = [{'n': i + 1, 'text': _shown(context[j])} for i, j in enumerate(picked)]
    data = {'question': question, 'definition': definition, 'sentences': numbered}
    try:
        reply = ask(instruction + GLOSS, data, ANSWER_SCHEMA) or {}
    except Exception as error:  # a model failure is an abstention, never a guess
        return {'answer': 'error', 'error': type(error).__name__}
    answer = reply.get('answer')
    return _grounded(answer if answer in ('yes', 'no', 'not_stated') else None, reply.get('sentence') or 0,
                     context, picked)


CHOICE_INSTRUCTION = (
    'You read sentences from a Gujarat police case file (Gujarati or English) and decide which statement about the '
    'case they support. Choose "A" only if the sentences show statement A, in any words. Choose "B" if they show '
    'statement B, or if they describe the incident and nothing in them makes A true. Choose "C" only if the sentences '
    'are about something else. A must be shown, not assumed from what is usual: when in doubt between A and B, '
    'choose B. Follow the definition exactly. Give the number of the sentence your choice rests on.')
CHOICE_SCHEMA = {'type': 'object', 'properties': {
    'english': {'type': 'string', 'maxLength': 300},
    'choice': {'type': 'string', 'enum': ['A', 'B', 'C']},
    'sentence': {'type': 'integer', 'minimum': 0, 'maximum': TOP_K}}, 'required': ['english', 'choice', 'sentence']}
STYLE = 'question'  # 'question' (yes / no / not stated) or 'choice' (A / B / not stated); measured in docs/v6


def _choose(ask, statements, definition, context, picked):
    numbered = [{'n': i + 1, 'text': _shown(context[j])} for i, j in enumerate(picked)]
    data = {'A': statements[0], 'B': statements[1], 'definition': definition, 'sentences': numbered}
    try:
        reply = ask(CHOICE_INSTRUCTION + GLOSS, data, CHOICE_SCHEMA) or {}
    except Exception as error:
        return {'answer': 'error', 'error': type(error).__name__}
    answer = {'A': 'yes', 'B': 'no', 'C': 'not_stated'}.get(reply.get('choice'))
    return _grounded(answer, reply.get('sentence') or 0, context, picked)


def _grounded(answer, n, context, picked):
    if answer is None:
        return {'answer': 'error', 'error': 'bad answer'}
    if answer == 'yes' and not 1 <= n <= len(picked):
        return {'answer': 'not_stated', 'note': 'no sentence given'}  # a yes without its sentence is not used
    out = {'answer': answer}
    if 1 <= n <= len(picked) and answer != 'not_stated':
        s = context[picked[n - 1]]
        out.update(quote=s['text'], doc=s['doc'], doc_name=s['doc_name'])
    return out


def read_facts(documents, ask, *, embed=None, only=None, offence='', style=None, english=None, trust=None,
               second_ask=None):
    """{fact: {answer: yes|no|not_stated|error, quote?, doc?}} for the facts in `only` (default: all).

    v7.5 second reader: with `second_ask` (a different model), every yes/no answer is asked again on the same
    sentences; `second` and `agree` are recorded. A disagreement is never trusted to act alone. An agreement uses the
    trust measured for agreeing answers (`yes_agree` / `no_agree` in the table) when the table has it, otherwise the
    single-reader trust: the second reader can only remove automation unless calibration shows agreement earns it."""
    from .checklist import FEATURES  # the A and B statements of each fact
    style = style or STYLE
    index = Index(sentences(documents, english), embed)
    out = {}
    for name in (only if only is not None else FACTS):
        question, definition, search = FACTS[name]
        picked = index.top(question + ' ' + search)
        if not picked:
            out[name] = {'answer': 'not_stated'}
            continue
        if style == 'choice':
            context = definition + (f' Offence charged: {offence}.' if offence else '')
            out[name] = _choose(ask, FEATURES[name][1:3], context, index.sents, picked)
        else:
            q = question + (f' (Offence charged: {offence})' if offence else '')
            out[name] = _ask(ask, FACT_INSTRUCTION, q, definition, index.sents, picked)
        answer = out[name]['answer']
        if second_ask is not None and answer in ('yes', 'no') and style != 'choice':
            q = question + (f' (Offence charged: {offence})' if offence else '')
            second = _ask(second_ask, FACT_INSTRUCTION, q, definition, index.sents, picked)
            out[name].update(second=second['answer'], agree=second['answer'] == answer)
        if trust is not None and answer in ('yes', 'no'):
            entry = trust.get(name, {})
            if out[name].get('agree') is False:
                out[name]['trust'] = 'suggest'
            elif out[name].get('agree') and f'{answer}_agree' in entry:
                out[name]['trust'] = entry[f'{answer}_agree']
            else:
                out[name]['trust'] = entry.get(answer, 'suggest')
    return out


def read_done(documents, ask, steps, *, embed=None, english=None):
    """{step_id: {answer, quote?, doc?}} for steps [{id, title}]: does the record show the step was done?"""
    index = Index(sentences(documents, english), embed)
    out = {}
    for step in steps:
        picked = index.top(step['title'] + ' ' + step.get('search', ''), k=4)
        if not picked:
            out[step['id']] = {'answer': 'not_stated'}
            continue
        out[step['id']] = _ask(ask, DONE_INSTRUCTION, 'Was this step carried out: ' + step['title'] + '?',
                               'Done means carried out and recorded, not ordered or planned.', index.sents, picked)
    return out


# ---------------------------------------------------------------- in the app (LangGraph node `read_case`)

import json as _json  # noqa: E402
import os as _os  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
from typing import Literal as _Literal  # noqa: E402

ENABLED = _os.environ.get('SPANDAN_READER', '1') != '0'
TRUST_FILE = _Path(__file__).with_name('reader_trust.json')
EMBED_MODEL = _os.environ.get('SPANDAN_READER_EMBED', 'bge-m3')
# 'fill' (default): the model settles only facts the rules left unknown. 'calibrated': it also reads facts the
# phrase lists read; meant for a stronger model once the benchmark shows it lowers officer actions (docs/v6).
MODE = _os.environ.get('SPANDAN_READER_MODE', 'fill')
# v7.5: ask model A as a second reader of every yes/no answer (off by default: one more call per unsettled fact;
# turn on together with a trust table calibrated on second-reader readings, read_cases.py --second-model).
SECOND_READER = _os.environ.get('SPANDAN_SECOND_READER', '0') == '1'


APP_BUDGET = 240  # tokens per reader answer, in the app and in calibration (bench/checklist/read_cases.py)


def answer_model():
    """The structured answer the reader asks for: one definition for the app and for calibration, so the trust table
    is measured under the decoding the app uses."""
    from pydantic import Field

    from .models import Response

    class Answer(Response):
        english: str = Field(default='', max_length=600)
        answer: _Literal['yes', 'no', 'not_stated']
        sentence: int = Field(ge=0, le=TOP_K)
    return Answer


def trust_table():
    try:
        return _json.loads(TRUST_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def trust_for(table, model, inventory):
    """(facts table, reason). Phase 1: a trust table applies only to the exact model build it was measured on, so a
    re-pulled or different model under the same name is never trusted to act alone."""
    if not table or table.get('model') != model:
        return {}, 'not measured for this model'
    digest = table.get('model_digest')
    if not digest:
        return {}, 'trust table has no model digest; recalibrate (bench/checklist/calibrate_trust.py)'
    if inventory.get(model) != digest:
        return {}, 'installed model build differs from the one the trust table was measured on'
    return table.get('facts', {}), 'measured on this model build'


def latest_reading(conn, case_id):
    from .component3_api import get_record
    return get_record(conn, case_id, 'situation_reading')


def reading_queued(conn, case_id):
    """True when the case has a brief and its documents changed since the last reading (or it was never read)."""
    if not ENABLED:
        return False
    from .brief_api import case_documents
    from .component3_api import get_record
    brief = get_record(conn, case_id, 'case_brief')
    if not brief or brief.get('kind') == 'chargesheet':
        return False
    last = latest_reading(conn, case_id)
    return not last or last.get('fingerprint') != fingerprint(case_documents(conn, case_id))


class CaseReader:
    """Reads the facts the rules could not settle from the form or the cited sections, once per change of the case
    file. Model B answers; the answers carry the trust measured on the benchmark's dev split for that model, and
    a model the table was not measured on is never trusted to act alone (every disagreement becomes a question)."""

    def __init__(self, models):
        self.models = models

    def advance(self, store, case_id):
        from .brief_api import case_documents, checklist_inputs
        from .checklist import evaluate
        from .component3_api import get_record, save
        from .models import ModelError

        Answer = answer_model()

        with store.connection() as conn:
            brief = get_record(conn, case_id, 'case_brief')
            documents = case_documents(conn, case_id)
            answers, _, facts = checklist_inputs(conn, case_id)
        if not brief:
            return 0
        stamp = fingerprint(documents)
        result = evaluate(documents, brief.get('fields') or {}, None, profile=brief.get('offence_profile'),
                          facts=facts, answers=answers)
        unsettled = [f for f, v in result['situation'].items() if f in FACTS and v['source'] in ('text', 'unknown')
                     and (MODE != 'fill' or v['value'] is None)]
        inventory = self.models.inventory()
        model = self.models.b
        trust, trust_reason = trust_for(trust_table(), model, inventory)
        embed_name = next((name for name in inventory if name.split(':')[0] == EMBED_MODEL), None)
        embed = (lambda texts: self.models.embed(embed_name, texts, inventory)) if embed_name else None
        trace = []

        def ask(instruction, data, schema=None):
            return self.models.chat(model, 'reader', instruction, data, Answer, trace, inventory, budget=APP_BUDGET).model_dump()

        second_model = self.models.a if SECOND_READER and self.models.a != model else None

        def second_ask(instruction, data, schema=None):
            return self.models.chat(second_model, 'second reader', instruction, data, Answer, trace, inventory,
                                    budget=APP_BUDGET).model_dump()

        labels = ', '.join(c[2] for c in (brief.get('offence_profile') or {}).get('cited') or [] if len(c) > 2)
        record = {'fingerprint': stamp, 'reader': READER_VERSION, 'mode': MODE, 'model': model,
                  'embed': embed_name or 'char-3gram',
                  'trusted': bool(trust), 'trust_reason': trust_reason, 'asked': unsettled,
                  **({'second_model': second_model} if second_model else {})}
        try:
            record['facts'] = read_facts(documents, ask, embed=embed, only=unsettled, offence=labels, trust=trust,
                                         second_ask=second_ask if second_model else None)
            record['status'] = 'error' if all(r['answer'] == 'error' for r in record['facts'].values()) and unsettled else 'read'
        except ModelError as error:
            record.update(status='error', error=str(error), facts={})
        record['calls'] = len(trace)
        with store.connection() as conn:
            save(conn, case_id, 'situation_reading', record)
        self.last = record
        return 1
