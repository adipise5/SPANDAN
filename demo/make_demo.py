"""Builds the files of the SPANDAN demo case (State v. Vikram Solanki and another, fictional).

Everything here is invented for testing: names, addresses, numbers and the police station do not exist.
The generated files are committed, so this script is only needed to change them:

    pip install reportlab pillow        # not app dependencies
    python demo/make_demo.py
"""

import random
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent
FONT = Path('C:/Windows/Fonts/arial.ttf')
MONO = Path('C:/Windows/Fonts/consola.ttf')
STAMP = 'Fictional SPANDAN demo case, not a real record'
STYLES = getSampleStyleSheet()

# ------------------------------------------------------------------ inputs the officer uploads

COMPLAINT = """To,
The Police Inspector,
Lakeview Police Station, Ahmedabad City
Subject: Complaint about the snatching of my mobile phone and injury
Respected Sir,
I, Ritu Kiran Desai, aged 34, a schoolteacher residing at 14 Shantivan Society, Maninagar, Ahmedabad, state as follows.
On 12 October 2026 at about 8:40 PM, I was walking home on Lakeview Road near the AMTS bus stop.
I was holding my blue Samsung Galaxy A35 mobile phone in my right hand.
Two men came from behind on a black scooter.
The man sitting at the back pulled the phone out of my hand and pushed me on my left shoulder.
I fell on the road and my left elbow and left knee were scraped and bleeding.
The scooter went fast towards the railway crossing.
The rider wore a red helmet, so I could not see his face.
The man at the back did not wear a helmet; he was thin, about 25 years old, and wore a grey hooded jacket.
I saw his face for a moment under the street light and I think I can identify him.
I think the scooter number ended with 4521, but I am not sure.
The tea stall owner near the bus stop, Rameshbhai, told me that he had noted the scooter number.
My neighbour Ankit Shah took me to City General Hospital at about 9:30 PM, where my wounds were dressed.
I bought the phone in March 2026 for Rs. 18,000 and its IMEI number is 356789104523781.
I did not give anyone permission to take my phone.
I request you to register my complaint and take action.
Yours faithfully,
Ritu Kiran Desai"""

# Typed in Gujarati: tests translation, the two-model check and police vocabulary.
WITNESS_GU = [
    'નિવેદન',
    'હું રમેશભાઈ કાળુભાઈ પરમાર, ઉંમર 52 વર્ષ, લેકવ્યુ રોડ પર એ.એમ.ટી.એસ. બસ સ્ટેન્ડ પાસે ચાની લારી ચલાવું છું.',
    'તા. 12/10/2026ના રોજ રાત્રે આશરે 8:40 વાગ્યે હું મારી લારી પર હાજર હતો.',
    'મેં જોયું કે કાળા રંગના સ્કૂટર પર બે યુવાનો આવ્યા.',
    'પાછળ બેઠેલા યુવાને રસ્તા પર ચાલતા એક બહેનના હાથમાંથી મોબાઇલ ફોન ખેંચી લીધો અને તેમને ધક્કો માર્યો.',
    'બહેન રસ્તા પર પડી ગયા અને તેમની કોણીમાંથી લોહી નીકળતું હતું.',
    'સ્કૂટર રેલવે ફાટક તરફ ઝડપથી ભાગી ગયું.',
    'મેં સ્કૂટરનો નંબર GJ-01-HK-4521 મારી નોટબુકમાં લખી લીધો હતો.',
    'સ્કૂટર ચલાવનારે લાલ હેલ્મેટ પહેરી હતી અને પાછળ બેઠેલા યુવાને હેલ્મેટ પહેરી ન હતી.',
    'પાછળ બેઠેલા યુવાનની જમણી ભ્રમર પર ઘાનું નિશાન હતું.',
    'હું તેને ફરી જોઉં તો ઓળખી શકું છું.',
]

# Reported speech and a first-hand observation: tests evidentiality (who saw what, who was told what).
WITNESS_EN = """Statement of Ankit Mahesh Shah
I, Ankit Mahesh Shah, aged 29, live at 15 Shantivan Society, Maninagar, next to Ritu Desai.
On 12 October 2026 at about 9:05 PM, Ritu came to my house; her left elbow was bleeding and her clothes were dusty.
She told me that two men on a scooter had snatched her phone near the bus stop and pushed her down.
I did not see the snatching myself.
I took her to City General Hospital on my motorcycle and we reached at about 9:30 PM.
The doctor cleaned and dressed the wounds on her left elbow and left knee.
"""

# Arrives during the investigation: tests the impact check on a new statement.
LATER_STATEMENT = """Statement of Imran Yusuf Shaikh
I, Imran Yusuf Shaikh, aged 41, run Shaikh Mobile Repairing at Railway Crossing Road, Maninagar.
On 15 October 2026 at about 11:00 AM, a thin young man in a grey hooded jacket came to my shop.
He had a mark of an old wound above his right eyebrow.
He offered to sell me a blue Samsung Galaxy A35 phone for Rs. 4,000 and he had no bill or box.
I refused to buy the phone because he could not show a bill.
He left on a black scooter; another man with a red helmet was driving it.
I noted the number GJ-01-HK-4521 because I was suspicious, and I told the police on 17 October 2026.
"""

# ------------------------------------------------------------------ evidence for the investigation plan

MAGISTRATE_REPORT = [
    ('To', 'The Judicial Magistrate First Class, Ahmedabad (Metro)'),
    ('From', 'Police Inspector, Lakeview Police Station, Ahmedabad City'),
    ('Subject', 'Report of a cognizable offence under Section 176(1) BNSS'),
    ('FIR', 'LKV-0187/2026, registered 13/10/2026 at 10:15'),
    ('Sections', 'BNS 304(2), 115(2), 3(5)'),
    ('Informant', 'Ritu Kiran Desai, 14 Shantivan Society, Maninagar'),
    ('Accused', 'Two unknown persons on a black scooter (partial number 4521)'),
    ('Sent on', '13/10/2026 by special messenger, dispatch no. LKV/D/2311/2026'),
]
PANCHNAMA = [
    ('Panchnama of', 'Seizure of a mobile phone (Section 105 BNSS)'),
    ('Date and place', '18/10/2026, 14:20 to 15:05, House no. 7, Sitaram Chawl, Isanpur, Ahmedabad'),
    ('Panch witnesses', '1. Dilip Rathod, Isanpur   2. Harish Vaghela, Isanpur'),
    ('Produced by', 'Vikram alias Vicky Natvarlal Solanki, aged 24'),
    ('Article seized', 'Blue Samsung Galaxy A35, IMEI 356789104523781, screen cracked at top left corner'),
    ('Sealed', 'In a white cloth bag, sealed with the station seal LKV, marked Muddamal Article 1'),
    ('Recording', 'Recorded on body-worn camera BWC-LKV-04, file LKV_20261018_142011.mp4'),
    ('Seizure list ref', 'LKV-0187/2026/SL-1, copy given to the person'),
]
ARREST_MEMO = [
    ('Arrest memo', 'Section 47 BNSS'),
    ('Name', 'Vikram alias Vicky Natvarlal Solanki, aged 24, Isanpur, Ahmedabad'),
    ('Arrested on', '18/10/2026 at 16:30, Lakeview Police Station'),
    ('Grounds communicated', 'Snatching of a mobile phone and causing hurt, FIR LKV-0187/2026; read out in Gujarati'),
    ('Right to bail', 'Informed that the offence under BNS 115(2) is bailable'),
    ('Relative informed', 'Natvarlal Solanki (father) by phone at 16:45'),
    ('Memo ref', 'LKV-0187/2026/AM-1'),
    ('Second accused', 'Jayesh Bharat Makwana, aged 26, arrested 19/10/2026 at 11:10, memo LKV-0187/2026/AM-2'),
]
STATEMENTS_INDEX = [
    ('Statements recorded under Section 180 BNSS', ''),
    ('1', 'Ritu Kiran Desai (complainant), 13/10/2026'),
    ('2', 'Rameshbhai Kalubhai Parmar (tea stall owner, eyewitness), 14/10/2026'),
    ('3', 'Ankit Mahesh Shah (neighbour), 14/10/2026'),
    ('4', 'Dr. Neha Joshi (City General Hospital), 15/10/2026'),
    ('5', 'Imran Yusuf Shaikh (mobile shop owner), 17/10/2026'),
    ('Filed in', 'Case diary LKV-0187/2026, part II'),
]

# ------------------------------------------------------------------ reference outputs (what a finished case looks like)

FIR = [
    ('District / P.S.', 'Ahmedabad City / Lakeview Police Station'),
    ('FIR No. / Year', 'LKV-0187 / 2026'),
    ('Date and time of FIR', '13/10/2026, 10:15'),
    ('Acts and sections', 'Bharatiya Nyaya Sanhita, 2023: 304(2), 115(2), 3(5)'),
    ('Occurrence of offence', '12/10/2026, about 20:40'),
    ('Information received at P.S.', '13/10/2026, 09:30 (General diary entry 14)'),
    ('Type of information', 'Written'),
    ('Place of occurrence', 'Lakeview Road near the AMTS bus stop, Maninagar, about 1.2 km south of the police station'),
    ('Complainant / informant', 'Ritu Kiran Desai, 34, schoolteacher, 14 Shantivan Society, Maninagar, Ahmedabad'),
    ('Details of known / suspected accused', 'Two unknown men on a black scooter; pillion rider thin, about 25, grey hooded jacket, no helmet; rider in a red helmet; number possibly ending 4521'),
    ('Properties stolen', 'Blue Samsung Galaxy A35 mobile phone, IMEI 356789104523781'),
    ('Total value of property', 'Rs. 18,000'),
    ('First information contents', 'On 12/10/2026 at about 20:40 the complainant was walking on Lakeview Road. Two men came on a black scooter; the pillion rider pulled the mobile phone from her hand and pushed her. She fell and her left elbow and knee were injured. The accused fled towards the railway crossing. The complainant did not consent to the taking of the phone. The complaint is annexed.'),
    ('Action taken', 'Case registered and investigation taken up by PSI A. R. Chauhan.'),
    ('Copy to informant', 'Given free of cost on 13/10/2026 (Section 173(2) BNSS)'),
]
POLICE_REPORT = [
    ('Report under', 'Section 193(3) BNSS - Final report (charge-sheet)'),
    ('FIR / date', 'LKV-0187/2026 dated 13/10/2026, Lakeview Police Station'),
    ('Sections', 'BNS 304(2), 115(2), 3(5)'),
    ('Names of the parties', 'Complainant: Ritu Kiran Desai. Accused 1: Vikram alias Vicky Natvarlal Solanki, 24, Isanpur. Accused 2: Jayesh Bharat Makwana, 26, Vatva.'),
    ('Nature of the information', 'Written complaint of snatching of a mobile phone with hurt, received 13/10/2026.'),
    ('Persons acquainted with the circumstances', 'Rameshbhai Kalubhai Parmar (eyewitness), Ankit Mahesh Shah (took the complainant to hospital), Dr. Neha Joshi (medical officer), Imran Yusuf Shaikh (phone offered for sale), panch witnesses Dilip Rathod and Harish Vaghela.'),
    ('Whether an offence appears committed, by whom', 'Yes. Accused 1 snatched the phone and pushed the complainant; accused 2 rode the scooter GJ-01-HK-4521, acting with common intention.'),
    ('Whether the accused has been arrested', 'Accused 1 arrested 18/10/2026; accused 2 arrested 19/10/2026.'),
    ('Released on bond / forwarded in custody', 'Both produced before the court and remanded to judicial custody; accused 2 released on bail on 02/11/2026.'),
    ('Sequence of custody of electronic devices', 'Seized phone: sealed 18/10/2026 (Muddamal Article 1), deposited in the station malkhana 18/10/2026 entry 412, sent to the FSL for IMEI verification 21/10/2026, received back sealed 06/11/2026.'),
    ('Informant told of progress', '10/11/2026, by phone and letter (Section 193(3)(ii) BNSS)'),
    ('Documents forwarded', 'FIR; complaint; statements 1-5; medical certificate MLC/CGH/2026/3381; panchnama and seizure list SL-1; arrest memos AM-1 and AM-2; CCTV still CAM-03; FSL report; test identification parade memo'),
]

MEDICAL = """CITY GENERAL HOSPITAL, MANINAGAR, AHMEDABAD
MEDICO-LEGAL CERTIFICATE   No. MLC/CGH/2026/3381

Name: Ritu Kiran Desai      Age/Sex: 34 / F
Brought by: Ankit Mahesh Shah (neighbour)
Date and time of examination: 12/10/2026, 21:35
History given: fell on the road after her phone was snatched

Injuries:
1. Abrasion 4 cm x 2 cm on the back of the left elbow, fresh, bleeding.
2. Abrasion 3 cm x 3 cm on the front of the left knee, fresh.
Nature: simple. Weapon: blunt surface (road).

Treatment: wounds cleaned and dressed, tetanus toxoid given.

Dr. Neha Joshi, Casualty Medical Officer   Reg. No. G-28417
"""


def page(path, title, rows=None, paragraphs=None, note=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title=title or 'Complaint', author='SPANDAN demo')
    body = STYLES['BodyText']
    story = [Paragraph(f'<font size=7 color="#a33">{STAMP}</font>', body), Spacer(1, 4)]
    if title:  # a typed complaint is a plain letter, so it has no title
        story.append(Paragraph(title, STYLES['Title']))
    if note:
        story += [Paragraph(f'<i>{escape(note)}</i>', body), Spacer(1, 6)]
    if rows:
        table = Table([[Paragraph(f'<b>{escape(k)}</b>', body), Paragraph(escape(v), body)] for k, v in rows],
                      colWidths=[52 * mm, 122 * mm])
        table.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
                                   ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f1f4f1'))]))
        story.append(table)
    for text in paragraphs or []:
        story.append(Paragraph(escape(text).replace('\n', '<br/>'), body))
    doc.build(story)


def docx(path, lines):
    """A minimal Word document; the app reads it like any .docx."""
    body = ''.join(f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>' for line in lines)
    files = {
        '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        '_rels/.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        'word/document.xml': '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + body + '</w:body></w:document>',
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(zipfile.ZipInfo(name, (2026, 10, 14, 10, 0, 0)), data)


def scan(path, text):
    """A slightly rotated, noisy 'phone photo' of a printed certificate, for the OCR path."""
    random.seed(7)
    font, bold = ImageFont.truetype(str(FONT), 30), ImageFont.truetype(str(FONT), 34)
    image = Image.new('L', (1500, 1250), 238)
    draw = ImageDraw.Draw(image)
    y = 70
    for i, line in enumerate(text.splitlines()):
        draw.text((80, y), line, fill=25, font=bold if i < 2 else font)
        y += 50 if line else 25
    for _ in range(4000):
        draw.point((random.randrange(1500), random.randrange(1250)), fill=random.randrange(150, 230))
    image = image.rotate(1.2, fillcolor=210, expand=True).filter(ImageFilter.GaussianBlur(0.6))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert('RGB').save(path, quality=88)


def cctv(path):
    """A dark CCTV still with a scooter and two riders, a time stamp and the partly lit plate."""
    image = Image.new('RGB', (1280, 720), (28, 32, 36))
    draw = ImageDraw.Draw(image)
    mono = ImageFont.truetype(str(MONO), 26)
    draw.rectangle((0, 520, 1280, 720), fill=(48, 50, 52))                      # road
    draw.polygon([(880, 0), (1000, 0), (760, 720), (560, 720)], fill=(70, 66, 50))   # street-light cone
    draw.rounded_rectangle((540, 430, 820, 520), 30, fill=(12, 12, 14))          # scooter body
    for x in (580, 780):
        draw.ellipse((x - 42, 490, x + 42, 574), fill=(8, 8, 8), outline=(60, 60, 60), width=4)
    draw.ellipse((610, 300, 670, 360), fill=(170, 30, 30))                       # rider, red helmet
    draw.rectangle((605, 360, 680, 450), fill=(30, 40, 70))
    draw.ellipse((700, 305, 750, 360), fill=(150, 120, 100))                     # pillion, no helmet
    draw.rectangle((690, 360, 765, 455), fill=(120, 120, 125))                   # grey hoodie
    draw.rectangle((520, 455, 600, 485), fill=(225, 225, 210))                   # plate
    draw.text((526, 458), 'HK 4521', fill=(20, 20, 20), font=ImageFont.truetype(str(MONO), 20))
    draw.text((20, 18), 'CAM-03 LAKEVIEW RD / AMTS STOP   12-10-2026 20:41:07', fill=(235, 235, 235), font=mono)
    draw.text((20, 680), 'FICTIONAL - SPANDAN DEMO', fill=(200, 120, 120), font=mono)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=85)


def main():
    page(ROOT / '1_intake' / 'complaint_ritu_desai.pdf', None, paragraphs=[COMPLAINT])
    docx(ROOT / '2_witnesses' / 'witness_rameshbhai_parmar_gujarati.docx', WITNESS_GU)
    (ROOT / '2_witnesses' / 'witness_ankit_shah.txt').write_text(WITNESS_EN, encoding='utf-8', newline='\n')
    scan(ROOT / '3_scans' / 'medical_certificate_photo.jpg', MEDICAL)
    evidence = ROOT / '4_investigation_evidence'
    page(evidence / 'report_to_magistrate.pdf', 'Report to the Magistrate (BNSS 176)', MAGISTRATE_REPORT)
    page(evidence / 'statements_index.pdf', 'Index of recorded statements (BNSS 180)', STATEMENTS_INDEX)
    page(evidence / 'seizure_panchnama.pdf', 'Seizure panchnama (BNSS 105)', PANCHNAMA)
    page(evidence / 'arrest_memo.pdf', 'Arrest memo (BNSS 47)', ARREST_MEMO)
    cctv(evidence / 'cctv_still_cam03.jpg')
    (ROOT / '5_new_statement' / 'statement_imran_shaikh.txt').parent.mkdir(exist_ok=True)
    (ROOT / '5_new_statement' / 'statement_imran_shaikh.txt').write_text(LATER_STATEMENT, encoding='utf-8',
                                                                          newline='\n')
    reference = ROOT / '6_reference_outputs'
    page(reference / 'FIR_LKV-0187-2026.pdf', 'First Information Report (Section 173 BNSS)', FIR,
         note='Reference only: a hand-made example of a completed FIR for this case, to compare with the '
              'draft SPANDAN produces. Section choices here are illustrative, not legal advice.')
    page(reference / 'police_report_LKV-0187-2026.pdf', 'Police report on completion of investigation', POLICE_REPORT,
         note='Reference only: a hand-made example of the BNSS 193(3) report for this case, to compare with '
              'the report SPANDAN assembles.')
    print('Demo files written to', ROOT)


if __name__ == '__main__':
    main()
