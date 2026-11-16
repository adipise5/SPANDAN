"""Draft special-law detection rows: the Gujarat Prohibition Act and the Motor Vehicles Act, which appear in
many Gujarat FIRs alongside or instead of BNS sections. When verified claims contain a signal phrase, section
analysis lists the law and the suggested action for the officer. Signals are phrases, matched whole.

    python kb/authoring/special_laws.py OUT.jsonl   # then: python -m spandan.kb import-rows kb law/special_law_detection.jsonl OUT.jsonl
"""

import json
import sys

DRAFTED_BY = 'SPANDAN project team (AI-assisted draft), pending legal review'
GPA_NOTE = ('The consolidated text is as modified up to 15 January 2015; the Gujarat Prohibition (Amendment) Act, '
            '2017 (SRC-GPA-AMEND-2017) changed parts of sections 65 and 85. Check the current text.')

ROWS = [
    ('SL:GPA:CONSUME', 'Gujarat Prohibition Act, 1949', 'SRC-GPA-1949', 'Sections 66 and 85',
     ['drunken state', 'in a drunken state', 'consumed liquor', 'consuming liquor', 'drinking liquor',
      'smell of liquor', 'smell of alcohol', 'under the influence of alcohol', 'without a liquor permit',
      'no liquor permit', 'did not have a permit'],
     'Consider section 66(1)(b) (consuming or possessing liquor without a permit) and section 85 (drunk or '
     'disorderly in a public place). Record the medical or breath test, and whether the person holds a permit.',
     GPA_NOTE),
    ('SL:GPA:TRADE', 'Gujarat Prohibition Act, 1949', 'SRC-GPA-1949', 'Section 65',
     ['bottles of liquor', 'selling liquor', 'sold liquor', 'transporting liquor', 'storing liquor',
      'stock of liquor', 'country liquor', 'foreign liquor', 'liquor was found', 'quarters of liquor'],
     'Consider section 65 (illegal import, manufacture, sale, possession or transport of intoxicants). Record '
     'the quantity seized in the panchnama, because the quantity affects the applicable provision.',
     GPA_NOTE),
    ('SL:MVA:DRUNK', 'Motor Vehicles Act, 1988', 'SRC-MVA-AMEND-2019', 'Amendment of section 185',
     ['driving in a drunken state', 'drove in a drunken state', 'drunk while driving', 'drunken driving',
      'driving under the influence', 'driving after drinking', 'riding in a drunken state',
      *[f'{v} in a drunken state' for v in ('motorcycle', 'scooter', 'car', 'vehicle', 'two-wheeler',
                                             'truck', 'rickshaw', 'bike', 'activa')]],
     'Consider section 185 of the Motor Vehicles Act (driving by a drunken person; penalties revised by the '
     'Motor Vehicles (Amendment) Act, 2019). Record the breath analyser or blood test result.',
     'Full consolidated MV Act text is not in this KB; the amending Act is the cited source.'),
    ('SL:MVA:DANGEROUS', 'Motor Vehicles Act, 1988', 'SRC-MVA-AMEND-2019', 'Amendment of section 184',
     ['rash driving', 'dangerous driving', 'driving dangerously', 'serpentine manner', 'zigzag manner',
      'wrong side of the road', 'driving at high speed', 'driving at a high speed'],
     'Consider section 184 of the Motor Vehicles Act (driving dangerously), alongside BNS section 281 where life '
     'was endangered on a public way.',
     'Full consolidated MV Act text is not in this KB; the amending Act is the cited source.'),
    ('SL:MVA:LICENCE', 'Motor Vehicles Act, 1988', 'SRC-MVA-AMEND-2019', 'Sections 3 and 181',
     ['without a driving licence', 'no driving licence', 'did not have a licence', 'without a licence'],
     'Consider sections 3 and 181 of the Motor Vehicles Act (driving without a licence).',
     'Full consolidated MV Act text is not in this KB; the amending Act is the cited source.'),
]


def rows():
    return [{'id': identifier, 'version': 1, 'effective_from': '2024-07-01', 'effective_to': None,
             'sources': [{'source_id': source, 'locator': locator}], 'authority_tier': 1, 'status': 'draft',
             'tier': 'B', 'drafted_by': DRAFTED_BY, 'notes': note, 'law': law, 'signals': signals, 'action': action}
            for identifier, law, source, locator, signals, action, note in ROWS]


if __name__ == '__main__':
    with open(sys.argv[1], 'w', encoding='utf-8') as out:
        for row in rows():
            out.write(json.dumps(row, ensure_ascii=False) + '\n')
    print(len(ROWS), 'rows')
