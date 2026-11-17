"""Draft rule rows for the SPANDAN KB: element checklists, FIR template, drafting rules, missing-information
questions, procedure steps and a police glossary.

Every row is drafted from the cited section of the Act, has status 'draft' and needs legal review before it
can be approved. Element statements are written as plain facts that a complainant's quote can support,
because the analysis checks each element against verified claim quotes with an entailment model.

    python kb/authoring/draft_rules.py OUT_DIR    # writes one JSONL file per table, then use kb import-rows
"""

import json
import sys
from pathlib import Path

DRAFTED_BY = 'SPANDAN project team (AI-assisted draft), pending legal review'
FROM = '2024-07-01'


def base(identifier, source, locator, tier=1):
    return {'id': identifier, 'version': 1, 'effective_from': FROM, 'effective_to': None,
            'sources': [{'source_id': source, 'locator': locator}], 'authority_tier': tier,
            'status': 'draft', 'tier': 'B', 'drafted_by': DRAFTED_BY}


# (section, [(element, must_be, inference_basis or None, evidence hint, question if missing)])
INTENT = 'reported_or_inferred'
OFFENCES = {
    '74': [('Assault or criminal force was used on a woman', 'reported', None,
            'Victim or witness statement describing the act', 'What exactly did the accused do to the woman?'),
           ('The accused intended or knew it was likely to outrage her modesty', INTENT,
            'The nature of the act, the body part touched and the words used', 'Statement on the nature of the act',
            'What did the accused say or do that shows the intention?')],
    '103': [('A person died', 'reported', None, 'Inquest panchnama, post-mortem report', 'Has the death been confirmed?'),
            ('The death was caused by an act of the accused', 'reported', None, 'Eyewitness account, post-mortem',
             'Who caused the injuries that led to the death?'),
            ('The act was done with the intention of causing death or an injury sufficient to cause death', INTENT,
             'The weapon used, the part of the body attacked and the force used', 'Weapon seizure, injury report',
             'What weapon was used and where was the victim struck?')],
    '106': [('A person died', 'reported', None, 'Inquest panchnama, post-mortem report', 'Has the death been confirmed?'),
            ('The death was caused by a rash or negligent act of the accused', 'reported', None,
             'Spot panchnama, eyewitness account', 'What rash or careless act caused the death?')],
    '109': [('The accused did an act aimed at causing the death of a person', 'reported', None,
             'Victim and eyewitness statements', 'What exactly did the accused do to the victim?'),
            ('The act was done with the intention or knowledge that it could cause death', INTENT,
             'The weapon used, the part of the body attacked and words such as threats to kill',
             'Weapon seizure, medical certificate', 'What weapon was used and where was the victim struck?')],
    '115': [('The accused caused bodily pain, injury or illness to a person', 'reported', None,
             'Victim statement, medical certificate', 'What injury or pain did the victim suffer?'),
            ('The accused did it intentionally or knowing it was likely to cause hurt', INTENT,
             'A deliberate blow, kick or push', 'Victim and witness statements', 'How did the accused cause the hurt?')],
    '117': [('The accused caused grievous hurt to a person, such as a fracture, loss of sight or hearing, '
             'permanent disfigurement, or hurt that endangered life or caused severe pain for fifteen days',
             'reported', None, 'Medical certificate stating the injury is grievous', 'What did the doctor certify?'),
            ('The accused did it intentionally or knowing it was likely to cause grievous hurt', INTENT,
             'The weapon and the force used', 'Victim and witness statements', 'How was the injury caused?')],
    '118': [('The accused caused hurt or grievous hurt to a person', 'reported', None,
             'Victim statement, medical certificate', 'What injury did the victim suffer?'),
            ('The hurt was caused with a weapon or dangerous means such as a knife, stick, firearm, fire, '
             'poison, acid or explosive', 'reported', None, 'Weapon seizure panchnama, medical certificate',
             'What weapon or object was used?')],
    '121': [('The accused caused hurt or grievous hurt to a public servant', 'reported', None,
             'Statement of the public servant, medical certificate', 'What injury did the public servant suffer?'),
            ('The public servant was carrying out official duty at the time', 'reported', None,
             'Duty roster, station diary entry', 'What duty was the public servant performing?'),
            ('The accused acted to stop the duty or because of it', INTENT,
             'Words or conduct of the accused during the official act', 'Witness statements',
             'Why did the accused attack the public servant?')],
    '125': [('The accused did an act rashly or negligently', 'reported', None, 'Witness statements, spot panchnama',
             'What did the accused do?'),
            ('The act endangered human life or the personal safety of others', 'reported', None,
             'Spot panchnama, witness statements', 'Who was put in danger and how?')],
    '126': [('The accused deliberately obstructed a person', 'reported', None, 'Victim statement',
             'How did the accused obstruct the person?'),
            ('The obstruction stopped the person going where they had a right to go', 'reported', None,
             'Victim and witness statements', 'Where was the person prevented from going?')],
    '127': [('The accused restrained a person', 'reported', None, 'Victim statement', 'How was the person restrained?'),
            ('The person was kept from going beyond certain limits', 'reported', None, 'Spot panchnama',
             'Where was the person confined and for how long?')],
    '131': [('The accused used force on a person or made a gesture that made them fear force', 'reported', None,
             'Victim and witness statements', 'What force or gesture did the accused use?')],
    '137': [('A child or a person of unsound mind was taken or enticed away from their lawful guardian', 'reported', None,
             'Guardian statement, proof of age', 'Who was taken, and from whose care?'),
            ('The guardian did not consent', 'reported', None, 'Guardian statement', 'Did the guardian agree to it?')],
    '189': [('Five or more persons were assembled', 'reported', None, 'Witness statements, video',
             'How many people were present?'),
            ('The assembly had a common object such as committing an offence, resisting the law or using force',
             INTENT, 'Weapons carried, slogans and acts of the group', 'Witness statements',
             'What was the group trying to do?'),
            ('The accused intentionally joined or stayed in the assembly', 'reported', None, 'Identification by witnesses',
             'Was the accused part of the group?')],
    '191': [('Force or violence was used by an unlawful assembly or a member of it', 'reported', None,
             'Witness statements, injury reports, video', 'What force or violence did the group use?'),
            ('The force was used in carrying out the common object of the assembly', INTENT,
             'The acts of the group together', 'Witness statements', 'What was the group trying to achieve?')],
    '223': [('A public servant lawfully issued an order directing people to do or not do something', 'reported', None,
             'Copy of the notification or order', 'Which order was issued, by whom and when?'),
            ('The accused knew of the order', INTENT, 'The order was published or announced locally',
             'Publication record', 'How was the order made known?'),
            ('The accused disobeyed the order', 'reported', None, 'Witness statements, spot panchnama',
             'What did the accused do against the order?'),
            ('The disobedience caused or risked obstruction, annoyance, injury or danger to life, health or safety',
             'reported', None, 'Spot panchnama', 'What harm or risk did the disobedience cause?')],
    '281': [('The accused drove a vehicle or rode on a public way', 'reported', None,
             'Vehicle registration, driving licence, spot panchnama', 'Who was driving and on which road?'),
            ('The driving was so rash or negligent that it endangered human life or was likely to cause hurt',
             'reported', None, 'Witness statements, spot panchnama, vehicle inspection',
             'How was the vehicle being driven?')],
    '296': [('The accused did an obscene act or sang or spoke obscene words in or near a public place', 'reported', None,
             'Witness statements', 'What act or words were used, and where?'),
            ('It annoyed other people', 'reported', None, 'Witness statements', 'Who was annoyed by it?')],
    '303': [('Movable property was moved or taken away', 'reported', None, 'Complainant statement, list of property',
             'What property was taken?'),
            ('The property was in another person’s possession', 'reported', None, 'Proof of ownership or possession',
             'Whose possession was the property in?'),
            ('The property was taken without that person’s consent', 'reported', None, 'Complainant statement',
             'Did the owner allow anyone to take it?'),
            ('The property was taken dishonestly', INTENT,
             'Taking without consent, concealment, flight or sale of the property', 'Recovery panchnama',
             'What shows the taker meant to keep it?')],
    '304': [('Property was suddenly, quickly or forcibly seized from a person or from their possession', 'reported', None,
             'Victim statement', 'How was the property taken from the person?'),
            ('The property was taken without consent and dishonestly', INTENT, 'Flight with the property',
             'Victim statement', 'Did the person agree to give it?')],
    '305': [('A theft was committed', 'reported', None, 'Complainant statement', 'What was stolen?'),
            ('The theft happened in a dwelling house, a building used to keep property, a means of transport or a '
             'place of worship', 'reported', None, 'Spot panchnama', 'Where exactly did the theft happen?')],
    '308': [('The accused deliberately put a person in fear of injury', 'reported', None, 'Victim statement',
             'What threat did the accused make?'),
            ('The fear made the person hand over property, money or a valuable security', 'reported', None,
             'Victim statement, transaction records', 'What was handed over because of the threat?')],
    '309': [('Theft or extortion was committed', 'reported', None, 'Victim statement', 'What was taken?'),
            ('The offender caused or attempted to cause death, hurt or restraint, or fear of it, to commit it or '
             'carry away the property', 'reported', None, 'Victim statement, medical certificate',
             'Was force used or threatened?')],
    '310': [('Robbery was committed or attempted', 'reported', None, 'Victim statement', 'What was taken and how?'),
            ('Five or more persons together committed or attempted it', 'reported', None, 'Witness statements',
             'How many offenders were involved?')],
    '316': [('Property was entrusted to the accused or placed under their control', 'reported', None,
             'Agreement, receipt or witness to the entrustment', 'What property was entrusted, and how?'),
            ('The accused dishonestly misused, kept, used or disposed of the property', INTENT,
             'Refusal to return, sale or use against the terms of the trust', 'Account statements',
             'What did the accused do with the property?')],
    '318': [('The accused deceived the person', 'reported', None, 'Complainant statement, messages',
             'What false statement or trick was used?'),
            ('Because of the deceit the person handed over property or did something they would not otherwise do',
             'reported', None, 'Transaction records', 'What did the person hand over or do?'),
            ('The accused acted fraudulently or dishonestly', INTENT, 'The false representation and the gain obtained',
             'Bank records', 'What did the accused gain?')],
    '324': [('Property was destroyed or damaged, or changed so that its value or usefulness was reduced', 'reported',
             None, 'Spot panchnama, photographs, estimate of loss', 'What property was damaged?'),
            ('The accused intended or knew it was likely to cause wrongful loss or damage', INTENT,
             'A deliberate act directed at the property', 'Witness statements', 'How was the damage caused?')],
    '329': [('The accused entered or stayed on property in another person’s possession', 'reported', None,
             'Complainant statement, spot panchnama', 'Whose property did the accused enter?'),
            ('The accused intended to commit an offence or to intimidate, insult or annoy the person in possession',
             INTENT, 'The acts done after entry', 'Witness statements', 'Why did the accused enter?')],
    '331': [('The accused committed criminal trespass into a building used as a dwelling, for keeping property or '
             'as a place of worship', 'reported', None, 'Spot panchnama', 'Which building was entered?')],
    '351': [('The accused threatened injury to a person, their reputation or property, or to someone they care about',
             'reported', None, 'Victim statement, call recording, messages', 'What exactly was the threat?'),
            ('The threat was made to alarm the person or to make them do or stop doing something', INTENT,
             'The words of the threat and the circumstances', 'Victim statement', 'Why was the threat made?')],
    '352': [('The accused intentionally insulted a person', 'reported', None, 'Victim and witness statements',
             'What insulting words or acts were used?'),
            ('The accused intended or knew it was likely to provoke a breach of the peace', INTENT,
             'Public place, crowd present, abusive words', 'Witness statements', 'Where and in front of whom was it said?')],
}


def elements():
    rows = []
    for section, items in OFFENCES.items():
        for order, (element, must_be, basis, hint, question) in enumerate(items, 1):
            rows.append({**base(f'EL:BNS:{section}:{order}', 'SRC-BNS-2023', f'Section {section}'),
                         'provision': f'BNS:{section}', 'order': order, 'element': element, 'must_be': must_be,
                         'may_be_inferred': must_be != 'reported', 'inference_basis': basis,
                         'evidence_hint': hint, 'question_if_missing': question})
    return rows


FIR_FIELDS = [
    ('District and police station', 'officer'), ('FIR number and date', 'officer'),
    ('Acts and sections', 'approved_sections'), ('Date and time of occurrence', 'offence_date'),
    ('Information received at the police station (date and time)', 'received_at'),
    ('Place of occurrence', 'occurrence_place'), ('Complainant or informant details', 'officer'),
    ('Details of known, suspected or unknown accused', 'officer'),
    ('Particulars of properties stolen or involved', 'officer'),
    ('Contents of the FIR (first information)', 'narrative'), ('Action taken', 'officer'),
]


def fir_fields():
    return [{**base(f'FIR:FIELD:{order}', 'SRC-BNSS-2023', 'Section 173'), 'order': order, 'field': field,
             'subfields': [], 'required': order <= 6 or source == 'narrative', 'filled_from': source,
             'if_missing': 'Ask the complainant or record that it is not known.'}
            for order, (field, source) in enumerate(FIR_FIELDS, 1)]


def drafting_rules():
    rules = [
        ('Record the information as given by the informant; do not add facts that are not in the statement.',
         'The complainant states that her bicycle was taken from outside her house.',
         'The accused, a habitual thief, stole the bicycle.'),
        ('Keep who saw, heard or was told what: write reported information as reported.',
         'The complainant states that Meera told her the bicycle was moved.',
         'Meera moved the bicycle.'),
        ('Keep uncertainty and approximations exactly as stated.',
         'At about 10 at night.', 'At 22:00.'),
    ]
    return [{**base(f'FIR:RULE:{n}', 'SRC-BNSS-2023', 'Section 173(1)'), 'rule': rule, 'example_good': good,
             'example_bad': bad} for n, (rule, good, bad) in enumerate(rules, 1)]


MISSING = [
    ('Theft', ['BNS:303', 'BNS:305'], 'What is the estimated value of the stolen property?',
     'Section 303(2): property worth less than five thousand rupees changes the classification on first conviction.'),
    ('Hurt', ['BNS:115', 'BNS:117', 'BNS:118'], 'Has the injured person been medically examined, and what did the doctor record?',
     'The medical certificate decides between hurt and grievous hurt.'),
    ('Rash driving', ['BNS:281', 'BNS:106', 'BNS:125'], 'What is the registration number of the vehicle and who was driving it?',
     'Needed to identify the accused and inspect the vehicle.'),
    ('Unlawful assembly', ['BNS:189', 'BNS:191'], 'How many persons were in the group?',
     'An unlawful assembly needs five or more persons.'),
]


def missing_info():
    return [{**base(f'FIR:ASK:{n}', 'SRC-BNS-2023', f'Section {group[1][0].split(":")[1]}'),
             'offence_group': group[0], 'applies_to': group[1], 'ask': group[2], 'why': group[3]}
            for n, group in enumerate(MISSING, 1)]


PROCEDURES = [
    ('Register the FIR and give the informant a free copy', 'BNSS:173', [], 'Copy of FIR given to the informant',
     'officer in charge', 'At once on receiving the information', True),
    ('Send the report of the cognizable offence to the Magistrate', 'BNSS:176', [], 'Copy of the report sent',
     'officer in charge', 'Forthwith', True),
    ('Record statements of the complainant and witnesses', 'BNSS:180', [], 'Recorded statements in the case file',
     'investigating officer', None, True),
    ('Record search and seizure by audio-video means and prepare the seizure list', 'BNSS:105', [],
     'Video recording and seizure list signed by witnesses', 'investigating officer', 'Without delay', True),
    ('Inform the arrested person of the grounds of arrest and the right to bail', 'BNSS:47', [],
     'Arrest memo with grounds recorded', 'arresting officer', 'At the time of arrest', True),
    ('Arrange medical examination of the injured person', 'BNSS:51', ['BNS:115', 'BNS:117', 'BNS:118', 'BNS:109'],
     'Medical certificate', 'investigating officer', None, True),
    ('Complete the investigation and forward the police report to the Magistrate', 'BNSS:193', [],
     'Police report filed', 'officer in charge', 'Without unnecessary delay', True),
]


def _field(identifier, label, kind='text', required=True):
    return {'id': identifier, 'label': label, 'kind': kind, 'required': required}


# Plan steps the investigation stage builds from a registered FIR. FIR registration (BNSS 173) is recorded by the
# FIR stage itself and the final report (BNSS 193) by the police-report stage, so neither is a plan step.
# Steps that only apply in some cases (search, arrest) ask the officer to confirm applicability first.
INVESTIGATION = {
    'BNSS:176': {'instructions': 'Send the report of the cognizable offence to the Magistrate empowered to take '
                                 'cognizance (BNSS 176(1)). Record when and how it was sent.',
                 'fields': [_field('sent_on', 'Date the report was sent', 'date'),
                            _field('dispatch_ref', 'Dispatch or diary reference')],
                 'due_days_after_registration': 1},
    'BNSS:180': {'instructions': 'Examine the complainant and every person who appears acquainted with the facts '
                                 '(BNSS 180). Note who was examined and where each statement is kept.',
                 'fields': [_field('persons_examined', 'Persons examined'),
                            _field('examined_on', 'Date of the latest statement', 'date'),
                            _field('statement_refs', 'Where the statements are filed', required=False)],
                 'due_days_after_registration': 14},
    'BNSS:105': {'instructions': 'If anything was searched or seized, record the search and seizure by audio-video '
                                 'means and prepare the seizure list signed by witnesses (BNSS 105).',
                 'fields': [_field('seizure_list_ref', 'Seizure list reference'),
                            _field('recording_ref', 'Audio-video recording reference')],
                 'requires_confirmation': True},
    'BNSS:47': {'instructions': 'If a person is arrested, inform them of the full grounds of arrest and, for a '
                                'bailable offence, of the right to bail (BNSS 47).',
                'fields': [_field('arrest_memo_ref', 'Arrest memo reference'),
                           _field('informed_on', 'Date the grounds were communicated', 'date')],
                'requires_confirmation': True},
    'BNSS:51': {'instructions': 'Arrange examination of the injured person by a registered medical practitioner '
                                'and file the certificate.',
                'fields': [_field('certificate_ref', 'Medical certificate reference')],
                'due_days_after_registration': 2},
}
# Contents of the police report on completion of investigation, following BNSS 193(3).
REPORT_TEMPLATE = {'jurisdiction': None, 'fields': [
    _field('parties', 'Names of the parties'),
    _field('nature_of_information', 'Nature of the information'),
    _field('persons_acquainted', 'Names of the persons acquainted with the circumstances of the case'),
    _field('offence_finding', 'Whether an offence appears to have been committed and, if so, by whom'),
    _field('arrest_status', 'Whether the accused has been arrested'),
    _field('custody_status', 'Whether released on bond, with or without sureties, or forwarded in custody',
           required=False),
    _field('electronic_custody', 'Sequence of custody of any electronic device', required=False),
    _field('informant_informed_on', 'Date the informant was told of the progress of the investigation', 'date'),
]}


def procedure_rules():
    rows = []
    for n, (step, rule, applies, proof, rank, deadline, mandatory) in enumerate(PROCEDURES, 1):
        spec = INVESTIGATION.get(rule)
        rows.append({**base(f'PR:{rule.split(":")[1]}:{n}', 'SRC-BNSS-2023', f'Section {rule.split(":")[1]}'),
                     'step': step, 'legal_basis': rule, 'applies_to': applies,
                     'trigger': {'type': 'always', 'value': True}, 'deadline': deadline, 'responsible_rank': rank,
                     'proof_of_completion': [proof], 'mandatory': mandatory,
                     'investigation': {'jurisdiction': None, 'prerequisites': [], 'attachment_kinds': [],
                                       'due_days_after_registration': None, 'requires_confirmation': False,
                                       **spec} if spec else None,
                     'report_template': REPORT_TEMPLATE if rule == 'BNSS:193' else None})
    return rows


GLOSSARY = [('complainant', ['शिकायतकर्ता'], ['ફરિયાદી', 'ફરીયાદી']), ('accused', ['अभियुक्त', 'आरोपी'], ['આરોપી']),
            ('witness', ['गवाह'], ['સાહેદ']), ('panch witness', ['पंच'], ['પંચ']),
            ('panchnama', ['पंचनामा'], ['પંચનામું']), ('seized property', ['मुद्देमाल'], ['મુદ્દામાલ']),
            ('section', ['धारा'], ['કલમ']), ('police station', ['थाना'], ['પોલીસ સ્ટેશન', 'પો.સ્ટે.']),
            ('offence', ['अपराध'], ['ગુનો']), ('arrest', ['गिरफ्तारी'], ['ધરપકડ']), ('bail', ['जमानत'], ['જામીન'])]


def glossary():
    return [{**base(f'GL:{n}', 'SRC-BNSS-2023', 'Glossary of terms used in police records', tier=3), 'en': en,
             'hi': hi, 'gu': gu, 'transliterations': [], 'note': 'Draft police vocabulary for translation checks.'}
            for n, (en, hi, gu) in enumerate(GLOSSARY, 1)]


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tables = {'law/elements.jsonl': elements(), 'fir/fir_fields.jsonl': fir_fields(),
              'fir/drafting_rules.jsonl': drafting_rules(), 'fir/missing_info.jsonl': missing_info(),
              'procedure/procedure_rules.jsonl': procedure_rules(), 'language/glossary.jsonl': glossary()}
    for table, rows in tables.items():
        path = out / table.replace('/', '__')
        path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8',
                        newline='\n')
        print(table, len(rows), path)
    (Path(__file__).resolve().parents[1] / 'scope.json').write_text(json.dumps(
        {'description': 'Offences covered by this draft release: the most-cited BNS offences in the sample of '
                        'Gujarat FIRs plus common property and hurt offences. Other offences are retrieved but '
                        'withheld at analysis.',
         'offences': [f'BNS:{s}' for s in OFFENCES]}, indent=1), encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main(sys.argv[1])
