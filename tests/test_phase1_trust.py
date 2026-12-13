"""Phase 1: the reader's trust table applies only to the model build it was measured on, uses a lower confidence
bound, and calibration asks the model exactly as the app does."""
import sys
import unittest
from pathlib import Path

from spandan import reader as R

ROOT = Path(__file__).resolve().parents[1]


class TrustKeyedByDigestTests(unittest.TestCase):
    TABLE = {'model': 'qwen3:4b', 'model_digest': 'sha256:aaa', 'facts': {'weapon_used': {'yes': 'auto'}}}

    def test_same_build_is_trusted(self):
        facts, reason = R.trust_for(self.TABLE, 'qwen3:4b', {'qwen3:4b': 'sha256:aaa'})
        self.assertEqual(facts, self.TABLE['facts'])
        self.assertIn('this model build', reason)

    def test_other_build_name_or_missing_digest_is_not_trusted(self):
        self.assertEqual(R.trust_for(self.TABLE, 'qwen3:4b', {'qwen3:4b': 'sha256:bbb'})[0], {})
        self.assertEqual(R.trust_for(self.TABLE, 'gemma3:4b', {'gemma3:4b': 'sha256:aaa'})[0], {})
        self.assertEqual(R.trust_for({**self.TABLE, 'model_digest': None}, 'qwen3:4b', {'qwen3:4b': 'sha256:aaa'})[0], {})

    def test_shipped_table_trusts_nothing_until_recalibrated(self):
        table = R.trust_table()
        self.assertIsNone(table['model_digest'])
        self.assertFalse(any(e[a] == 'auto' for e in table['facts'].values() for a in ('yes', 'no')))
        for entry in table['facts'].values():
            for a in ('yes', 'no'):
                if entry[f'n_{a}']:
                    self.assertLessEqual(entry[f'{a}_precision_lower95'], entry[f'{a}_precision'])


class LowerBoundRuleTests(unittest.TestCase):
    def test_lower_bound_needs_about_29_clean_answers(self):
        sys.path.insert(0, str(ROOT / 'bench' / 'checklist'))
        sys.path.insert(0, str(ROOT / 'bench'))
        import calibrate_trust as C
        self.assertLess(C.lower_bound(16, 16), C.MIN_PRECISION)   # 16 of 16 was 'auto' in v6
        self.assertLess(C.lower_bound(28, 28), C.MIN_PRECISION)
        self.assertGreaterEqual(C.lower_bound(29, 29), C.MIN_PRECISION)
        self.assertEqual(C.lower_bound(0, 0), 0.0)


class SameDecodingTests(unittest.TestCase):
    def test_reader_answer_schema_and_budget_are_shared(self):
        source = (ROOT / 'bench' / 'checklist' / 'read_cases.py').read_text(encoding='utf-8')
        self.assertIn('R.answer_model()', source)
        self.assertIn('budget=R.APP_BUDGET', source)
        self.assertIn("'model_digest': digest", source)
        app = (ROOT / 'spandan' / 'reader.py').read_text(encoding='utf-8')
        self.assertIn('Answer = answer_model()', app)
        self.assertIn('budget=APP_BUDGET', app)
        schema = R.answer_model().model_json_schema()
        self.assertEqual(schema['properties']['answer']['enum'], ['yes', 'no', 'not_stated'])


if __name__ == '__main__':
    unittest.main()
