import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from spandan.kb.io import JSONLValidationError, load_table, write_table
from spandan.kb.pipeline import (
    add_source,
    build_kb,
    build_release,
    deidentify_text,
    extract_sources,
    generate_chunks,
    generate_frequency_analysis,
    initialize_kb,
    package_kb,
)
from spandan.kb.schema import REGISTRY, ProvisionRow
from spandan.kb.statutes import import_statute
from spandan.kb.pipeline import PipelineError


SOURCE_ID = 'SRC-BNS-TEST'
PROVISION_ID = 'BNS:TEST(1)'
STATUTE_TEXT = 'Whoever takes movable property without consent commits theft.'
DEFINITION_TEXT = 'Movable property includes property capable of being moved.'
PROCEDURE_TEXT = 'The investigating officer shall record the prescribed step.'
EVIDENCE_TEXT = 'Electronic records require the prescribed certificate.'


def common(identifier, *, tier='B', source_id=SOURCE_ID):
    return {
        'id': identifier,
        'version': 1,
        'effective_from': '2024-07-01',
        'effective_to': None,
        'sources': [{'source_id': source_id, 'locator': 's.TEST(1)'}],
        'authority_tier': 1,
        'status': 'draft',
        'tier': tier,
        'drafted_by': 'Test researcher',
        'approved_by': None,
        'approved_at': None,
        'notes': None,
    }


class KBTestCase(unittest.TestCase):
    def make_root(self, parent):
        return initialize_kb(Path(parent) / 'spandan-kb', 'kb_test')

    def add_text_source(self, root, text=None):
        original = Path(root).parent / 'official-source.txt'
        original.write_text(text or ('Header\n' + STATUTE_TEXT + '\nFooter\n'), encoding='utf-8')
        row = add_source(
            root,
            source_id=SOURCE_ID,
            title='Test public statute',
            publisher='Official test publisher',
            authority_tier=1,
            licence='public law',
            url='https://official.example.test/statute.txt',
            file=original,
            accessed='2026-11-13',
        )
        return original, row

    def write_minimal_tables(self, root, *, tier='B'):
        write_table(root, 'law/provisions.jsonl', [{
            **common(PROVISION_ID, tier=tier),
            'act': 'BNS',
            'section': 'TEST',
            'subsection': '1',
            'title': 'Test theft',
            'kind': 'offence',
            'text': STATUTE_TEXT,
            'explanations': [],
            'illustrations': [],
            'provisos': [],
            'linked': [],
        }])
        write_table(root, 'law/schedule.jsonl', [{
            **common('SCH:BNS:TEST', tier=tier),
            'provision': PROVISION_ID,
            'offence': 'Test theft',
            'punishment': 'Test punishment',
            'max_years': 3,
            'cognizable': True,
            'bailable': True,
            'compoundable': False,
            'triable_by': 'Test court',
        }])
        write_table(root, 'law/elements.jsonl', [{
            **common('EL:BNS:TEST:1', tier=tier),
            'provision': PROVISION_ID,
            'order': 1,
            'element': 'Movable property was taken',
            'must_be': 'reported',
            'may_be_inferred': False,
            'inference_basis': None,
            'evidence_hint': 'Description of the property',
            'question_if_missing': 'What was taken?',
        }])

    def write_complete_synthetic_kb(self, root):
        self.add_text_source(root, '\n'.join([
            STATUTE_TEXT, DEFINITION_TEXT, PROCEDURE_TEXT, EVIDENCE_TEXT,
        ]))
        self.write_minimal_tables(root)
        write_table(root, 'law/provisions.jsonl', [
            load_table(root, 'law/provisions.jsonl')[0],
            {
                **common('BNS:TESTDEF', tier=None), 'act': 'BNS', 'section': 'TESTDEF',
                'subsection': None, 'title': 'Test definition', 'kind': 'definition',
                'text': DEFINITION_TEXT, 'explanations': [], 'illustrations': [],
                'provisos': [], 'linked': [],
            },
            {
                **common('BNSS:TEST', tier=None), 'act': 'BNSS', 'section': 'TEST',
                'subsection': None, 'title': 'Test procedure', 'kind': 'procedure',
                'text': PROCEDURE_TEXT, 'explanations': [], 'illustrations': [],
                'provisos': [], 'linked': [],
            },
            {
                **common('BSA:TEST', tier=None), 'act': 'BSA', 'section': 'TEST',
                'subsection': None, 'title': 'Test evidence rule', 'kind': 'evidence',
                'text': EVIDENCE_TEXT, 'explanations': [], 'illustrations': [],
                'provisos': [], 'linked': [],
            },
        ])
        write_table(root, 'law/exceptions.jsonl', [{
            **common('EX:BNS:TEST', tier='B'), 'applies_to': [PROVISION_ID],
            'exception': 'Synthetic exception', 'facts_that_raise_it': 'Synthetic fact',
        }])
        write_table(root, 'law/neighbours.jsonl', [{
            **common('NB:BNS:TEST', tier='B'), 'from': PROVISION_ID, 'to': 'BNS:TESTDEF',
            'relation': 'alternative', 'distinguishing_facts': 'Synthetic distinction',
            'question_to_distinguish': 'Which synthetic fact applies?',
        }])
        write_table(root, 'law/old_new_map.jsonl', [{
            **common('MAP:IPC:TEST', tier=None), 'old': 'IPC:TEST', 'new': [PROVISION_ID],
            'relation': 'equivalent', 'note': 'Synthetic mapping',
        }])
        write_table(root, 'law/special_law_detection.jsonl', [{
            **common('SL:TEST', tier=None), 'law': 'Synthetic Special Act',
            'signals': ['synthetic signal'], 'action': 'Flag for officer review',
        }])
        write_table(root, 'procedure/procedure_rules.jsonl', [{
            **common('PR:BNSS:TEST', tier='B'), 'step': 'Perform the synthetic step',
            'legal_basis': 'BNSS:TEST', 'trigger': {'type': 'always', 'value': True},
            'deadline': None, 'responsible_rank': None,
            'proof_of_completion': ['Synthetic record'], 'mandatory': True,
        }])
        write_table(root, 'procedure/evidence_requirements.jsonl', [{
            **common('ER:BSA:TEST', tier='B'), 'applies_when': 'Synthetic evidence is relied on',
            'requirement': 'Produce the synthetic certificate', 'legal_basis': 'BSA:TEST',
            'applies_to_elements': ['EL:BNS:TEST:1'],
        }])
        write_table(root, 'fir/fir_fields.jsonl', [{
            **common('FIR:F01', tier=None), 'order': 1, 'field': 'Synthetic field',
            'subfields': [], 'required': True, 'filled_from': 'Synthetic claim',
            'if_missing': 'Ask the synthetic question',
        }])
        write_table(root, 'fir/drafting_rules.jsonl', [{
            **common('DR:TEST', tier=None), 'rule': 'Attribute synthetic statements',
            'example_good': 'The reporter states ...', 'example_bad': 'It happened ...',
        }])
        write_table(root, 'fir/missing_info.jsonl', [{
            **common('MI:TEST', tier='B'), 'offence_group': 'Test theft',
            'applies_to': [PROVISION_ID], 'ask': 'What was taken?',
            'why': 'Required for the synthetic element',
        }])
        write_table(root, 'interpretation/judgments.jsonl', [{
            **common('JD:TEST:2026:1', tier='B'), 'citation': 'Synthetic Court 2026',
            'url': 'https://official.example.test/judgment', 'provisions': [PROVISION_ID],
            'old_provisions': ['IPC:TEST'], 'elements': ['EL:BNS:TEST:1'],
            'holding_summary': 'Synthetic holding summary.', 'key_paragraphs': ['1'],
        }])
        write_table(root, 'language/glossary.jsonl', [{
            **common('GL:TEST', tier=None), 'en': 'synthetic theft', 'hi': ['परीक्षण'],
            'gu': ['પરીક્ષણ'], 'transliterations': [], 'note': 'Synthetic term',
        }])
        case_file = root / 'cases/files/HC-1.txt'
        case_file.write_text('A fully de-identified synthetic example.', encoding='utf-8')
        write_table(root, 'cases/historical_cases.jsonl', [{
            'case_id': 'HC-0001', 'year': 2020, 'documents': ['cases/files/HC-1.txt'],
            'summary': 'A fully de-identified synthetic example.', 'old_sections': ['IPC:TEST'],
            'mapped_sections': [PROVISION_ID], 'sections_confirmed_by_expert': False,
            'outcome': 'chargesheeted', 'de_identified': True,
        }])
        write_table(root, 'tests/golden_cases.jsonl', [{
            'case_id': 'GT-TEST-01', 'facts': ['A synthetic fact.'],
            'offence_date': '2026-10-05',
            'expected_sections': [{
                'provision': PROVISION_ID, 'status': 'possible',
                'elements': {'EL:BNS:TEST:1': 'reported'},
            }],
            'expected_withheld': [], 'expected_questions': [],
            'expected_steps': ['PR:BNSS:TEST'], 'written_by': 'Test author',
            'checked_by': None,
        }])


class SchemaAndIOTests(KBTestCase):
    def test_scaffold_and_registry_are_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            self.assertEqual(json.loads((root / 'RELEASE.json').read_text())['kb_version'], 'kb_test')
            self.assertTrue((root / 'reports/frequency_analysis.csv').is_file())
            self.assertEqual(set(REGISTRY), {
                path.relative_to(root).as_posix() for path in root.rglob('*.jsonl')
            })

    def test_strict_schema_and_jsonl_errors(self):
        row = {
            **common(PROVISION_ID),
            'act': 'BNS', 'section': 'TEST', 'subsection': '1', 'title': 'Test',
            'kind': 'offence', 'text': STATUTE_TEXT, 'unexpected': True,
        }
        with self.assertRaises(ValidationError):
            ProvisionRow.model_validate(row)
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            path = root / 'law/provisions.jsonl'
            path.write_text('{not json}\n', encoding='utf-8')
            with self.assertRaises(JSONLValidationError) as caught:
                load_table(root, 'law/provisions.jsonl')
            self.assertEqual(caught.exception.line, 1)


class PipelineTests(KBTestCase):
    def test_reviewed_statute_import_checks_source_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            self.add_text_source(root)
            path = root / extract_sources(root)[SOURCE_ID]
            payload = path.read_bytes()
            start = payload.decode().index(STATUTE_TEXT)
            manifest = Path(folder) / 'boundaries.json'
            manifest.write_text(json.dumps({
                'act': 'BNS', 'source_id': SOURCE_ID,
                'extracted_sha256': hashlib.sha256(payload).hexdigest(),
                'provisions': [{
                    'id': PROVISION_ID, 'section': 'TEST', 'subsection': '1', 'title': 'Synthetic test',
                    'kind': 'offence', 'locator': 's.TEST(1)', 'effective_from': '2024-07-01',
                    'body': {'start': start, 'end': start + len(STATUTE_TEXT)},
                }],
            }), encoding='utf-8')
            self.assertEqual(import_statute(root, manifest), 1)
            self.assertEqual(import_statute(root, manifest), 0)
            row, = load_table(root, 'law/provisions.jsonl')
            self.assertEqual((row.text, row.status), (STATUTE_TEXT, 'draft'))
            path.write_bytes(payload + b'changed')
            with self.assertRaises(PipelineError):
                import_statute(root, manifest)

    def test_source_checksum_extraction_chunks_and_deidentification(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            original, source = self.add_text_source(root)
            self.assertEqual(source['sha256'], hashlib.sha256(original.read_bytes()).hexdigest())
            self.assertEqual(source['url'], 'https://official.example.test/statute.txt')
            extracted = extract_sources(root)
            self.assertIn(STATUTE_TEXT, (root / extracted[SOURCE_ID]).read_text(encoding='utf-8'))
            self.write_minimal_tables(root)
            chunks = generate_chunks(root)
            self.assertEqual([chunk['chunk_id'] for chunk in chunks], ['CH:' + PROVISION_ID])
            self.assertEqual(load_table(root, 'corpus/chunks.jsonl')[0].text, STATUTE_TEXT)

            raw = 'Name: Asha Patel\nPhone: 9876543210\nEmail: asha@example.com\n'
            cleaned, counts = deidentify_text(raw)
            self.assertNotIn('Asha Patel', cleaned)
            self.assertNotIn('9876543210', cleaned)
            self.assertNotIn('asha@example.com', cleaned)
            self.assertIn('⟦NAME001⟧', cleaned)
            self.assertEqual(counts, {'EMAIL': 1, 'NAME': 1, 'PHONE': 1})
            self.assertNotIn('Asha Patel', json.dumps(counts))

    def test_frequency_release_and_deterministic_draft_package(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            self.add_text_source(root)
            self.write_minimal_tables(root)
            case_file = root / 'cases/files/HC-1.txt'
            case_file.write_text('A de-identified example.', encoding='utf-8')
            write_table(root, 'cases/historical_cases.jsonl', [{
                'case_id': 'HC-0001', 'year': 2020,
                'documents': ['cases/files/HC-1.txt'],
                'summary': 'A de-identified example.', 'old_sections': ['IPC:379'],
                'mapped_sections': [PROVISION_ID], 'sections_confirmed_by_expert': False,
                'outcome': 'chargesheeted', 'de_identified': True,
            }])
            frequency = generate_frequency_analysis(root)
            self.assertEqual(frequency, [{'offence': PROVISION_ID, 'count': 1, 'share': 1.0}])
            generate_chunks(root)
            release = build_release(root, 'kb_test')
            self.assertEqual(release['counts']['law/provisions.jsonl'], 1)
            self.assertIn('law/provisions.jsonl', release['checksums'])

            first = Path(folder) / 'first.zip'
            second = Path(folder) / 'second.zip'
            package_kb(root, first, allow_incomplete=True)
            package_kb(root, second, allow_incomplete=True)
            self.assertEqual(first.read_bytes(), second.read_bytes())


class ValidationTests(KBTestCase):
    @staticmethod
    def codes(report):
        return {finding.code for finding in report.findings}

    def test_complete_synthetic_kb_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            self.write_complete_synthetic_kb(root)
            report = build_kb(root, 'kb_test')
            self.assertTrue(report.ok, report.to_json())
            self.assertEqual(report.counts['error'], 0)
            self.assertEqual(load_table(root, 'corpus/chunks.jsonl')[0].kind, 'statute')

    def test_unlisted_case_file_cannot_be_packaged_even_in_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            (root / 'cases/files/unreviewed.txt').write_text('Name: Test Person', encoding='utf-8')
            build_release(root)
            with self.assertRaisesRegex(PipelineError, 'privacy'):
                package_kb(root, allow_incomplete=True)

    def test_validation_fails_closed_for_citation_link_privacy_and_checksum(self):
        from spandan.kb.validate import validate_kb

        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            self.write_complete_synthetic_kb(root)
            build_kb(root, 'kb_test')

            element = load_table(root, 'law/elements.jsonl')[0].model_dump(mode='json')
            element['provision'] = 'BNS:MISSING'
            element['sources'] = [{'source_id': 'SRC-MISSING', 'locator': 's.1'}]
            write_table(root, 'law/elements.jsonl', [element])
            (root / 'cases/files/HC-1.txt').write_text(
                'Name: Asha Patel\nEmail: asha@example.com\n', encoding='utf-8',
            )
            (root / 'sources/files/SRC-BNS-TEST.txt').write_text('tampered', encoding='utf-8')

            report = validate_kb(root)
            self.assertFalse(report.ok)
            self.assertTrue({
                'citation.unknown_source', 'link.unknown_provision', 'privacy.identifier',
                'source.checksum_mismatch', 'release.checksum_mismatch',
            } <= self.codes(report), report.to_json())


if __name__ == '__main__':
    unittest.main()
