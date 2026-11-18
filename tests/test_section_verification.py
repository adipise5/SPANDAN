import unittest

from spandan.component3 import assess
from test_component import FixedModels


ELEMENT = {'id': 'taking', 'element': 'The phone was snatched.', 'must_be': 'reported', 'may_be_inferred': False}


def claim(identifier, quote, **details):
    return {'id': identifier, 'quote': quote, 'kind': 'event', 'polarity': 'affirmed',
            'evidentiality': 'direct', 'certainty': 'unspecified', **details}


class SectionModels(FixedModels):
    def __init__(self, *, fail=False, no_support=False, verdict='supported'):
        super().__init__(fail=fail)
        self.no_support = no_support
        self.verdict = 'undetermined' if no_support else verdict
        self.visible = []

    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if self.fail:
            return super().chat(model, role, instruction, data, schema, trace, inventory, budget)
        self.visible = [item['id'] for item in data['claims']]
        if role == 'Element proposals':
            return schema(items=[{'id': row['id'], 'status': 'missing' if self.no_support else 'reported',
                                  'claim_ids': [] if self.no_support else ['taking', 'departure'],
                                  'reason': 'Scripted assessment.'} for row in data['items']])
        if role == 'Blind element verification':
            agreed = {}
            if self.verdict == 'supported':
                agreed = next(item for item in data['claims'] if item['id'] == 'taking')
            return schema(items=[{'id': row['id'], 'verdict': self.verdict,
                                  'claim_id': agreed.get('id'), 'quote': agreed.get('quote')} for row in data['items']])
        raise AssertionError(role)

    def entailment(self, pairs):
        return [{'entailment': .99 if 'snatched' in quote else .01,
                 'contradiction': .99 if 'still had' in quote else 0} for quote, _ in pairs]


class SectionVerificationTests(unittest.TestCase):
    def setUp(self):
        self.claims = {'taking': claim('taking', 'He snatched the phone.'),
                       'departure': claim('departure', 'He rode away.')}

    def test_only_the_agreed_claim_must_entail_the_element(self):
        result = assess([ELEMENT], self.claims, SectionModels(), [])['taking']
        self.assertEqual(result['status'], 'reported')
        self.assertEqual(result['claim_ids'], ['taking'])
        self.assertEqual(result['quotes'], ['He snatched the phone.'])
        self.assertEqual([item['claim_id'] for item in result['evidence']], ['taking'])

    def test_negated_agreed_claim_cannot_support_an_element(self):
        self.claims['taking'].update(quote='He never snatched the phone.', polarity='negated')
        result = assess([ELEMENT], self.claims, SectionModels(), [])['taking']
        self.assertNotEqual(result['status'], 'reported')
        self.assertEqual(result['claim_ids'], [])

    def test_other_checked_claim_can_contradict_the_element(self):
        self.claims['departure']['quote'] = 'She still had the phone when he left.'
        result = assess([ELEMENT], self.claims, SectionModels(), [])['taking']
        self.assertEqual(result['status'], 'contradicted')
        self.assertEqual(result['claim_ids'], ['departure'])

    def test_model_errors_exhaust_verification_attempts(self):
        trace = []
        result = assess([ELEMENT], self.claims, SectionModels(fail=True), trace)['taking']
        self.assertEqual(result['status'], 'verification_unavailable')
        self.assertIn('three attempts', result['reason'])
        self.assertEqual(trace, [{'role': 'Element proposals'}] * 3)

    def test_agreement_on_no_support_is_missing(self):
        result = assess([ELEMENT], self.claims, SectionModels(no_support=True), [], pilot=True)['taking']
        self.assertEqual(result['status'], 'missing')

    def test_model_disagreement_exhausts_verification_attempts(self):
        result = assess([ELEMENT], self.claims, SectionModels(verdict='undetermined'), [])['taking']
        self.assertEqual(result['status'], 'verification_unavailable')

    def test_cap_keeps_direct_affirmed_events_and_discloses_omissions(self):
        claims = {str(i): claim(str(i), 'Unrelated detail.', kind='statement') for i in range(24)}
        claims.update(self.claims)
        models = SectionModels()
        result = assess([ELEMENT], claims, models, [])['taking']
        self.assertEqual(result['status'], 'reported')
        self.assertEqual(models.visible[:2], ['taking', 'departure'])
        self.assertEqual(len(models.visible), 24)
        self.assertIn('Claims left out of verification: 2.', result['reason'])
