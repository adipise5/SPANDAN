import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from spandan.app import create_app
from spandan.pipeline import AUTOMATIC, GATES, build, next_work, route
from test_claims import WorkflowModels

OPEN = {'text_queued': 0, 'claims_queued': 0, 'evidence_queued': 0, 'text_to_review': 0, 'claims_to_review': False,
        'registered': True, 'has_plan': True, 'tasks_required': 0, 'updates_to_review': 0,
        'has_report': False, 'report_stale': False, 'report_review': None, 'report_approved': False}


class RouteTests(unittest.TestCase):
    def test_brief_runs_before_any_model(self):
        self.assertEqual(route({**OPEN, 'briefed': False, 'text_queued': 3}), 'brief')
        self.assertEqual(route({**OPEN, 'briefed': True, 'text_queued': 3}), 'translate')

    def test_automatic_work_runs_before_officer_gates(self):
        self.assertEqual(route({**OPEN, 'text_queued': 2, 'text_to_review': 1}), 'translate')
        self.assertEqual(route({**OPEN, 'text_translated': 1}), 'check_translation')
        self.assertEqual(route({**OPEN, 'claims_queued': 1}), 'extract_claims')
        self.assertEqual(route({**OPEN, 'evidence_queued': 1}), 'extract_evidence')
        self.assertEqual(route({**OPEN, 'claims_queued': 1, 'evidence_queued': 2}), 'extract_claims')
        self.assertEqual(next_work({**OPEN, 'text_queued': 2, 'text_to_review': 1}), 'review_text')
        self.assertEqual(next_work({**OPEN, 'claims_queued': 1}), 'wait_for_checks')
        service_failure = {**OPEN, 'text_to_review': 1, 'service_to_retry': 1}
        self.assertEqual(route(service_failure), 'review_text')
        self.assertEqual(next_work(service_failure), 'retry_checks')
        self.assertEqual(next_work({**OPEN, 'ocr_pending': 1}), 'wait_for_checks')

    def test_lifecycle_order(self):
        steps = [
            ({'text_to_review': 1}, 'review_text'),
            ({'claims_to_review': True}, 'review_claims'),
            ({'registered': False}, 'review_fir'),
            ({'has_plan': False}, 'start_plan'),
            ({'tasks_required': 1}, 'investigate'),
            ({}, 'police_report'),
            ({'has_report': True, 'report_review': 'submitted'}, 'supervisory_review'),
            ({'has_report': True, 'report_review': 'submitted', 'report_stale': True}, 'police_report'),
            ({'has_report': True, 'report_approved': True}, 'court_follow_up'),
        ]
        for change, expected in steps:
            self.assertEqual(route({**OPEN, **change}), expected, change)

    def test_pipeline_view_steps_point_at_real_functions(self):
        import importlib
        from spandan.pipeline import STEPS, describe
        view = describe()
        self.assertEqual({n['id'] for n in view['nodes'] if n['kind'] in ('auto', 'action', 'router')}, set(STEPS))
        self.assertNotIn('translate', [e['target'] for e in view['edges'] if e['source'] in ('analyze_sections', 'assess_impact')])
        for node, steps in STEPS.items():
            for step in steps:
                module, name = step['code'].split(':')
                target = importlib.import_module('spandan.' + module)
                for part in name.split('.'):
                    target = getattr(target, part)  # AttributeError here means the view names a missing function
                self.assertTrue(callable(target), step['code'])

    def test_graph_has_every_stage(self):
        nodes = set(build().compile().get_graph().nodes)
        self.assertTrue(set(GATES) | set(AUTOMATIC) <= nodes)
        self.assertIn('extract_evidence', nodes)


class PipelineTests(unittest.TestCase):
    def wait(self, client, case_id, stage=None):
        for _ in range(200):
            status = client.get(f'/api/cases/{case_id}/pipeline').json()
            if status['waiting'] and stage in (None, status['stage']):
                return status
            time.sleep(.03)
        return status

    def test_case_waits_at_gate_and_resumes_after_officer_action(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(create_app(folder, WorkflowModels)) as client:
            case_id = client.post('/api/cases', files={'file': ('report.txt', b'I saw a red car.')}).json()['id']
            status = self.wait(client, case_id)
            self.assertEqual(status['stage'], 'review_claims')
            self.assertEqual([entry['node'] for entry in status['log']],
                             ['brief', 'read_case', 'translate', 'check_translation', 'extract_claims', 'extract_evidence'])
            self.assertEqual(client.get(f'/api/cases/{case_id}/overview').json()['next_work'], 'review_accounts')

            # The officer confirms the escalated claim; the graph resumes and moves to the FIR gate.
            graph = client.get(f'/api/cases/{case_id}/graph').json()
            claim = graph['claims'][0]
            decision = {'version': graph['version'], 'target': claim['id'], 'officer': 'Test',
                        'action': 'confirm', 'reason': 'Officer inspected the exact quote.'}
            self.assertEqual(client.post(f'/api/cases/{case_id}/graph/decisions', json=decision).status_code, 201)
            self.assertEqual(self.wait(client, case_id, 'review_fir')['stage'], 'review_fir')

            # A witness statement goes back through route to translation and its checks before the graph waits again.
            client.post('/api/cases', files={'file': ('w.txt', b'I saw a red car.')},
                        data={'parent_case': case_id, 'reporter': 'Witness A'})
            status = self.wait(client, case_id, 'review_claims')
            self.assertEqual(status['stage'], 'review_claims')
            self.assertEqual([entry['node'] for entry in status['log']][-4:],
                             ['translate', 'check_translation', 'extract_claims', 'extract_evidence'])

    def test_checkpoint_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(folder, WorkflowModels)) as client:
                case_id = client.post('/api/cases', files={'file': ('report.txt', b'I saw a red car.')}).json()['id']
                for _ in range(150):
                    if client.get(f'/api/cases/{case_id}/pipeline').json()['waiting']:
                        break
                    time.sleep(.03)
            with TestClient(create_app(folder, WorkflowModels)) as client:
                status = self.wait(client, case_id)
                self.assertEqual(status['stage'], 'review_claims')
                self.assertEqual(status['log'][0]['node'], 'brief')


if __name__ == '__main__':
    unittest.main()
