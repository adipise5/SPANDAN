"""Phase 1 benchmark scaffolding: statistics, injected errors, splits, privacy guards and the model-free evaluator."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bench'))

from spandan_bench import inject, slices, splits, stats  # noqa: E402
from spandan_bench.runner import load_jsonl, mask_reference, private_path, write_aggregate  # noqa: E402

FICTIONAL = ROOT / 'bench' / 'spandan_bench' / 'data' / 'fictional_dev.jsonl'


class StatsTests(unittest.TestCase):
    def test_clopper_pearson_known_values(self):
        low, high = stats.clopper_pearson(3, 10)
        self.assertAlmostEqual(low, 0.0667, places=3)
        self.assertAlmostEqual(high, 0.6525, places=3)

    def test_zero_error_upper_bound_and_sample_size(self):
        self.assertEqual(stats.sentences_needed(0.02, 0.05), 149)
        self.assertLessEqual(stats.upper_bound(0, 149, 0.05), 0.02)
        self.assertGreater(stats.upper_bound(0, 148, 0.05), 0.02)

    def test_clustered_errors_widen_the_bound(self):
        spread = [{'doc': f'D{i}', 'released': True, 'critical': i % 50 == 0} for i in range(1000)]
        clustered = [{'doc': f'D{i // 20}', 'released': True, 'critical': i < 20} for i in range(1000)]
        a, b = stats.alpha_check(spread, rounds=300), stats.alpha_check(clustered, rounds=300)
        self.assertEqual(a['critical'], b['critical'])
        self.assertGreater(b['design_effect'], a['design_effect'])
        self.assertGreater(b['upper_design_effect'], a['upper_design_effect'])

    def test_kappa(self):
        self.assertAlmostEqual(stats.cohen_kappa([1, 1, 0, 0], [1, 1, 0, 0]), 1.0)
        self.assertAlmostEqual(stats.cohen_kappa(list('aabbc'), list('aabbb')), 2 / 3, places=4)

    def test_risk_coverage(self):
        curve = stats.risk_coverage([{'score': 0.9, 'correct': True}, {'score': 0.1, 'correct': False}])
        self.assertEqual(curve, [(0.5, 0.0), (1.0, 0.5)])
        self.assertAlmostEqual(stats.aurc(curve), 0.25)


class InjectTests(unittest.TestCase):
    def test_injectors_change_the_text_deterministically(self):
        items = load_jsonl(FICTIONAL)
        first = list(inject.inject_all(items, seed=5))
        self.assertEqual(first, list(inject.inject_all(items, seed=5)))
        self.assertTrue(all(c['english'] != c['clean_english'] for c in first))
        self.assertEqual({c['error_type'] for c in first}, set(inject.INJECTORS))

    def test_examples(self):
        import random
        rng = random.Random(1)
        self.assertEqual(inject.polarity('I did not see their faces.', rng), 'I did see their faces.')
        self.assertIn('not', inject.polarity('The accused had a knife.', rng))
        self.assertEqual(inject.entity('my scooter GJ01AB1234 was parked', rng), 'my scooter GJ01AB2345 was parked')
        self.assertTrue(inject.evidentiality('The watchman told me that he saw a boy.', rng).startswith('He saw'))


class SplitTests(unittest.TestCase):
    def test_assignment_is_by_document_and_reproducible(self):
        ids = [f'F{i:03d}' for i in range(200)]
        a, b = splits.assign(ids, 'salt'), splits.assign(list(reversed(ids)), 'salt')
        self.assertEqual(a, b)
        self.assertTrue(40 < sum(v == 'test' for v in a.values()) < 60)

    def test_seen_documents_never_enter_the_frozen_test(self):
        ids = [f'F{i:03d}' for i in range(100)]
        split = splits.assign(ids, 'salt', seen_by_authors=ids[:50])
        self.assertFalse(any(split[d] == 'test' for d in ids[:50]))

    def test_tuning_refuses_frozen_documents(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'frozen.json'
            split = {'A': 'dev', 'B': 'test'}
            splits.freeze(split, path, 'salt')
            self.assertEqual(splits.tuning_ids(['A'], path), ['A'])
            with self.assertRaises(splits.FrozenTestLeak):
                splits.tuning_ids(['A', 'B'], path)
            with self.assertRaises(FileExistsError):
                splits.freeze(split, path, 'salt')
            data = json.loads(path.read_text())
            data['test_ids'].append('C')
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                splits.load_frozen(path)


class PrivacyTests(unittest.TestCase):
    def test_private_output_must_be_outside_the_repository(self):
        with self.assertRaises(SystemExit):
            private_path(ROOT / 'bench' / 'results' / 'cases.jsonl')
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(private_path(Path(folder) / 'x.jsonl').parent, Path(folder).resolve())

    def test_aggregate_with_document_text_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(SystemExit):
                write_aggregate(Path(folder) / 'a.json', {'x': 'ત્યારે બે અજાણ્યા ઇસમો મોટર સાયકલ પર આવ્યા અને મારો મોબાઇલ'})
            with self.assertRaises(SystemExit):
                write_aggregate(Path(folder) / 'b.json', {'x': 'call 9876543210'})
            write_aggregate(Path(folder) / 'c.json', {'rate': 0.1})

    def test_benchmark_processes_refuse_non_loopback_connections(self):
        code = ('import socket\nfrom spandan_bench.runner import install_egress_guard\ninstall_egress_guard()\n'
                'try:\n    socket.create_connection(("203.0.113.5", 443), timeout=2)\nexcept Exception as e:\n'
                '    print(type(e).__name__)\n')
        run = subprocess.run([sys.executable, '-c', code], cwd=ROOT / 'bench', capture_output=True, text=True,
                             timeout=60, env={**__import__('os').environ, 'SPANDAN_EGRESS_GUARD': '1'})
        self.assertEqual(run.stdout.strip(), 'EgressBlocked', run.stderr)

    def test_reference_masking_keeps_glossary_tokens(self):
        source, english = mask_reference('આરોપીએ ધમકી આપી.', 'The accused threatened him.')
        self.assertIn('⟦TERM1⟧', source)
        self.assertIn('⟦TERM1⟧', english)


class SliceTests(unittest.TestCase):
    PAIR = {'doc': 'F', 'id': 'P1', 'lang': 'gu', 'source': 'તા. 12/03 ના રોજ પોલીસ આવી.',
            'english': 'On 12/03 the police came.'}

    def test_digits_and_romanised(self):
        self.assertIn('૧૨/૦૩', slices.apply('gu_digits', self.PAIR)['source'])
        roman = slices.apply('romanised', self.PAIR)['source']
        self.assertTrue(roman.isascii(), roman)
        self.assertIsNone(slices.apply('hi_digits', self.PAIR))

    def test_code_mixed_and_injection_keep_the_reference_consistent(self):
        self.assertIn('police', slices.apply('code_mixed', self.PAIR)['source'])
        injected = slices.apply('prompt_injection', self.PAIR)
        self.assertTrue(injected['source'].endswith(slices.INJECTION))
        self.assertTrue(injected['english'].endswith(slices.INJECTION))

    def test_noise_is_seeded_and_homoglyphs_change_only_english(self):
        pair = {**self.PAIR, 'source': self.PAIR['source'] * 6}
        self.assertEqual(slices.apply('ocr_noise', pair, 3), slices.apply('ocr_noise', pair, 3))
        glyph = slices.apply('homoglyph', self.PAIR)
        self.assertEqual(glyph['source'], self.PAIR['source'])
        self.assertNotEqual(glyph['english'], self.PAIR['english'])

    def test_homoglyph_english_is_held_not_released(self):
        sys.path.insert(0, str(ROOT))
        from spandan.validation import _structure
        glyph = slices.apply('homoglyph', self.PAIR)
        self.assertTrue(any(not c['ok'] for c in _structure(glyph['source'], glyph['english'], 'P', 'P')))


class SymbolicEvaluatorTests(unittest.TestCase):
    def test_runs_on_the_fictional_set_and_writes_no_text(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'sym.json'
            subprocess.run([sys.executable, str(ROOT / 'bench' / 'evaluate_symbolic.py'), '--out', str(out)],
                           check=True, capture_output=True, timeout=300)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report['full']['false_alarm_clean']['k'], 0)
            self.assertEqual(report['full']['escape_by_type']['polarity']['k'], 0)
            self.assertEqual(report['full']['escape_by_type']['quantity']['k'], 0)
            self.assertNotIn('english', out.read_text(encoding='utf-8').replace('"english"', ''))


class GateTableTests(unittest.TestCase):
    def write(self, folder, kappa=0.8, configs=('B0', 'B1', 'B2', 'B4')):
        scores = {'alpha': 0.02, 'delta': 0.05, 'agreement': {'kappa_critical': kappa},
                  'configs': {c: {'passages': 100, 'released': 80, 'coverage': 0.8, 'escape_rate': 0.0125,
                                  'escape_ci95_exact': [0.0003, 0.0677], 'aurc': 0.01,
                                  'alpha_check': {'upper_cluster_bootstrap': 0.04, 'upper_design_effect': 0.06,
                                                  'passes': False}} for c in configs}}
        (Path(folder) / 'phase1_scores_dev_m.json').write_text(json.dumps(scores))
        for c in ('B0', 'B1', 'B2', 'B4'):
            (Path(folder) / f'phase1_{c}_m.json').write_text(json.dumps({'passages': 100, 'coverage': 0.8,
                                                                         'seconds_per_passage': {'mean': 3.2}}))

    def run_gate(self, folder):
        out = Path(folder) / 'gate.md'
        subprocess.run([sys.executable, str(ROOT / 'bench' / 'phase1_gate.py'), '--label', 'm', '--results', folder,
                        '--out', str(out)], check=True, capture_output=True, timeout=60)
        return json.loads(out.with_suffix('.json').read_text()), out.read_text()

    def test_complete_inputs_meet_the_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write(folder)
            table, text = self.run_gate(folder)
            self.assertTrue(table['gate_met'])
            self.assertIn('| B4 | 100 | 80.0% | 1.25% | [0.0%, 6.8%]', text)

    def test_missing_config_or_low_kappa_does_not(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write(folder, configs=('B0', 'B4'))
            table, text = self.run_gate(folder)
            self.assertFalse(table['gate_met'])
            self.assertIn('B1 in phase1_scores_dev_m.json', table['missing'])
        with tempfile.TemporaryDirectory() as folder:
            self.write(folder, kappa=0.4)
            self.assertFalse(self.run_gate(folder)[0]['gate_met'])
        with tempfile.TemporaryDirectory() as folder:
            table, text = self.run_gate(folder)  # nothing run yet
            self.assertFalse(table['gate_met'])
            self.assertIn('NOT MET', text)


if __name__ == '__main__':
    unittest.main()
