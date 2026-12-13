"""Guard: the benchmark folder may hold labels, counts and step ids from the real FIRs and chargesheets, never their
text. Real documents never leave the test machine; quotes the reader finds stay in a private file outside the
repository (bench/checklist/read_cases.py --private)."""

import json
import unittest
from pathlib import Path

import regex

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / 'bench' / 'checklist'
GUJARATI_RUN = regex.compile(r'[\p{Gujarati}][\p{Gujarati}\s.,:\-()0-9]{40,}')  # more than a short legal phrase
PHONE = regex.compile(r'(?<!\d)[6-9]\d{9}(?!\d)')
TEXT_KEYS = {'quote', 'text', 'sentence_text', 'excerpt', 'passage'}


def strings(value, key=None):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from strings(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v, key)
    elif isinstance(value, str):
        yield key, value


class NoRealTextTests(unittest.TestCase):
    def test_benchmark_files_hold_no_document_text(self):
        # Phase 1: the aggregate results of every bench script are covered too, not only the checklist benchmark.
        files = sorted(BENCH.rglob('*.json')) + sorted((ROOT / 'bench' / 'results').rglob('*.json'))
        self.assertTrue(files)
        for path in files:
            data = json.loads(path.read_text(encoding='utf-8'))
            for key, value in strings(data):
                where = f'{path.relative_to(ROOT)} [{key}]'
                self.assertFalse(key in TEXT_KEYS and value.strip(), f'{where} holds document text')
                self.assertIsNone(GUJARATI_RUN.search(value), f'{where} holds a Gujarati passage')
                self.assertIsNone(PHONE.search(value), f'{where} holds a phone number')
                if 'results' in path.parts:
                    self.assertNotIn('.txt', value, f'{where} holds a source file name')

    def test_bench_scripts_only_talk_to_a_local_model_server(self):
        for path in BENCH.glob('*.py'):
            source = path.read_text(encoding='utf-8')
            for url in regex.findall(r'https?://[^\s\'"]+', source):
                self.assertRegex(url, r'^https?://(127\.0\.0\.1|localhost)(:\d+)?', f'{path.name} names {url}')


if __name__ == '__main__':
    unittest.main()
