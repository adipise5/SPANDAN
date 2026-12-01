"""v6 generic reader: sentences, grounded answers, trust, fusion with the rules, the pipeline node.

All inputs are fictional (the demo FIRs and short made-up passages); the model is scripted."""

import json
import tempfile
import unittest
from pathlib import Path

from spandan import checklist as K
from spandan import reader as R
from spandan.brief import extract_fields
from spandan.pipeline import route

ROOT = Path(__file__).resolve().parents[1]
DRUNK = (ROOT / 'demo' / '7_v2_brief' / 'fir_B_drunk_driving.txt').read_text(encoding='utf-8')
THEFT = (ROOT / 'demo' / '7_v2_brief' / 'fir_A_motorcycle_theft.txt').read_text(encoding='utf-8')


def tables():
    out = {}
    for name in ('law/schedule.jsonl', 'law/provisions.jsonl', 'law/elements.jsonl'):
        out[name] = [json.loads(line) for line in (ROOT / 'kb' / name).read_text(encoding='utf-8').splitlines() if line]
    return out


TABLES = tables()


def scripted(answers):
    """ask() that answers {fact question prefix: (answer, sentence number)}; anything else is not stated."""
    def ask(instruction, data, schema=None):
        for prefix, (answer, n) in answers.items():
            if data.get('question', '').startswith(prefix):
                return {'english': '', 'answer': answer, 'sentence': n}
        return {'english': '', 'answer': 'not_stated', 'sentence': 0}
    return ask


def situation(text, readings=None, cues=True, answers=None, mode='fill'):
    fields = extract_fields(text, 'fir.txt')
    cited, _ = K.all_sections(fields, text)
    docs = [{'id': 'fir', 'name': 'fir.txt', 'kind': 'complaint', 'text': text}]
    return K.evaluate(docs, fields, cited, TABLES, readings=readings, cues=cues, answers=answers, reader_mode=mode)


class SentenceTests(unittest.TestCase):
    def test_abbreviations_do_not_end_a_sentence(self):
        text = 'આરોપીએ મો.સા. પીધેલ હાલતમાં ચલાવેલ. બીજું વાક્ય અહીં છે.'
        parts = [s['text'] for s in R.sentences([{'id': 'd', 'text': text}])]
        self.assertEqual(len(parts), 2)
        self.assertIn('મો.સા.', parts[0])

    def test_units_from_the_app_keep_their_english(self):
        doc = {'id': 'd', 'units': [{'text': 'આરોપી પકડાઇ ગયેલ છે અને પોલીસે અટક કરેલ છે', 'english': 'The accused was caught.'}]}
        [s] = R.sentences([doc])
        self.assertEqual(R._shown(s), 'The accused was caught.')


class GroundingTests(unittest.TestCase):
    def test_a_yes_quotes_the_sentence_the_model_pointed_at(self):
        docs = [{'id': 'fir', 'name': 'FIR', 'text': DRUNK}]
        index = R.Index(R.sentences(docs))
        reading = R.read_facts(docs, scripted({'Was the accused drunk': ('yes', 1)}), only=['alcohol'])
        picked = index.top(R.FACTS['alcohol'][0] + ' ' + R.FACTS['alcohol'][2])
        self.assertEqual(reading['alcohol']['answer'], 'yes')
        self.assertEqual(reading['alcohol']['quote'], index.sents[picked[0]]['text'])
        self.assertIn(reading['alcohol']['quote'], ' '.join(DRUNK.split()))

    def test_a_yes_without_its_sentence_is_not_used(self):
        docs = [{'id': 'fir', 'text': DRUNK}]
        reading = R.read_facts(docs, scripted({'Was the accused drunk': ('yes', 0)}), only=['alcohol'])
        self.assertEqual(reading['alcohol']['answer'], 'not_stated')

    def test_a_model_failure_is_an_abstention(self):
        def broken(*_):
            raise RuntimeError('model down')
        reading = R.read_facts([{'id': 'fir', 'text': DRUNK}], broken, only=['alcohol'])
        self.assertEqual(reading['alcohol']['answer'], 'error')


class FusionTests(unittest.TestCase):
    def test_in_fill_mode_the_model_leaves_what_the_rules_read_alone(self):
        base = situation(THEFT)['situation']
        readings = {'weapon_used': {'answer': 'yes', 'quote': 'x', 'trust': 'auto'}}
        self.assertEqual(situation(THEFT, readings)['situation']['weapon_used'], base['weapon_used'])

    def test_a_trusted_reading_replaces_the_phrase_lists_but_not_the_form_or_sections(self):
        base = situation(THEFT)['situation']
        self.assertEqual(base['weapon_used']['source'], 'text')
        readings = {'weapon_used': {'answer': 'yes', 'quote': 'x', 'trust': 'auto'},
                    'vehicle_involved': {'answer': 'no', 'trust': 'auto'}}
        sit = situation(THEFT, readings, mode='calibrated')['situation']
        self.assertTrue(sit['weapon_used']['value'])
        self.assertEqual(sit['weapon_used']['source'], 'model')
        if base['vehicle_involved']['source'] in ('form', 'section'):
            self.assertTrue(sit['vehicle_involved']['value'])  # the form wins

    def test_an_untrusted_disagreement_becomes_a_question_with_the_quote(self):
        text = ('ફરીયાદી:- રમેશભાઇ પટેલ\n\nઆરોપી:- અજાણ્યો ઇસમ\n\nમારી બહેન ગુમ થયેલ છે અને કોઇ ભાળ મળેલ નથી.')
        readings = {'victim_minor': {'answer': 'yes', 'quote': 'મારી બહેન ગુમ થયેલ છે', 'trust': 'suggest'}}
        result = situation(text, readings)
        fact = result['situation']['victim_minor']
        self.assertIsNone(fact['value'])
        self.assertEqual(fact['source'], 'model_suggests')
        [q] = [q for q in result['questions'] if q['feature'] == 'victim_minor']
        self.assertTrue(q['suggested'])
        self.assertEqual(q['quote'], 'મારી બહેન ગુમ થયેલ છે')

    def test_an_untrusted_agreement_changes_nothing(self):
        base = situation(DRUNK)['situation']
        readings = {'alcohol': {'answer': 'yes', 'trust': 'suggest'}}
        self.assertEqual(situation(DRUNK, readings)['situation']['alcohol'], base['alcohol'])

    def test_the_officer_answer_overrides_the_model(self):
        readings = {'weapon_used': {'answer': 'yes', 'trust': 'auto'}}
        sit = situation(THEFT, readings, answers={'weapon_used': False}, mode='calibrated')['situation']
        self.assertIs(sit['weapon_used']['value'], False)
        self.assertEqual(sit['weapon_used']['source'], 'officer')

    def test_phrase_lists_can_be_switched_off(self):
        on, off = situation(DRUNK)['situation'], situation(DRUNK, cues=False)['situation']
        self.assertTrue(any(v['source'] == 'text' and v['value'] for v in on.values()))
        self.assertFalse(any(v['source'] == 'text' and v['value'] for v in off.values()))

    def test_a_done_reading_marks_a_step_done_with_its_quote(self):
        fields = extract_fields(THEFT, 'fir.txt')
        cited, _ = K.all_sections(fields, THEFT)
        docs = [{'id': 'fir', 'kind': 'complaint', 'text': THEFT}]
        result = K.evaluate(docs, fields, cited, TABLES,
                            done_readings={'CCTV': {'answer': 'yes', 'quote': 'ફુટેજ મેળવેલ', 'doc': 'fir'}})
        [item] = [i for i in result['items'] if i['id'] == 'CCTV']
        self.assertEqual(item['status'], 'done')
        self.assertEqual(item['done_in_record']['source'], 'model')


class TrustFileTests(unittest.TestCase):
    def test_the_trust_table_holds_only_counts_and_decisions(self):
        table = R.trust_table()
        if not table:
            self.skipTest('no trust table calibrated yet')
        for fact, entry in table['facts'].items():
            self.assertIn(fact, R.FACTS)
            self.assertIn(entry['yes'], ('auto', 'suggest'))
            self.assertIn(entry['no'], ('auto', 'suggest'))


class NodeTests(unittest.TestCase):
    def test_route_reads_the_case_right_after_the_brief(self):
        summary = {'briefed': True, 'reading_queued': True, 'text_queued': 3, 'claims_queued': 0}
        self.assertEqual(route(summary), 'read_case')
        self.assertEqual(route({**summary, 'briefed': False}), 'brief')

    def test_the_case_reader_saves_a_reading_the_checklist_uses(self):
        from spandan.brief_api import case_checklist, make_brief
        from spandan.component3_api import get_record
        from spandan.component3_api import install as install_guidance
        from spandan.intake import segment
        from spandan.investigation import install as install_investigation
        from spandan.store import Store

        class Models:
            b = 'scripted-b'

            def inventory(self):
                return {'scripted-b': 'digest'}

            def chat(self, model, role, instruction, data, schema, trace, inventory, budget=0):
                trace.append({'role': role})
                answer = 'yes' if data.get('question', '').startswith('Was a weapon') else 'not_stated'
                return schema(english='', answer=answer, sentence=1 if answer == 'yes' else 0)

        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'db.sqlite3')
            with store.connection() as conn:
                install_guidance(conn)
                install_investigation(conn)
            blocks = [(None, THEFT)]
            case_id = store.create('fir.txt', THEFT.encode(), 'CASE-1', 'auto', 'en', blocks, segment(blocks))
            make_brief(store, case_id, lambda: TABLES)
            with store.connection() as conn:
                self.assertTrue(R.reading_queued(conn, case_id))
            self.assertEqual(R.CaseReader(Models()).advance(store, case_id), 1)
            with store.connection() as conn:
                self.assertFalse(R.reading_queued(conn, case_id))
                reading = R.latest_reading(conn, case_id)
                self.assertEqual(reading['calls'], len(reading['asked']))
                result = case_checklist(conn, case_id, get_record(conn, case_id, 'case_brief'))
            self.assertEqual(result['reading']['status'], 'current')
            self.assertFalse(result['reading']['trusted'])  # the table was not measured on this model
            # fill mode: the rules read the weapon fact from the text, so the model is not even asked about it
            self.assertEqual(result['situation']['weapon_used']['source'], 'text')
            self.assertNotIn('weapon_used', reading['asked'])
            self.assertEqual(reading['mode'], 'fill')


if __name__ == '__main__':
    unittest.main()
