"""Checklist benchmark (v5): measures the investigation checklist against hand annotations of real documents.

    python bench/checklist/run_benchmark.py --texts <folder of extracted .txt> --out bench/checklist/results/v5.json
        [--model-situation results/model_situation.json] [--label v5]

The real FIRs and chargesheets stay on the test machine; this script reads their extracted text (one .txt per
document, made by bench/checklist/extract_texts.py) and writes counts only. Tasks:

T1  Situation extraction: each of 24 case facts read by rules (and optionally a model) against gold labels.
T2  Checklist applicability: the steps proposed for each FIR against the reference steps (the rules applied to the
    gold facts and corrected sections), for v4 (its checklist lines mapped to step ids) and v5.
T3  Chargesheet concordance: for 5 real chargesheets, which of the steps the investigating officer actually took
    were proposed from the charge paragraph alone (what was known at the start).
T4  Completion detection: steps marked done from the words of a document, against gold.
T5  Burden: steps per case, immediate steps, questions, runtime.
"""

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import regex  # noqa: E402

from spandan import brief as B  # noqa: E402
from spandan import checklist as K  # noqa: E402

HERE = Path(__file__).resolve().parent
GOLD = json.loads((HERE / 'gold_situation.json').read_text(encoding='utf-8'))
GOLD_DONE = json.loads((HERE / 'gold_completion.json').read_text(encoding='utf-8'))
GOLD_CS = json.loads((HERE / 'gold_chargesheets.json').read_text(encoding='utf-8'))

# v4 checklist lines -> v5 step ids. A line can name several steps; element lines are compared separately.
V4_MAP = [
    (r'^Record the statements', ['STATEMENTS']),
    (r'^Trace the unknown accused', ['TRACE_UNKNOWN']),
    (r'^Arrest procedure', ['ARREST_SAFEGUARDS']),
    (r'^Trace the accused who ran away', ['ABSCONDER']),
    (r'^Seize the property', ['SEIZURE', 'SEIZURE_VIDEO']),
    (r'^Check the vehicle number in VAHAN', ['STOLEN_VEHICLE']),
    (r'^Arrange medical examination of the injured', ['INJURY_CERT']),
    (r'^Visit the scene', ['VISIT_SCENE']),
    (r'^Send the FIR copy to the Magistrate', ['MAG_REPORT', 'POLICE_REPORT']),
    (r'MVA 185.*Breath analyser', ['BREATH_BLOOD']), (r'MVA 185.*Medical examination certificate', ['BREATH_BLOOD']),
    (r'MVA 18[45].*Seizure', ['SEIZURE']), (r'Driving licence and registration|Driving licence and RC', ['LICENCE_RC']),
    (r'MVA 185.*Statement of the officer', ['STATEMENTS']), (r'MVA 184.*Spot panchnama', ['VISIT_SCENE']),
    (r'MVA 184.*Eyewitness', ['STATEMENTS']), (r'GPA 66.*Medical examination', ['PROHIBITION_MEDICAL']),
    (r'GPA 66.*Panch witnesses', ['CONDITION_PANCHNAMA']), (r'GPA 65.*Quantity', ['SEIZURE']),
    (r'GPA 65.*Samples', ['EXPERT_EXAM']), (r'GAMBLING 12.*Raid panchnama', ['GAMBLING_RAID']),
    (r'GAMBLING 12.*Cash and playing cards', ['SEIZURE']), (r'GAMBLING 12.*Arrest memos', ['ARREST_SAFEGUARDS']),
    (r'GAMBLING 4.*common gaming house', ['GAMBLING_RAID']), (r'GAMBLING 4.*Cash and instruments', ['SEIZURE']),
    (r'ARMS 25.*Seizure', ['SEIZURE']), (r'ARMS 25.*licence|ARMS 25.*FSL|ARMS 25.*Sanction', ['WEAPON']),
    (r'COPYRIGHT 63.*Seizure', ['SEIZURE']), (r'COPYRIGHT 63.*(Authorisation|Expert)', ['COPYRIGHT_PROOF']),
]
EXCLUDED = {'POLICE_REPORT'}  # proposed for every case by both versions; it would inflate every score


def load_tables():
    tables = {}
    for name in ('law/schedule.jsonl', 'law/provisions.jsonl', 'law/elements.jsonl'):
        path = ROOT / 'kb' / name
        tables[name] = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    return tables


def doc_key(name):
    m = regex.search(r'1119201125(\d{4})', name)
    if not m:
        return None
    key = m[1]
    if key == '0048':
        key += 'a' if 'bns' in name.lower() else 'b'  # two FIRs share 0048; only one file name carries its section
    return key


def v4_ids(fields, resolved):
    lines = B.checklist(fields, resolved)
    ids, unmapped = set(), []
    for line in lines:
        if ': evidence that "' in line:
            continue
        hit = [ids_ for pattern, ids_ in V4_MAP if regex.search(pattern, line)]
        if hit:
            ids.update(i for group in hit for i in group)
        else:
            unmapped.append(line)
    return ids - EXCLUDED, unmapped, lines


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else 0.0 if p is not None and r is not None else None
    return {'tp': tp, 'fp': fp, 'fn': fn, 'precision': p, 'recall': r, 'f1': f}


def round_all(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {k: round_all(v) for k, v in value.items()}
    if isinstance(value, list):
        return [round_all(v) for v in value]
    return value


def gold_profile(key, fields, tables):
    corrected = GOLD['section_corrections'].get(key)
    if corrected:
        sections = []
        for label in corrected:
            act, rest = label.split(' ', 1)
            sections.append({'act': act, 'section': regex.match(r'\d+', rest)[0], 'label': label})
    else:
        sections = fields.get('sections') or []
    return K.offence_profile(sections, tables), sections


POLICIES = ('rules', 'app', 'fill', 'fill_facts', 'verify', 'override', 'calibrated', 'calibrated_yes', 'cuefree', 'cuefree_model',
            'cuefree_calibrated', 'cuefree_calibrated_yes')
TRUST = {}


def policy_inputs(policy, rules_result, reading):
    """How the v6 reader's answers are combined with the rules (see docs/v6). Returns evaluate() keyword arguments.
    rules: v5. fill: the model answers only facts the rules left unknown, and adds steps done that the phrase lists
    did not see. verify: as fill, and the model's 'no' also overrules a phrase-list 'yes' (fact or step done).
    override: the model's answer replaces every phrase-list reading. cuefree: phrase lists off, no model (the
    floor for wording the lists do not know). cuefree_model: phrase lists off, the model reads the text.
    calibrated: each model answer carries the trust measured on the dev split (calibrate_trust.py): trusted answers
    replace the phrase-list reading, others become a question when they disagree; 'done' readings are used only if
    trusted. cuefree_calibrated: the same with the phrase lists off."""
    if policy == 'rules' or not reading and policy != 'cuefree':
        return {}
    if policy == 'cuefree':
        return {'cues': False}
    sit = rules_result['situation']
    done_ids = {i['id'] for i in rules_result['items'] if i['status'] == 'done'}
    facts, done = reading.get('facts', {}), reading.get('done', {})
    if policy == 'app':  # exactly what the app does: reader_mode 'fill' with the trust table, no 'done' readings
        trust = TRUST.get('facts', {})
        return {'readings': {f: {**r, 'trust': trust.get(f, {}).get(r.get('answer'), 'suggest')} for f, r in facts.items()},
                'reader_mode': 'fill'}
    if policy.startswith(('calibrated', 'cuefree_calibrated')):
        trust = TRUST.get('facts', {})
        facts = {f: {**r, 'trust': trust.get(f, {}).get(r.get('answer'), 'suggest')} for f, r in facts.items()}
        if policy.endswith('_yes'):  # an untrusted 'no' never questions a phrase-list 'yes'
            facts = {f: r for f, r in facts.items() if r['trust'] == 'auto' or r.get('answer') == 'yes'}
        done = done if TRUST.get('done', {}).get('yes') == 'auto' else {}
        done = {i: r for i, r in done.items() if r.get('answer') == 'yes'}
        out = {'readings': facts, 'done_readings': done, 'reader_mode': 'calibrated'}
        if policy.startswith('cuefree'):
            out['cues'] = False
        return out
    if policy in ('fill', 'fill_facts'):
        facts = {f: r for f, r in facts.items() if f in sit and sit[f]['value'] is None}
        done = {} if policy == 'fill_facts' else {i: r for i, r in done.items()
                                                    if r.get('answer') == 'yes' and i not in done_ids}
    elif policy == 'verify':
        facts = {f: r for f, r in facts.items() if f in sit and (sit[f]['value'] is None or (
            sit[f]['source'] == 'text' and sit[f]['value'] is True and r.get('answer') == 'no'))}
        done = {i: r for i, r in done.items() if (r.get('answer') == 'yes' and i not in done_ids)
                or (r.get('answer') == 'no' and i in done_ids)}
    out = {'readings': facts, 'done_readings': done, 'reader_mode': 'calibrated'}
    if policy == 'cuefree_model':
        out['cues'] = False
    return out


def run(args):
    tables = ref_tables = load_tables()
    readings_file = json.loads(Path(args.readings).read_text(encoding='utf-8')) if args.readings else {}
    if 'calibrated' in args.policy or args.policy == 'app':
        TRUST.update(json.loads(Path(args.trust).read_text(encoding='utf-8')))
    if args.policy not in ('rules', 'cuefree') and not readings_file:
        raise SystemExit('--policy ' + args.policy + ' needs --readings')
    if args.ablation == 'schedule_only':  # punishment from the section-level schedule, not the Gazette subsection text
        tables = {**tables, 'law/provisions.jsonl': []}
    rule_set = K.rules()
    model_file = json.loads(Path(args.model_situation).read_text(encoding='utf-8')) if args.model_situation else {}
    model_sit = model_file.get('answers', {})
    texts = {}
    for path in sorted(Path(args.texts).glob('*.txt')):
        key = doc_key(path.name)
        if key in GOLD['documents']:
            texts[key] = (path.name, path.read_text(encoding='utf-8'))
    missing = sorted(set(GOLD['documents']) - set(texts))
    if missing:
        raise SystemExit(f'Missing texts for {missing}')

    feat = {split: defaultdict(Counter) for split in ('all', 'dev', 'test')}
    feat_model = {name: {split: defaultdict(Counter) for split in ('all', 'dev', 'test')} for name in ('model', 'hybrid')}
    cover = Counter()
    items = {name: {split: Counter() for split in ('all', 'dev', 'test')} for name in ('v4', 'v5', 'v5_model')}
    per_item = {name: defaultdict(Counter) for name in ('v4', 'v5')}
    burden = defaultdict(list)
    effort = defaultdict(lambda: defaultdict(list))
    legal = Counter()
    sections_found = Counter()
    per_doc = {}
    done_counts = Counter()
    for key, (name, text) in sorted(texts.items()):
        split = GOLD['split'][key]
        fields = B.extract_fields(text, name)
        found, how = K.all_sections(fields, text)
        sections_found[how] += 1
        if args.ablation == 'header_only':  # v4's view: the form header and the brief facts, no narrative, no index
            found = [s for s in (fields.get('sections') or [])]
            how = 'form' if found else 'none'
            header = text[:fields.get('header_end') or len(text)]
            facts = ((fields.get('brief_facts') or {}).get('value') or '')
            docs = [{'id': key, 'name': 'FIR', 'kind': 'complaint', 'text': header + ' ' + facts}]
        else:
            docs = [{'id': key, 'name': 'FIR', 'kind': 'complaint', 'text': text}]
        fields_v5 = {**fields, 'sections': found}
        t0 = time.perf_counter()
        result = K.evaluate(docs, fields_v5, found, tables, rule_set=rule_set)
        extra_args = policy_inputs(args.policy, result, readings_file.get('firs', {}).get(key, {}))
        if extra_args:
            result = K.evaluate(docs, fields_v5, found, tables, rule_set=rule_set, **extra_args)
        ms = (time.perf_counter() - t0) * 1000
        gold = GOLD['documents'][key]
        # T1 situation: rules, and (if given) the model alone and rules with the model filling unknown facts
        readers = {'rules': (feat, {f: result['situation'][f]['value'] for f in K.GOLD_FEATURES})}
        if key in model_sit:
            readers['model'] = (feat_model['model'], model_sit[key])
            readers['hybrid'] = (feat_model['hybrid'], {f: result['situation'][f]['value']
                                                        if result['situation'][f]['value'] is not None
                                                        else model_sit[key].get(f) for f in K.GOLD_FEATURES})
        for reader, (table, values) in readers.items():
          for f in K.GOLD_FEATURES:
            g, p = gold[f], values.get(f)
            if g is None:
                continue
            for s in ('all', split):
                c = table[s][f]
                c['n'] += 1
                if p is None:
                    c['abstain'] += 1
                    c['fn' if g else 'tn_abstain'] += 1
                elif p and g:
                    c['tp'] += 1
                elif p and not g:
                    c['fp'] += 1
                elif not p and g:
                    c['fn'] += 1
                else:
                    c['tn'] += 1
        cover['decided'] += sum(1 for f in K.GOLD_FEATURES if result['situation'][f]['value'] is not None)
        cover['total'] += len(K.GOLD_FEATURES)
        # T2 checklist
        gprofile, gsections = gold_profile(key, fields, ref_tables)
        gsit = {f: {'value': gold[f], 'why': ''} for f in K.GOLD_FEATURES}
        for f, v in gsit.items():
            if v['value'] is None:  # undecidable from the text: the reference does not require the step either way
                v['value'] = None
        extra = {'delay_days': K._delay_days(fields)}
        ref = {i for i, v in K.applicable_ids(gsit, gprofile, extra, rule_set).items() if v is True} - EXCLUDED
        ref_possible = {i for i, v in K.applicable_ids(gsit, gprofile, extra, rule_set).items() if v is None}
        v5 = {i['id'] for i in result['items'] if i['status'] != 'possible'} - EXCLUDED
        v5_possible = {i['id'] for i in result['items'] if i['status'] == 'possible'}
        resolved = B.resolve_sections(fields.get('sections', []), tables,
                                      (((fields.get('occurred') or {}).get('value') or {}).get('dates') or [None])[0])
        v4, unmapped, v4_lines = v4_ids(fields, resolved)
        systems = {'v4': v4, 'v5': v5}
        if model_sit.get(key):
            answers = {f: v for f, v in model_sit[key].items() if result['situation'][f]['value'] is None}
            merged = K.evaluate(docs, fields_v5, found, tables, answers=answers, rule_set=rule_set)
            systems['v5_model'] = {i['id'] for i in merged['items'] if i['status'] != 'possible'} - EXCLUDED
        doc_counts = {}
        for sysname, pred in systems.items():
            scored_ref = ref
            pred = pred - ref_possible  # steps the reference cannot decide are not scored
            doc_counts[sysname] = [len(pred & scored_ref), len(pred - scored_ref), len(scored_ref - pred)]
            for s in ('all', split):
                c = items[sysname][s]
                c['tp'] += len(pred & scored_ref)
                c['fp'] += len(pred - scored_ref)
                c['fn'] += len(scored_ref - pred)
                law = {i['id'] for i in rule_set['items'] if i['level'] == 'law'}
                c['law_tp'] += len(pred & scored_ref & law)
                c['law_fn'] += len((scored_ref - pred) & law)
                # case-specific required steps: not universal (when: true, or every civilian complaint) and not leads
                specific = {i['id'] for i in rule_set['items'] if i['when'] not in (True, 'civilian_complainant')
                            and i['level'] != 'lead'}
                c['cs_tp'] += len(pred & scored_ref & specific)
                c['cs_fp'] += len((pred - scored_ref) & specific)
                c['cs_fn'] += len((scored_ref - pred) & specific)
            if sysname in per_item:
                for i in pred | scored_ref:
                    per_item[sysname][i]['tp' if i in pred and i in scored_ref else 'fp' if i in pred else 'fn'] += 1
        # arrest suggested where notice is the default (offence <= 7 years, accused not caught)
        if 'ARREST_SAFEGUARDS' in v4 and 'ARREST_SAFEGUARDS' not in ref and 'NOTICE_35_3' in ref:
            legal['v4_arrest_where_notice'] += 1
        if 'ARREST_SAFEGUARDS' in v5 and 'ARREST_SAFEGUARDS' not in ref and 'NOTICE_35_3' in ref:
            legal['v5_arrest_where_notice'] += 1
        burden['v4_lines'].append(len(v4_lines))
        burden['v4_unmapped'].append(len(unmapped))
        burden['v5_steps'].append(len([i for i in result['items'] if i['status'] in ('open', 'done')]))
        burden['v5_possible'].append(len(v5_possible))
        burden['v5_immediate_open'].append(result['summary']['immediate_open'])
        burden['v5_questions'].append(len(result['questions']))
        burden['ms'].append(ms)
        # T6 officer effort: actions the officer needs to bring the list to the reference (answer a question,
        # dismiss a wrong step, add a missed one, mark a done step the app did not see, reopen a wrongly done one)
        done_gold_set = set(GOLD_DONE['firs'].get(key, []))
        done_pred_set = {i['id'] for i in result['items'] if i['status'] == 'done'}
        for sysname in systems:
            tp_, fp_, fn_ = doc_counts[sysname]
            if sysname == 'v4':
                asked, missed_done, false_done = 0, len(done_gold_set), 0  # v4 never reads completion
            elif sysname == 'v5_model':
                asked = len(merged['questions'])
                mdone = {i['id'] for i in merged['items'] if i['status'] == 'done'}
                missed_done, false_done = len(done_gold_set - mdone), len(mdone - done_gold_set)
            else:
                asked = len(result['questions'])
                missed_done, false_done = len(done_gold_set - done_pred_set), len(done_pred_set - done_gold_set)
            actions = asked + fp_ + fn_ + missed_done + false_done
            effort[sysname]['actions'].append(actions)
            effort[sysname]['questions'].append(asked)
            effort[sysname]['corrections'].append(fp_ + fn_ + missed_done + false_done)
            effort[sysname]['zero_touch'].append(1 if actions == 0 else 0)
            effort[sysname]['automated_share'].append(
                (tp_ + len(done_gold_set) - missed_done) / max(1, tp_ + fn_ + len(done_gold_set) + asked + fp_ + false_done))
        # T4 completion on FIRs
        predicted_done = {i['id'] for i in result['items'] if i['status'] == 'done'}
        gold_done = set(GOLD_DONE['firs'].get(key, []))
        done_counts['tp'] += len(predicted_done & gold_done)
        done_counts['fp'] += len(predicted_done - gold_done)
        done_counts['fn'] += len(gold_done - predicted_done)
        per_doc[key] = {'split': split, 'sections_from': how, 'counts': doc_counts, 'reference': sorted(ref), 'v5': sorted(v5),
                        'v5_possible': sorted(v5_possible), 'v4': sorted(v4), 'v4_unmapped': unmapped,
                        'done_predicted': sorted(predicted_done), 'done_gold': sorted(gold_done),
                        'questions': [q['feature'] for q in result['questions']],
                        'situation_errors': {f: [gold[f], result['situation'][f]['value']] for f in K.GOLD_FEATURES
                                             if gold[f] is not None and gold[f] != result['situation'][f]['value']}}

    # T3 chargesheets
    cs = chargesheets(args, tables, rule_set, readings_file)
    report = {
        'label': args.label, 'ablation': args.ablation, 'policy': args.policy,
        'reader': {k: readings_file.get(k) for k in ('model', 'embed', 'reader', 'stats')} if readings_file else None, 'rules_version': rule_set['version'], 'engine': K.VERSION, 'documents': len(texts),
        'sections_from': dict(sections_found),
        'T1_situation': {s: summarise_features(feat[s]) for s in ('all', 'dev', 'test')},
        'T1_coverage_decided': cover['decided'] / cover['total'],
        'T1_model': {name: {s: summarise_features(by[s]) for s in ('all', 'dev', 'test')} for name, by in feat_model.items()
                     if by['all']} if model_sit else {},
        'model_stats': model_file.get('stats', {}), 'model_name': model_file.get('model'),
        'T2_checklist': {sysname: {s: {**prf(c['tp'], c['fp'], c['fn']),
                                       'law_recall': c['law_tp'] / (c['law_tp'] + c['law_fn']) if c['law_tp'] + c['law_fn'] else None,
                                       'case_specific': prf(c['cs_tp'], c['cs_fp'], c['cs_fn'])}
                                   for s, c in by.items() if c} for sysname, by in items.items()},
        'T2_per_item': {sysname: {i: dict(c) for i, c in sorted(by.items())} for sysname, by in per_item.items()},
        'T2_legal_flags': dict(legal),
        'T3_chargesheets': cs,
        'T6_officer_effort': {sysname: {k: statistics.mean(v) for k, v in by.items()} for sysname, by in effort.items()},
        'T4_completion_firs': prf(done_counts['tp'], done_counts['fp'], done_counts['fn']),
        'T2_bootstrap': bootstrap(per_doc),
        'T5_burden': {k: {'mean': statistics.mean(v), 'median': statistics.median(v), 'max': max(v)} for k, v in burden.items()},
        'per_document': per_doc,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(round_all(report), indent=1, ensure_ascii=False), encoding='utf-8')
    print_summary(report)


def bootstrap(per_doc, rounds=2000, seed=11):
    """95% intervals for micro F1 of v4 and v5 and their difference, resampling documents with replacement."""
    import random
    rng = random.Random(seed)
    keys = sorted(per_doc)
    def f1(sample, name):
        tp = sum(per_doc[k]['counts'][name][0] for k in sample)
        fp = sum(per_doc[k]['counts'][name][1] for k in sample)
        fn = sum(per_doc[k]['counts'][name][2] for k in sample)
        return 2 * tp / (2 * tp + fp + fn) if tp else 0.0
    draws = {'v4': [], 'v5': [], 'diff': []}
    for _ in range(rounds):
        sample = [rng.choice(keys) for _ in keys]
        a, b = f1(sample, 'v4'), f1(sample, 'v5')
        draws['v4'].append(a)
        draws['v5'].append(b)
        draws['diff'].append(b - a)
    interval = lambda xs: [sorted(xs)[int(0.025 * rounds)], sorted(xs)[int(0.975 * rounds) - 1]]
    return {name: {'mean': statistics.mean(xs), 'ci95': interval(xs)} for name, xs in draws.items()}


def summarise_features(by_feature):
    rows, total = {}, Counter()
    for f, c in by_feature.items():
        rows[f] = {**prf(c['tp'], c['fp'], c['fn']), 'n': c['n'], 'abstain': c['abstain'],
                   'accuracy': (c['tp'] + c['tn']) / c['n'] if c['n'] else None}
        total.update(c)
    return {'micro': {**prf(total['tp'], total['fp'], total['fn']), 'n': total['n'], 'abstain': total['abstain'],
                      'accuracy': (total['tp'] + total['tn']) / total['n'] if total['n'] else None},
            'macro_f1': statistics.mean([r['f1'] for r in rows.values() if r['f1'] is not None] or [0]),
            'per_feature': rows}


def charge_paragraph(text):
    """The charge paragraph of a chargesheet: the sections line and the 'તે એવી રીતે કે' narrative, without the
    witness list or notes (they record what was done later)."""
    flat = regex.sub(r'\s+', ' ', text)
    start = regex.search(r'તે\s*એવી\s*રીતે', flat)
    if not start:
        return flat[:2000]
    window = flat[max(0, start.start() - 220):start.start()]
    cite = list(regex.finditer(r'(?:બી\.?\s*એન\.?\s*એસ|એમ\.?\s*વી|M\.?\s*V|ગુન્હો)', window))
    head = window[cite[0].start():] if cite else ''
    end = regex.search(r'Despatched|ટીપ', flat[start.start():])
    return head + ' ' + flat[start.start(): start.start() + (end.start() if end else 2500)]


def chargesheets(args, tables, rule_set, readings_file=None):
    readings_file = readings_file or {}
    rows, recall, extra_levels = {}, Counter(), Counter()
    done_c = Counter()
    for entry in GOLD_CS['chargesheets']:
        path = Path(args.texts) / entry['file']
        if not path.exists():
            continue
        text = path.read_text(encoding='utf-8')
        charge = charge_paragraph(text)
        fields = {}
        found, _ = K.all_sections(fields, charge)
        start_docs = [{'id': entry['id'], 'name': 'charge', 'kind': 'complaint', 'text': charge}]
        reading = readings_file.get('chargesheets', {}).get(entry['id'], {})
        start = K.evaluate(start_docs, {'sections': found}, found, tables, rule_set=rule_set)
        extra_args = policy_inputs(args.policy, start, {'facts': reading.get('facts', {})})
        if extra_args:
            start = K.evaluate(start_docs, {'sections': found}, found, tables, rule_set=rule_set, **extra_args)
        proposed = {i['id'] for i in start['items']} - EXCLUDED
        definite = {i['id'] for i in start['items'] if i['status'] != 'possible'} - EXCLUDED
        taken = set(entry['actions']) - EXCLUDED
        recall['taken'] += len(taken)
        recall['proposed'] += len(taken & definite)
        recall['proposed_or_possible'] += len(taken & proposed)
        for i in start['items']:
            if i['id'] not in taken and i['id'] not in EXCLUDED and i['status'] != 'possible':
                extra_levels[i['level']] += 1
        # v4 on the same paragraph
        v4fields = {'sections': found}
        resolved = B.resolve_sections(found, tables, None)
        v4, _, _ = v4_ids(v4fields, resolved)
        recall['v4_proposed'] += len(taken & v4)
        # completion: the whole chargesheet records what was done
        full_docs = [{'id': entry['id'], 'name': 'chargesheet', 'kind': 'statement', 'text': text}]
        full = K.evaluate(full_docs, {'sections': found}, found, tables, rule_set=rule_set)
        extra_args = policy_inputs(args.policy, full, {'done': reading.get('done', {})})
        if extra_args:
            full = K.evaluate(full_docs, {'sections': found}, found, tables, rule_set=rule_set, **extra_args)
        predicted = {i['id'] for i in full['items'] if i['status'] == 'done'} - EXCLUDED
        done_c['tp'] += len(predicted & taken)
        done_c['fp'] += len(predicted - taken)
        done_c['fn'] += len(taken - predicted)
        rows[entry['id']] = {'sections': [s['label'] for s in found], 'taken': sorted(taken),
                             'v5_proposed': sorted(definite), 'v5_possible': sorted(proposed - definite),
                             'v4_proposed': sorted(v4), 'missed_by_v5': sorted(taken - proposed),
                             'missed_by_v4': sorted(taken - v4), 'done_detected': sorted(predicted)}
    return {'recall_v5': recall['proposed'] / recall['taken'] if recall['taken'] else None,
            'recall_v5_with_possible': recall['proposed_or_possible'] / recall['taken'] if recall['taken'] else None,
            'recall_v4': recall['v4_proposed'] / recall['taken'] if recall['taken'] else None,
            'actions_taken': recall['taken'], 'v5_extra_steps_by_level': dict(extra_levels),
            'completion_detection': prf(done_c['tp'], done_c['fp'], done_c['fn']), 'per_chargesheet': rows}


def print_summary(r):
    fmt = lambda x: '-' if x is None else f'{x:.3f}'
    print(f"documents {r['documents']}  sections from {r['sections_from']}")
    for s in ('all', 'dev', 'test'):
        m = r['T1_situation'][s]['micro']
        print(f"T1 situation [{s}] P {fmt(m['precision'])} R {fmt(m['recall'])} F1 {fmt(m['f1'])} acc {fmt(m['accuracy'])} "
              f"abstain {m['abstain']}/{m['n']} macroF1 {fmt(r['T1_situation'][s]['macro_f1'])}")
    for name, by in r.get('T1_model', {}).items():
        for s in ('all', 'test'):
            m = by[s]['micro']
            print(f"T1 {name:6} [{s}] P {fmt(m['precision'])} R {fmt(m['recall'])} F1 {fmt(m['f1'])} acc {fmt(m['accuracy'])} abstain {m['abstain']}/{m['n']}")
    for sysname, by in r['T2_checklist'].items():
        for s, m in by.items():
            cs = m['case_specific']
            print(f"T2 {sysname:8} [{s}] P {fmt(m['precision'])} R {fmt(m['recall'])} F1 {fmt(m['f1'])} law-recall {fmt(m['law_recall'])}"
                  f" | case-specific P {fmt(cs['precision'])} R {fmt(cs['recall'])} F1 {fmt(cs['f1'])}")
    print('T2 legal flags', r['T2_legal_flags'])
    print('T2 bootstrap', {k: [round(v['mean'], 3), [round(x, 3) for x in v['ci95']]] for k, v in r['T2_bootstrap'].items()})
    cs = r['T3_chargesheets']
    print(f"T3 chargesheets: actions {cs['actions_taken']} recall v4 {fmt(cs['recall_v4'])} v5 {fmt(cs['recall_v5'])} "
          f"v5+possible {fmt(cs['recall_v5_with_possible'])}; completion {fmt(cs['completion_detection']['precision'])}/"
          f"{fmt(cs['completion_detection']['recall'])}")
    c = r['T4_completion_firs']
    print(f"T4 completion on FIRs P {fmt(c['precision'])} R {fmt(c['recall'])} (tp {c['tp']} fp {c['fp']} fn {c['fn']})")
    print('T5', {k: round(v['mean'], 2) for k, v in r['T5_burden'].items()})
    print('T6', {n: {k: round(v, 3) for k, v in by.items()} for n, by in r['T6_officer_effort'].items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--texts', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--label', default='v5')
    parser.add_argument('--model-situation')
    parser.add_argument('--ablation', choices=['none', 'header_only', 'schedule_only'], default='none')
    parser.add_argument('--readings', help='the private readings file from read_cases.py (stays outside the repo)')
    parser.add_argument('--policy', choices=POLICIES, default='rules')
    parser.add_argument('--trust', default=str(HERE.parents[1] / 'spandan' / 'reader_trust.json'))
    run(parser.parse_args())
