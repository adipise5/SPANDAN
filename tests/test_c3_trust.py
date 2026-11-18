"""Focused unit tests for the FIR draft, section relevance, investigation plan, report and Q&A trust fixes.

Pure functions only: no server, no models, no case data."""

import unittest
from datetime import date

from pydantic import ValidationError

from spandan.chargesheet import changed_dependencies, report_html
from spandan.component3 import (DRAFT_SCHEMA, accepted_facts, draft, effective_fields, occurrence_interval,
                                police_receipt, section_relevance, untrusted_fields)
from spandan.component3_api import RegistrationSupplement, imported_form
from spandan.investigation import PLAN_SCHEMA, normalize_plan, plan_steps
from spandan.quality import answer_question, closest_quote, timeline_routes

UPLOAD_TIME = '2026-10-09T09:00:00+00:00'


def fact(kind='event', value='I saw a red car.', source='complaint', document_id='d1', passage_id='p1', status='accepted'):
    return {'kind': kind, 'value': value, 'source': source, 'document_id': document_id,
            'passage_id': passage_id, 'status': status}


def claim(identifier='c1', quote='I saw a red car.', passage_id='p1'):
    return {'id': identifier, 'quote': quote, 'reporter': 'Complainant', 'handoff': True, 'status': 'verified',
            'polarity': 'affirmed', 'evidentiality': 'direct', 'certainty': 'certain', 'kind': 'event',
            'document_id': 'd1', 'passage_id': passage_id}


def event(identifier='e1', claim_id='c1', start='2026-10-05T20:00:00+05:30', end='2026-10-06T01:00:00+05:30'):
    return {'id': identifier, 'claim_id': claim_id, 'polarity': 'affirmed', 'unordered': False, 'place': None,
            'time': {'start': start, 'end': end}, 'description': 'seen'}


def graph(claims=None, events=None):
    return {'claims': claims if claims is not None else [claim()], 'events': events if events is not None else [event()],
            'order_links': [], 'case': {'received_at': UPLOAD_TIME}, 'version': 'v', 'pending': [], 'issues': []}


def fir_row(identifier, order, filled_from, required=True):
    return {'id': identifier, 'order': order, 'field': identifier, 'filled_from': filled_from,
            'required': required, 'if_missing': 'Ask for ' + identifier}


def analysis(incident=None):
    return {'law_gate': {'status': 'in_scope', 'offence_date': '2026-10-05', 'date_basis': 'checked_timeline'},
            'fir_fields': [fir_row('FIR:FIELD:4', 4, 'offence_date'), fir_row('FIR:FIELD:5', 5, 'received_at'),
                           fir_row('FIR:FIELD:10', 10, 'narrative')],
            'drafting_rules': [], 'incident': incident}


def brief(reported=None, occurred=None):
    fields = {}
    if reported:
        fields['reported'] = {'value': reported, 'quote': 'ગુ.જા.તા.ટા. 05/10/2026'}
    if occurred:
        fields['occurred'] = {'value': occurred, 'quote': 'ગુ.બ.તા.ટા.'}
    return {'fields': fields}


def by_id(result):
    return {row['rule']['id']: row for row in result['fields']}


class PoliceReceiptTests(unittest.TestCase):
    def test_receipt_comes_from_the_report_field_not_the_upload_time(self):
        result = draft(graph(), analysis(), [], {})
        self.assertIsNone(by_id(result)['FIR:FIELD:5']['value'])
        self.assertIn('Ask for FIR:FIELD:5', result['missing'])
        self.assertNotIn(UPLOAD_TIME, str(by_id(result)['FIR:FIELD:5']))

    def test_receipt_field_on_the_form_fills_the_field_with_its_source(self):
        form = brief(reported={'dates': ['2026-10-05'], 'times': ['21:30']})
        row = by_id(draft(graph(), analysis(), [], {}, brief=form))['FIR:FIELD:5']
        self.assertEqual(row['value'], '2026-10-05 21:30')
        self.assertEqual(row['source']['basis'], 'police_receipt_field')

    def test_form_without_a_report_date_gives_no_receipt(self):
        self.assertIsNone(police_receipt(brief(reported={'dates': [], 'times': ['21:30']})))
        self.assertIsNone(police_receipt(brief(occurred={'dates': ['2026-10-05'], 'times': []})))

    def test_only_an_accepted_receipt_fact_counts(self):
        proposed = fact('police_receipt', '2026-10-05 22:00', status='proposed')
        self.assertIsNone(police_receipt(None, [proposed]))
        accepted = fact('police_receipt', '2026-10-05 22:00')
        self.assertEqual(police_receipt(None, [proposed, accepted])['value'], '2026-10-05 22:00')

    def test_officer_entry_is_labelled_when_the_form_has_no_receipt(self):
        row = by_id(draft(graph(), analysis(), [], {'FIR:FIELD:5': '2026-10-05 23:00'}))['FIR:FIELD:5']
        self.assertEqual((row['value'], row['basis']), ('2026-10-05 23:00', 'officer'))


class OccurrenceIntervalTests(unittest.TestCase):
    def test_timeline_interval_is_kept_not_collapsed_to_a_date(self):
        result = draft(graph(), analysis(), [], {})
        row = by_id(result)['FIR:FIELD:4']
        self.assertEqual(row['value'], '2026-10-05 20:00:00+05:30 to 2026-10-06 01:00:00+05:30')
        self.assertEqual((result['occurrence']['start'], result['occurrence']['end']),
                         ('2026-10-05T20:00:00+05:30', '2026-10-06T01:00:00+05:30'))

    def test_interval_spans_all_selected_events_across_offsets(self):
        events = [event('e1', 'c1', '2026-10-05T20:00:00+05:30', '2026-10-05T21:00:00+05:30'),
                  event('e2', 'c2', '2026-10-05T16:00:00+00:00', '2026-10-05T18:00:00+00:00')]
        claims = {'c1': claim('c1'), 'c2': claim('c2')}
        result = occurrence_interval(graph([claims['c1'], claims['c2']], events), claims,
                                     {'offence_date': '2026-10-05'})
        self.assertEqual(result['start'], '2026-10-05T20:00:00+05:30')
        self.assertEqual(result['end'], '2026-10-05T18:00:00+00:00')

    def test_form_interval_is_used_only_without_an_incident_scope(self):
        occurred = {'dates': ['2026-10-04', '2026-10-05'], 'times': ['22:00', '06:00']}
        data = graph(events=[])
        gate = {'offence_date': '2026-10-05', 'date_basis': 'officer_confirmed'}
        unscoped = occurrence_interval(data, {'c1': claim()}, gate, brief(occurred=occurred))
        self.assertEqual((unscoped['start'], unscoped['end'], unscoped['basis']),
                         ('2026-10-04 22:00', '2026-10-05 06:00', 'case_brief'))
        scoped = occurrence_interval(data, {'c1': claim()}, gate, brief(occurred=occurred), scoped=True)
        self.assertEqual((scoped['start'], scoped['end'], scoped['basis']),
                         ('2026-10-05', '2026-10-05', 'officer_confirmed'))


class AcceptedFactNarrativeTests(unittest.TestCase):
    def test_incomplete_or_unaccepted_facts_are_dropped(self):
        facts = [fact(), fact(status='proposed'), fact(value='x', source=''), fact(value='y', passage_id=None),
                 fact()]
        self.assertEqual([f['value'] for f in accepted_facts(facts)], ['I saw a red car.'])

    def test_narrative_uses_accepted_facts_only(self):
        facts = [fact(), fact(value='I also saw a blue van.', passage_id='p2', status='proposed')]
        result = draft(graph(), analysis(), [], {}, facts=facts)
        self.assertEqual([row['quote'] for row in result['narrative']], ['I saw a red car.'])
        self.assertEqual(result['narrative'][0]['claim_ids'], ['c1'])
        self.assertEqual(result['narrative_basis'], 'accepted_facts')
        self.assertEqual(result['draft_schema'], DRAFT_SCHEMA)

    def test_fact_with_no_matching_claim_is_kept_but_unlinked_outside_an_incident(self):
        facts = [fact(), fact(value='A guard saw it.', passage_id='p9')]
        rows = draft(graph(), analysis(), [], {}, facts=facts)['narrative']
        self.assertEqual([row['claim_ids'] for row in rows], [['c1'], []])

    def test_incident_scope_drops_facts_it_cannot_link(self):
        incident = {'claim_ids': ['c1'], 'anchor_event': 'e1'}
        facts = [fact(), fact(value='A guard saw it.', passage_id='p9')]
        rows = draft(graph(), analysis(incident), [], {}, facts=facts)['narrative']
        self.assertEqual([row['quote'] for row in rows], ['I saw a red car.'])

    def test_no_accepted_fact_means_no_new_narrative(self):
        with self.assertRaises(ValueError):
            draft(graph(), analysis(), [], {}, facts=[fact(status='proposed')])

    def test_without_the_evidence_module_cleared_claims_still_build_the_narrative(self):
        result = draft(graph(), analysis(), [], {})
        self.assertEqual(result['narrative'][0]['quote'], 'I saw a red car.')
        self.assertEqual(result['narrative_basis'], 'cleared_claims')


class FrozenRegistrationTests(unittest.TestCase):
    LEGACY = {'fields': [
        {'rule': {'id': 'FIR:FIELD:5', 'filled_from': 'received_at'}, 'basis': 'received_at', 'value': UPLOAD_TIME},
        {'rule': {'id': 'FIR:FIELD:4', 'filled_from': 'offence_date'}, 'basis': 'offence_date', 'value': '2026-10-05'},
        {'rule': {'id': 'FIR:FIELD:1', 'filled_from': 'officer'}, 'basis': 'officer', 'value': 'Rampur PS'}]}

    def test_legacy_receipt_and_collapsed_date_are_untrusted(self):
        self.assertEqual(set(untrusted_fields(self.LEGACY)), {'FIR:FIELD:5', 'FIR:FIELD:4'})
        self.assertEqual(untrusted_fields({**self.LEGACY, 'draft_schema': DRAFT_SCHEMA}), {})

    def test_effective_fields_drop_untrusted_values_and_never_edit_the_registration(self):
        snapshot = repr(self.LEGACY)
        values = effective_fields(self.LEGACY)
        self.assertEqual(set(values), {'FIR:FIELD:1'})
        self.assertEqual(repr(self.LEGACY), snapshot)

    def test_supplement_overlays_a_value_with_its_source(self):
        supplement = {'id': 's1', 'corrections': {'FIR:FIELD:1': {'value': 'Rampur Town PS', 'source': 'station diary'},
                                                  'FIR:FIELD:5': {'value': '2026-10-05 21:30', 'source': 'GD entry 12'}}}
        values = effective_fields(self.LEGACY, [supplement])
        self.assertEqual(values['FIR:FIELD:1']['value'], 'Rampur Town PS')
        self.assertEqual(values['FIR:FIELD:5']['basis'], 'supplement')
        self.assertEqual(values['FIR:FIELD:5']['source'], 'GD entry 12')

    def test_supplement_request_needs_sourced_corrections_only_for_a_supplement(self):
        change = {'value': 'x', 'source': 'diary'}
        RegistrationSupplement(officer='o', kind='supplement', detail='d', corrections={'FIR:FIELD:1': change})
        RegistrationSupplement(officer='o', kind='discrepancy', detail='d')
        with self.assertRaises(ValidationError):
            RegistrationSupplement(officer='o', kind='supplement', detail='d')
        with self.assertRaises(ValidationError):
            RegistrationSupplement(officer='o', kind='discrepancy', detail='d', corrections={'FIR:FIELD:1': change})
        with self.assertRaises(ValidationError):
            RegistrationSupplement(officer='o', kind='supplement', detail='d',
                                   corrections={'FIR:FIELD:1': {'value': 'x', 'source': ''}})


class ImportedRegistrationTests(unittest.TestCase):
    FORM = {'kind': 'fir', 'sections': [{'act': 'BNS', 'section': '303', 'label': 'BNS 303(2)'}],
            'fields': {'crime_number': {'value': '111999992500001/2025', 'quote': 'ગુ.ર.નં.111999992500001/2025'},
                       'police_station': {'value': 'રામપુર'},
                       'reported': {'value': {'dates': ['2025-03-02'], 'times': ['10:15']}, 'quote': 'q'}}}

    def test_declared_registered_fir_is_an_imported_registration(self):
        form = imported_form(self.FORM, 'registered_fir')
        self.assertEqual(form['crime_number'], '111999992500001/2025')
        self.assertEqual(form['police_receipt']['date'], '2025-03-02')

    def test_a_draft_or_undeclared_form_is_not_an_imported_registration(self):
        self.assertIsNone(imported_form(self.FORM, 'uncertain'))
        self.assertIsNone(imported_form(self.FORM))
        self.assertIsNone(imported_form({**self.FORM, 'kind': 'complaint'}, 'registered_fir'))
        self.assertIsNone(imported_form({'kind': 'fir', 'fields': {}}, 'registered_fir'))


class SectionRelevanceTests(unittest.TestCase):
    def test_cited_supported_and_weak_trace_are_separate(self):
        findings = [
            {'provision': {'id': 'BNS:303(2)'}, 'outcome': 'withheld', 'reason': 'not enough'},
            {'provision': {'id': 'BNS:115(2)'}, 'outcome': 'possible', 'reason': 'ok'},
            {'provision': {'id': 'BNS:351(2)'}, 'outcome': 'question_to_resolve', 'reason': 'ask'},
        ]
        groups = section_relevance(findings, {'BNS:303(2)': 'officer'}, {'BNS:351(2)': 0.5, 'BNS:115(2)': 1.0},
                                   ['BNS:115(2)', 'BNS:351(2)'])
        self.assertEqual([row['provision'] for row in groups['cited']], ['BNS:303(2)'])
        self.assertEqual(groups['cited'][0]['cited_by'], 'officer')
        self.assertFalse(groups['cited'][0]['supported'])
        self.assertEqual([row['provision'] for row in groups['supported']], ['BNS:115(2)'])
        weak = groups['weak_trace'][0]
        self.assertEqual((weak['provision'], weak['retrieval_score'], weak['retrieval_rank']), ('BNS:351(2)', 0.5, 2))
        self.assertEqual([f['relevance'] for f in findings], ['cited', 'supported', 'weak_trace'])


def rule(identifier, step, trigger=('always', True), legal_basis=None, mandatory=False):
    return {'id': identifier, 'step': step, 'applies_to': [], 'trigger': {'type': trigger[0], 'value': trigger[1]},
            'mandatory': mandatory, 'legal_basis': legal_basis, 'responsible_rank': None, 'deadline': None,
            'sources': [{'source_id': 'SRC-1', 'locator': 's 1'}], 'status': 'draft', 'authority_tier': 1,
            'effective_from': date(2024, 7, 1), 'effective_to': None, 'proof_of_completion': [],
            'investigation': {'jurisdiction': None, 'requires_confirmation': False, 'due_days_after_registration': 7,
                              'prerequisites': [], 'fields': [], 'attachment_kinds': [], 'instructions': 'Do it.'}}


ELEMENTS = [
    {'status': 'missing', 'rule': {'id': 'EL:1', 'element': 'Property taken', 'question_if_missing': 'What was taken?',
                                   'sources': [], 'status': 'draft', 'authority_tier': 1}},
    {'status': 'reported', 'rule': {'id': 'EL:2', 'element': 'Dishonest intention', 'sources': [],
                                    'status': 'draft', 'authority_tier': 1}},
]
REGISTRATION = {'id': 'r1', 'registered_at': '2026-10-06T10:00:00+05:30', 'frozen_draft': {
    'run_id': 'a1', 'sections': [{'provision': {'id': 'BNS:303(2)'}, 'schedule': {'max_years': 3}}],
    'section_evidence': [{'provision': {'id': 'BNS:303(2)'}, 'elements': ELEMENTS}]}}
RULES = [rule('P:GENERAL', 'Visit the scene'), rule('P:ARREST', 'Inform the arrested person of the grounds',
                                                    legal_basis='BNSS:47')]


class InvestigationPlanTests(unittest.TestCase):
    def steps(self, **options):
        return {s['rule']['id']: s for s in plan_steps(RULES, REGISTRATION, None, **options)}

    def test_every_task_carries_origin_trigger_authority_and_draft_status(self):
        step = self.steps()['P:GENERAL']
        self.assertEqual(step['origin'], 'kb_task')
        self.assertEqual(step['trigger']['description'], 'Applies to every registered case')
        self.assertEqual(step['source_authority']['sources'], ['SRC-1 · s 1'])
        self.assertEqual((step['draft_status'], step['applicability']), ('draft', 'applies'))
        self.assertEqual(step['provenance']['rule_id'], 'P:GENERAL')
        self.assertNotIn('General registered-case step', step['reason'])

    def test_arrest_task_is_conditional_without_arrest_evidence(self):
        step = self.steps()['P:ARREST']
        self.assertEqual(step['applicability'], 'needs_confirmation')
        self.assertIsNone(step['due'])
        self.assertEqual(step['trigger']['conditional_on'], 'arrest_evidence')
        evidenced = self.steps(arrest_evidenced=True)['P:ARREST']
        self.assertEqual(evidenced['applicability'], 'applies')
        self.assertIsNotNone(evidenced['due'])

    def test_unsupported_checklist_elements_become_sourced_gap_tasks(self):
        gaps = [s for s in self.steps().values() if s['origin'] == 'element_gap']
        self.assertEqual(len(gaps), 1)
        gap = gaps[0]
        self.assertEqual(gap['rule']['step'], 'Establish: Property taken')
        self.assertEqual(gap['rule']['investigation']['instructions'], 'What was taken?')
        self.assertEqual((gap['applicability'], gap['rule']['mandatory']), ('applies', False))
        self.assertEqual(gap['provenance']['element'], 'EL:1')
        self.assertEqual(gap['draft_status'], 'draft')

    def test_leads_come_from_accepted_facts_and_stay_discretionary(self):
        facts = [fact('vehicle', 'GJ01AB1234'), fact('vehicle', 'GJ01ZZ9999', status='proposed'),
                 fact('mobile', '9876543210'), fact('event', 'saw a car')]
        leads = [s for s in self.steps(facts=facts).values() if s['origin'] == 'lead']
        self.assertEqual(sorted(s['rule']['step'] for s in leads), [
            'Obtain subscriber details and call records for 9876543210',
            'Trace vehicle GJ01AB1234 through registration, toll and camera records'])
        for lead in leads:
            self.assertTrue(lead['discretionary'])
            self.assertEqual((lead['applicability'], lead['rule']['mandatory'], lead['draft_status']),
                             ('needs_confirmation', False, 'discretionary'))
            self.assertEqual(lead['provenance']['fact']['status'], 'accepted')

    def test_step_ids_are_stable_hashes_and_unique(self):
        ids = [s['id'] for s in plan_steps(RULES, REGISTRATION, None, facts=[fact('vehicle', 'GJ01AB1234')])]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(len(i) == 24 for i in ids))


class LegacyPlanTests(unittest.TestCase):
    def legacy(self):
        return {'id': 'p1', 'registration_id': 'r1', 'steps': [
            {'id': 's1', 'rule': rule('P:ARREST', 'Arrest', legal_basis='BNSS:47'), 'applicability': 'applies',
             'due': '2026-10-13T10:00:00+05:30', 'reason': 'General registered-case step'},
            {'id': 's2', 'rule': rule('P:GENERAL', 'Visit the scene'), 'applicability': 'applies', 'due': None,
             'reason': 'General registered-case step'}]}

    def test_legacy_steps_gain_origin_trigger_authority_and_status(self):
        plan = normalize_plan(self.legacy())
        self.assertTrue(plan['legacy'])
        general = plan['steps'][1]
        self.assertEqual((general['origin'], general['draft_status']), ('kb_task', 'draft'))
        self.assertEqual(general['trigger']['description'], 'Applies to every registered case')
        self.assertEqual(general['source_authority']['sources'], ['SRC-1 · s 1'])

    def test_unworked_legacy_arrest_task_becomes_conditional(self):
        arrest = normalize_plan(self.legacy())['steps'][0]
        self.assertEqual((arrest['applicability'], arrest['due']), ('needs_confirmation', None))
        self.assertEqual(arrest['trigger']['conditional_on'], 'arrest_evidence')

    def test_legacy_arrest_task_with_recorded_work_is_left_alone(self):
        arrest = normalize_plan(self.legacy(), worked={'s1'})['steps'][0]
        self.assertEqual(arrest['applicability'], 'applies')
        self.assertEqual(arrest['due'], '2026-10-13T10:00:00+05:30')

    def test_current_plans_are_not_reinterpreted(self):
        plan = self.legacy()
        plan['plan_schema'] = PLAN_SCHEMA
        self.assertFalse(normalize_plan(plan)['legacy'])
        self.assertEqual(plan['steps'][0]['applicability'], 'applies')


class ChangedDependencyTests(unittest.TestCase):
    STATE = {
        'updates': [{'id': 'abcdef123456', 'kind': 'statement', 'impact': {
            'section_changes': [{'section': 'BNS:303(2)', 'before': 'possible', 'after': 'withheld',
                                 'elements': [{'id': 'EL:1', 'before': 'reported', 'after': None}],
                                 'schedule_changes': [{'field': 'max_years', 'before': 3, 'after': 5}],
                                 'exception_changes': []}],
            'affected_steps': [{'id': 's', 'label': 'Seize phone', 'reason': 'Update recorded on this step'}],
            'suggested_steps': []}}],
        'steps': [
            {'id': 'a', 'rule': {'step': 'Seize phone'}, 'latest': {'status': 'complete'}, 'dependencies': ['b']},
            {'id': 'b', 'rule': {'step': 'Prepare list'}, 'latest': {'status': 'reopened'}, 'dependencies': []}],
        'supplements': [{'id': 'su1', 'detail': 'Station name wrong',
                         'corrections': {'FIR:FIELD:1': {'value': 'Rampur PS', 'source': 'station diary'}}}]}

    def test_changes_cover_sections_tasks_prerequisites_and_supplements(self):
        changes = changed_dependencies(self.STATE)
        self.assertEqual([c['kind'] for c in changes],
                         ['section', 'tasks', 'step_dependency', 'step_dependency', 'registration'])
        self.assertEqual(changes[0]['elements'], ['EL:1: reported → not assessed'])
        self.assertEqual(changes[0]['schedule'], ['max years: 3 → 5'])
        self.assertIn('Prepare list', changes[2]['detail'])
        self.assertEqual(changes[4]['fields'], ['FIR:FIELD:1: Rampur PS (source: station diary)'])

    def test_report_html_shows_the_changed_dependencies(self):
        report = {
            'id': 'x' * 32, 'kind': 'initial', 'created_at': 't', 'officer': 'o', 'registration_id': 'r1',
            'input': {'disposition': 'charge_sheet', 'fields': {}, 'subjects': [], 'elements': [],
                      'requirement_exhibits': {}, 'requirement_exceptions': {}, 'impact_dispositions': {},
                      'conclusion': 'Done.'},
            'field_sources': {}, 'fir_reference': {'number': 'N/1', 'registered_at': '2026-10-06T10:00:00+05:30'},
            'rules': {'sections': [{'provision': {'id': 'BNS:303(2)'}}], 'template': {'report_template': {'fields': []}}},
            'annexure_index': [], 'claim_sources': [], 'changed_dependencies': changed_dependencies(self.STATE)}
        html = report_html(report, None, 'digest')
        self.assertIn('Changed dependencies since registration', html)
        self.assertIn('BNS:303(2) · possible → withheld', html)
        self.assertIn('EL:1: reported → not assessed', html)
        self.assertIn('Seize phone · Update recorded on this step', html)
        self.assertIn('Station name wrong', html)
        report.pop('changed_dependencies')
        self.assertIn('No changed dependencies recorded.', report_html(report, None, 'digest'))


class QuestionAnswerTests(unittest.TestCase):
    EVIDENCE = [
        {'id': 'E1', 'reporter': 'Complainant', 'quote': 'A library attendant told me that she saw the man leave through the east gate.'},
        {'id': 'E2', 'reporter': 'Complainant', 'quote': "I could not see the man's face."}]

    class Models:
        a = 'first'

        def inventory(self):
            return {'first': 'v'}

        def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
            return schema.model_validate({'answerable': True, 'sentences': [
                {'text': 'The man was tall.', 'sources': ['E2']}]})

        def entailment(self, pairs):
            return [{'entailment': 0.1, 'contradiction': 0, 'neutral': 0.9} for _ in pairs]

    def test_rejected_answer_shows_the_directly_relevant_quote_first(self):
        status, lines, sources = answer_question(self.Models(), 'Which exit did the man use? East gate?',
                                                 self.EVIDENCE, False)
        self.assertEqual(status, 'unavailable')
        self.assertTrue(any('not shown' in line for line in lines))
        self.assertTrue(any(line.startswith('Most relevant checked statement [E1]: “A library attendant') for line in lines))
        self.assertEqual([s['id'] for s in sources], ['E1', 'E2'])

    def test_no_quote_is_claimed_when_nothing_overlaps(self):
        self.assertIsNone(closest_quote('Zebra crossing?', self.EVIDENCE))

    def test_timeline_blockers_route_to_the_exact_item(self):
        timeline = {'pending': [{'status': 'unresolved', 'document_id': 'd1', 'passage_id': 'd1:3'}],
                    'claims': [{'id': 'c9', 'handoff': False, 'disposition': None, 'passage_id': 'd1:4'}],
                    'issues': [{'id': 'i1', 'decision': None, 'name': 'Conflict about the car colour',
                                'passage_id': 'd1:5'}]}
        hrefs = {route['code']: route['href'] for route in timeline_routes(timeline, 'case1')}
        self.assertEqual(hrefs, {'passage_unresolved': '#case/d1/d1:3', 'claim_review': '#graph/case1/claim-c9',
                                 'issue_review': '#graph/case1/issue-i1'})


if __name__ == '__main__':
    unittest.main()
