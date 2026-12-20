"""v7.2: typed defects go back to the writer (model A) for at most REPAIR_ROUNDS before the officer is asked, and
every repaired English runs through the whole verifier stack again."""
import tempfile
import unittest

from spandan.intake import segment
from spandan.rules import Masker
from spandan.store import Store
from spandan.validation import REPAIR_ROUNDS, Validator, repair_feedback, typed_defects
from test_component import FixedModels

SOURCE = 'मैंने नीली गाड़ी देखी।'


def passage(source=SOURCE):
    return {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
            'document_hash': 'synthetic', 'language_override': 'hi'}


class ReviewerFixedAfter(FixedModels):
    """Model B reports an issue until model A has been given repair feedback `fixed_after` times."""

    def __init__(self, fixed_after, **kwargs):
        super().__init__(**kwargs)
        self.fixed_after, self.repairs, self.feedback = fixed_after, 0, []

    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if role == 'Translation A' and data.get('retry_feedback'):
            self.repairs += 1
            self.feedback.append(data['retry_feedback'])
        if role == 'Independent review':
            self.review = None if self.repairs >= self.fixed_after else ('object', 'blue car became red car')
        return super().chat(model, role, instruction, data, schema, trace, inventory, budget)


def run(models, source=SOURCE):
    return Validator(models).check(passage(source), Masker([source]), [], 'en')


class RepairLoopTests(unittest.TestCase):
    def test_checker_defect_repaired_then_released_after_full_recheck(self):
        models = ReviewerFixedAfter(1, source_object='red car')
        result = run(models)
        self.assertEqual(result['verdict'], 'pass')
        self.assertEqual(result['repair']['rounds'], 1)
        self.assertEqual(result['decision']['decision'], 'auto')
        self.assertEqual(result['decision']['repair_rounds'], 1)
        self.assertIn('blue car became red car', models.feedback[0])  # typed defect, not a bare "try again"
        layers = {c['layer'] for c in result['attempts'][-1]['checks']}
        self.assertTrue({'L0', 'L1', 'L2', 'L3'} <= layers)

    def test_unfixable_defect_asks_after_the_round_limit(self):
        models = ReviewerFixedAfter(99, source_object='red car')
        result = run(models)
        self.assertEqual(result['verdict'], 'clarify')
        self.assertEqual(result['repair']['rounds'], REPAIR_ROUNDS)
        self.assertEqual(models.repairs, REPAIR_ROUNDS)
        self.assertEqual(result['decision']['decision'], 'ask')
        self.assertNotIn('checked_english', result)

    def test_service_failures_are_never_repaired(self):
        result = run(FixedModels(fail=True))
        self.assertEqual(result['verdict'], 'clarify')
        self.assertEqual(result['slot'], 'service')
        self.assertNotIn('repair', result)

    def test_dropped_number_is_a_rule_defect_repaired_in_phase_a(self):
        source = 'मैंने दो गाड़ियाँ देखीं।'

        class Writer(FixedModels):
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                if role == 'Translation A':
                    trace.append({'role': role})
                    english = 'I saw 2 cars.' if data.get('retry_feedback') else 'I saw cars.'
                    return schema(id=data['id'], english=english)
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        models = Writer(a='I saw 2 cars.', source_object='red car')
        result = run(models, source)
        first = result['attempts'][0]
        self.assertEqual(first['verdict'], 'retry')
        self.assertTrue(any(d['slot'] == 'quantity' for d in first['repair_defects']))
        self.assertEqual(result['repair']['history'][0]['stage'], 'rules')
        self.assertNotEqual(result['verdict'], 'retry')

    def test_feedback_lists_each_defect_with_its_slot(self):
        defects = typed_defects([{'name': 'Number words kept', 'ok': False, 'slot': 'quantity',
                                  'detail': 'A number word is missing.', 'missing': ['दो']},
                                 {'name': 'Protected values', 'ok': True, 'slot': 'statement', 'detail': 'ok'}])
        self.assertEqual(len(defects), 1)
        text = repair_feedback(defects)
        self.assertIn('[quantity] Number words kept', text)
        self.assertIn('दो', text)


class RequeueTests(unittest.TestCase):
    def test_checker_repair_requeues_with_state_and_writer_picks_it_up(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            blocks = [(1, SOURCE)]
            case_id = store.create('fir.txt', SOURCE.encode(), 'CASE-1', 'auto', 'en', blocks, segment(blocks))
            job, peers = store.claim(case_id)
            result = {'verdict': 'repair', 'repair': {'rounds': 1, 'history': [], 'defects': [
                {'check': 'Independent review', 'slot': 'object', 'detail': 'blue car became red car'}]}}
            store.requeue_for_repair(job, result)
            again, _ = store.claim(case_id)
            self.assertEqual(again['id'], job['id'])
            models = ReviewerFixedAfter(1, source_object='red car')
            record = Validator(models).run({**again, 'language_override': 'hi'}, Masker([SOURCE]), [], 'en')
            self.assertEqual(models.feedback and 'blue car became red car' in models.feedback[0], True)
            self.assertEqual(record['repair']['rounds'], 1)


if __name__ == '__main__':
    unittest.main()


class PipelineRepairTests(unittest.TestCase):
    """The graph sends a checker-repairable passage back to translate, and stops at the officer only after
    REPAIR_ROUNDS."""

    def run_case(self, fixed_after):
        import json
        import sqlite3
        import time
        from pathlib import Path

        from fastapi.testclient import TestClient

        from spandan.app import create_app
        from test_claims import WorkflowModels

        class Models(WorkflowModels):
            repairs = 0

            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                if role == 'Language identification':
                    return schema(language='hi', confidence=0.99)
                if role == 'Translation A' and data.get('retry_feedback'):
                    Models.repairs += 1
                if role == 'Independent review':
                    self.review = None if Models.repairs >= fixed_after else ('object', 'blue car became red car')
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(folder, lambda: Models(source_object='red car'))) as client:
                case_id = client.post('/api/cases', files={'file': ('report.txt', SOURCE.encode())}).json()['id']
                for _ in range(300):
                    status = client.get(f'/api/cases/{case_id}/pipeline').json()
                    if status['waiting']:
                        break
                    time.sleep(.03)
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            status_row, result = conn.execute('SELECT status, result FROM passages').fetchone()
            conn.close()
        return status, status_row, json.loads(result), Models.repairs

    def test_unfixed_passage_reaches_the_officer_after_the_round_limit(self):
        status, passage_status, result, repairs = self.run_case(99)
        self.assertEqual(passage_status, 'clarify')
        self.assertEqual(result['repair']['rounds'], REPAIR_ROUNDS)
        self.assertEqual(repairs, REPAIR_ROUNDS)
        nodes = [entry['node'] for entry in status['log']]
        self.assertEqual(nodes.count('translate'), REPAIR_ROUNDS + 1)

    def test_repaired_passage_never_reaches_the_officer(self):
        status, passage_status, result, repairs = self.run_case(1)
        self.assertEqual(passage_status, 'pass')
        self.assertEqual(result['repair']['rounds'], 1)
        self.assertNotEqual(status['stage'], 'review_text')


class BenchRepairModeTests(unittest.TestCase):
    def test_fixed_translation_returns_injected_english_unless_repair_mode(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bench'))
        from spandan.models import Translation
        from spandan_bench.runner import FixedTranslationA

        class Real:
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget=700):
                return schema(id=data['id'], english='model A repair')

        data = {'id': 'P', 'retry_feedback': 'fix the number'}
        detect = FixedTranslationA(Real())
        detect.english = 'injected'
        self.assertEqual(detect.chat(None, 'Translation A', '', data, Translation, [], {}).english, 'injected')
        repair = FixedTranslationA(Real(), repair_with_model=True)
        repair.english = 'injected'
        self.assertEqual(repair.chat(None, 'Translation A', '', data, Translation, [], {}).english, 'model A repair')
        self.assertEqual(repair.chat(None, 'Translation A', '', {'id': 'P', 'retry_feedback': None}, Translation,
                                     [], {}).english, 'injected')
