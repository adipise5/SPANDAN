"""Regression tests for problems found running the bundled demo on a fresh Windows machine."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from spandan.component3 import load_release
from spandan.kb.io import content_digest
from spandan.kb.validate import validate_kb
from spandan.rules import Masker
from spandan.validation import Validator, _coverage
from test_component import FixedModels

KB = Path(__file__).resolve().parent.parent / 'kb'


def statement(evidence):
    return SimpleNamespace(evidence=evidence, act='lock', polarity='affirmed')


class CoverageTests(unittest.TestCase):
    TITLED = ('Bicycle complaint\nFictional complaint for SPANDAN testing only\n'
              'On 5 October 2026 at 8:30 AM, I locked my blue bicycle to the rack outside the public\nlibrary.')

    def test_leading_title_lines_need_no_statement(self):
        frames = SimpleNamespace(statements=[statement(
            'On 5 October 2026 at 8:30 AM, I locked my blue bicycle to the rack outside the public library.')])
        self.assertEqual(_coverage(self.TITLED, frames), (True, []))

    def test_uncovered_words_are_reported(self):
        frames = SimpleNamespace(statements=[statement('On 5 October 2026 at 8:30 AM, I locked my blue bicycle')])
        self.assertEqual(_coverage(self.TITLED, frames), (False, ['to the rack outside the public library']))

    def test_form_labels_are_not_titles(self):
        frames = SimpleNamespace(statements=[statement('He hit me.')])
        self.assertEqual(_coverage('Name: Ramesh\nHe hit me.', frames), (False, ['Name: Ramesh']))

    def test_letter_opening_and_sign_off_need_no_statement(self):
        text = ('To,\nThe Police Inspector,\nLakeview Police Station, Ahmedabad City\n'
                'Subject: Complaint about the snatching of my mobile phone\nRespected Sir,\n'
                'I request you to register my complaint.\nYours faithfully,\nRitu Kiran Desai')
        frames = SimpleNamespace(statements=[statement('I request you to register my complaint.')])
        self.assertEqual(_coverage(text, frames), (True, []))

    def test_contact_details_before_a_sign_off_are_still_checked(self):
        frames = SimpleNamespace(statements=[statement('He hit me.')])
        self.assertEqual(_coverage('He hit me.\nMobile: 9876543210\nYours faithfully,\nRitu', frames),
                         (False, ['Mobile: 9876543210']))

    def test_quote_style_and_case_do_not_block(self):
        frames = SimpleNamespace(statements=[statement("i could not see the man's face")])
        self.assertTrue(_coverage('I could not see the man’s face.', frames)[0])


class CrossTranslationTests(unittest.TestCase):
    def run_passage(self, models, source='मैंने लाल गाड़ी देखी।'):
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source),
                   'page': None, 'document_hash': 'synthetic', 'language_override': 'hi'}
        return Validator(models).check(passage, Masker([source]), [], 'en')

    def test_contradicting_second_translation_holds_the_passage(self):
        class Swapped(FixedModels):
            def __init__(self):
                super().__init__(source_object='red car')
                self.translations['Translation B'] = 'I did not see a red car.'

            def entailment(self, pairs):
                return [{'entailment': 0.01, 'contradiction': 0.97, 'neutral': 0.02} for _ in pairs]

        result = self.run_passage(Swapped())
        self.assertEqual(result['verdict'], 'clarify')
        self.assertIn('different meanings', result['reason'])

    def test_agreeing_second_translation_passes(self):
        result = self.run_passage(FixedModels(source_object='red car'))
        self.assertEqual(result['verdict'], 'pass')
        names = [c['name'] for c in result['attempts'][-1]['checks']]
        self.assertIn('Cross-translation consistency', names)


class CaseQuestionTests(unittest.TestCase):
    EVIDENCE = [{'id': 'E1', 'reporter': 'Complainant', 'quote': 'A library attendant told me that she saw the man leave through the east gate.'},
                {'id': 'E2', 'reporter': 'Complainant', 'quote': "I could not see the man's face."}]

    class Models:
        a = 'first'

        def __init__(self, sentences, scores, fail=False):
            self.sentences, self.scores, self.fail = sentences, scores, fail

        def inventory(self):
            return {'first': 'v'}

        def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
            from spandan.models import ModelError
            if self.fail:
                raise ModelError('offline')
            return schema.model_validate({'answerable': True, 'sentences': self.sentences})

        def entailment(self, pairs):
            return [{'entailment': value, 'contradiction': 0, 'neutral': 1 - value} for value in self.scores[:len(pairs)]]

    def test_supported_sentences_are_kept_with_their_sources(self):
        from spandan.quality import answer_question
        models = self.Models([{'text': 'The attendant said the man left through the east gate [E1].', 'sources': ['[E1]']},
                              {'text': 'The man was tall.', 'sources': ['E2']}], [0.95, 0.1])
        status, lines, sources = answer_question(models, 'Where did the man go?', self.EVIDENCE, False)
        self.assertEqual(status, 'needs_review')
        self.assertEqual(lines[0], 'The attendant said the man left through the east gate. [E1]')
        self.assertIn('removed', lines[1])
        self.assertEqual([s['id'] for s in sources], ['E1'])

    def test_offline_model_shows_the_evidence(self):
        from spandan.quality import answer_question
        status, lines, sources = answer_question(self.Models([], [], fail=True), 'Who?', self.EVIDENCE, False)
        self.assertEqual(status, 'unavailable')
        self.assertEqual(len(sources), 2)


class BundledKBTests(unittest.TestCase):
    def test_bundled_kb_validates(self):
        self.assertTrue(validate_kb(KB).ok)

    def test_windows_line_endings_do_not_break_checksums(self):
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / 'kb'
            shutil.copytree(KB, copy)
            for path in copy.rglob('*'):
                if path.suffix in ('.json', '.jsonl', '.py', '.md', '.csv', '.txt'):
                    path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
            self.assertTrue(validate_kb(copy).ok)
        self.assertEqual(content_digest(b'a\r\nb\n', 'x.jsonl'), content_digest(b'a\nb\n', 'x.jsonl'))
        self.assertNotEqual(content_digest(b'a\r\nb', 'x.pdf'), content_digest(b'a\nb', 'x.pdf'))

    def test_later_stages_have_rules_in_the_demo_kb(self):
        _, _, tables = load_release(KB)
        rules = tables['procedure/procedure_rules.jsonl']
        self.assertGreaterEqual(sum(bool(r['investigation']) for r in rules), 3)
        self.assertEqual(sum(bool(r['report_template']) for r in rules), 1)


if __name__ == '__main__':
    unittest.main()
