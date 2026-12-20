"""v8.1-v8.4: speaker and party-role anchors, name and object anchors, the targeted role question, and the
measurement harness (version runner summary, blind annotation sheet, held-out injectors)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from spandan import entities, rules
from spandan.rules import Masker
from spandan.validation import Validator
from test_component import FixedModels

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bench'))
import blind_sheet  # noqa: E402
import compare_versions  # noqa: E402
from spandan_bench import inject_heldout  # noqa: E402


def failed(source, english, language=None):
    return {c['name'] for c in rules.check_anchors(source, english, language) if not c['ok']}


class RoleAnchorTests(unittest.TestCase):
    def test_speaker_changes_are_held(self):
        self.assertIn('Speaker kept', failed('મેં તેમનો ચહેરો જોયો ન હતો.', 'He did not see their faces.'))
        self.assertIn('Speaker kept', failed('मेरी पत्नी ने बताया कि वह आया था।', 'His wife said that he had come.'))
        self.assertNotIn('Speaker kept', failed('મેં તેમનો ચહેરો જોયો ન હતો.', 'I did not see their faces.'))
        # Gujarati drops the subject: the English may have more first person, never fewer.
        self.assertNotIn('Speaker kept', failed('બજારમાંથી ઘરે આવતો હતો.', 'I was coming home from the market.'))

    def test_a_verb_that_looks_like_my_is_not_first_person(self):
        self.assertEqual(rules.first_person('આરોપીએ જાનથી મારી નાખવાની ધમકી આપી હતી.'), 0)
        self.assertEqual(rules.first_person('મારી પત્નીએ કહ્યું.'), 1)

    def test_party_roles_are_kept(self):
        source = 'આરોપી પાસે છરી હતી.'
        self.assertIn('Party roles kept', failed(source, 'The complainant had a knife.'))
        self.assertNotIn('Party roles kept', failed(source, 'The accused had a knife.'))
        self.assertNotIn('Party roles kept', failed('He accused me of theft.', 'He accused me of theft.'))

    def test_romanised_and_code_mixed_roles_excuse_the_english_role(self):
        self.assertNotIn('Party roles kept', failed('fariyaadeene saaravaar maate davaakhaane laee gayaa.',
                                                    'The complainant was taken to hospital.'))

    def test_other_languages_use_their_pack(self):
        self.assertIn('Speaker kept', failed('நான் ஒரு சிவப்பு காரைப் பார்த்தேன்.', 'He saw a red car.', 'ta'))
        self.assertNotIn('Speaker kept', failed('நான் ஒரு சிவப்பு காரைப் பார்த்தேன்.', 'I saw a red car.', 'ta'))


class EntityTests(unittest.TestCase):
    def test_names_must_sound_like_the_source(self):
        source = 'મારા પાડોશી રમેશભાઈએ મને કહ્યું.'
        self.assertIn('Names match the source', failed(source, 'My neighbour Mahesh told me.'))
        self.assertNotIn('Names match the source', failed(source, 'My neighbour Rameshbhai told me.'))
        self.assertNotIn('Names match the source', failed('આરોપી સુરેશ પટેલ અમદાવાદ ગયો.',
                                                          'The accused Suresh Patel went to Ahmedabad.'))
        self.assertFalse(entities.sounds_like('Rajesh', 'રમેશ'))

    def test_titles_and_form_words_are_not_names(self):
        self.assertEqual(entities.english_names('He was taken to the Government Hospital by Police Constable.'), [])

    def test_objects_in_the_lexicon_are_kept(self):
        self.assertIn('Objects and places kept', failed('તેઓ મોટર સાયકલ પર આવ્યા.', 'They came on a car.'))
        self.assertNotIn('Objects and places kept', failed('તેઓ મોટર સાયકલ પર આવ્યા.', 'They came on a motorcycle.'))
        self.assertNotIn('Objects and places kept', failed('ઇસમે મને ફોન કર્યો હતો.', 'A person had called me.'))
        self.assertNotIn('Objects and places kept', failed('ઘરેણાં ગુમ થયા.', 'The jewellery went missing.'))


class RoleQuestionTests(unittest.TestCase):
    SOURCE = 'આરોપીએ ફરિયાદીને માર માર્યો.'

    def run_case(self, english, answers):
        class Models(FixedModels):
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                if role == 'Role question':
                    trace.append({'role': role})
                    return schema.model_validate({'answers': answers})
                if role.startswith('Frame '):
                    trace.append({'role': role})
                    return schema.model_validate({'ambiguous': False, 'statements': [
                        {'evidence': data['passage'], 'speaker': None, 'evidentiality': 'direct',
                         'polarity': 'affirmed', 'tense': 'past', 'actor': english.split(' hit ')[0], 'act': 'hit',
                         'object': english.split(' hit ')[1].rstrip('.'), 'quantity': None, 'certainty': None,
                         'time': None, 'place': None, 'manner': None}]})
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        passage = {'id': 'H01', 'effective_source': self.SOURCE, 'start': 0, 'end': len(self.SOURCE), 'page': None,
                   'document_hash': 'synthetic', 'language_override': 'gu'}
        return Validator(Models(a=english)).check(passage, Masker([self.SOURCE]), [], 'en')

    def test_swapped_roles_that_every_rule_passes_are_held(self):
        swapped = 'The complainant hit the accused.'  # both roles present: the v8.1 rule cannot see the swap
        self.assertNotIn('Party roles kept', failed(self.SOURCE, swapped))
        answer = [{'act': 'hit', 'actor_quote': 'આરોપીએ', 'target_quote': 'ફરિયાદીને'}]
        result = self.run_case(swapped, answer)
        checks = {c['name']: c for a in result['attempts'] for c in a['checks']}
        self.assertFalse(checks['Role question']['ok'])
        self.assertNotEqual(result['verdict'], 'pass')
        self.assertEqual(self.run_case('The accused hit the complainant.', answer)['verdict'], 'pass')

    def test_answers_that_do_not_quote_the_source_decide_nothing(self):
        result = self.run_case('The complainant hit the accused.',
                               [{'act': 'hit', 'actor_quote': 'the accused', 'target_quote': None}])
        checks = {c['name']: c for a in result['attempts'] for c in a['checks']}
        self.assertTrue(checks['Role question']['ok'])
        self.assertEqual(checks['Role question']['compared'], 0)

    def test_the_question_can_be_switched_off_for_ablation(self):
        with mock.patch.dict(os.environ, {'SPANDAN_ROLE_QUESTION': '0'}):
            result = self.run_case('The complainant hit the accused.',
                                   [{'act': 'hit', 'actor_quote': 'આરોપીએ', 'target_quote': 'ફરિયાદીને'}])
        self.assertNotIn('Role question', {c['name'] for a in result['attempts'] for c in a['checks']})


class HarnessTests(unittest.TestCase):
    def test_version_summary_counts_only(self):
        rows = [{'doc': 'D1', 'released': True, 'verdict': 'pass', 'slot': 'statement', 'seconds': 2.0},
                {'doc': 'D1', 'released': False, 'verdict': 'clarify', 'slot': 'actor', 'seconds': 4.0,
                 'repair_rounds': 1}]
        summary = compare_versions.summarise('v8', rows)
        self.assertEqual((summary['released'], summary['held_for_officer'], summary['repaired']), (1, 1, 1))
        self.assertEqual(summary['held_by_slot'], {'actor': 1})

    def test_blind_sheet_hides_versions_and_expands_back(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            passages = folder / 'p.jsonl'
            passages.write_text(json.dumps({'doc': 'D1', 'id': 'P1', 'lang': 'gu', 'source': 'x'}) + '\n')
            outputs = []
            for config, english in (('v7', 'Same English.'), ('v8', 'Same English.'), ('v6', 'Other English.')):
                path = folder / f'{config}.jsonl'
                path.write_text(json.dumps({'config': config, 'doc': 'D1', 'id': 'P1', 'english': english,
                                            'released': True}) + '\n')
                outputs.append(str(path))
            made = blind_sheet.make(outputs, passages, 'salt', folder / 'annotation')
            self.assertEqual(made, {'items': 2, 'released_rows': 3})
            sheet = [json.loads(line) for line in (folder / 'annotation' / 'sheet.jsonl').read_text().splitlines()]
            self.assertNotIn('config', json.dumps(sheet))
            labels = folder / 'labels_A.jsonl'
            labels.write_text(''.join(json.dumps({'item': row['item'], 'critical': row['english'] == 'Other English.',
                                                  'types': []}) + '\n' for row in sheet))
            blind_sheet.expand(labels, folder / 'annotation' / 'key.json', folder / 'by_config.jsonl')
            rows = {r['config']: r['critical'] for r in map(json.loads, (folder / 'by_config.jsonl').read_text().splitlines())}
            self.assertEqual(rows, {'v6': True, 'v7': False, 'v8': False})

    def test_heldout_injectors_are_deterministic_and_differ_from_dev(self):
        items = [{'doc': 'D', 'id': 'P', 'lang': 'gu', 'source': 's', 'english': 'My neighbour Rameshbhai told me.'}]
        first = list(inject_heldout.inject_all(items))
        self.assertEqual(first, list(inject_heldout.inject_all(items)))
        self.assertEqual({c['error_type']: c['english'] for c in first},
                         {'speaker': 'My neighbour Rameshbhai told him.', 'entity': 'My neighbour Rajeshbhai told me.'})


if __name__ == '__main__':
    unittest.main()
