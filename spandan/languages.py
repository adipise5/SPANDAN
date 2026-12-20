"""v7.9 language registry: every language SPANDAN accepts, with its scripts, OCR and IndicTrans2 codes, and the rule
words (numbers, months, meaning markers, police terms) that the L1 checks need.

Why. Before v7.9 the word lists in rules.py covered Gujarati, Hindi and English only. A passage in any other of
the 22 scheduled languages went through the same pipeline, but the negation, number-word and month checks found
nothing to compare in the source and passed without checking anything. Translation could work; the checks could
not.

Coverage is explicit, per language (`coverage()`):

    reviewed    word lists written and used by the authors on real documents (gu, hi; en is the target language)
    draft       word lists drafted in v7.9 from general knowledge; NOT reviewed by a native speaker
    registry    script, OCR and translation codes only; no word lists, so the L1 word checks are empty

A passage whose language is not `reviewed` is never released automatically (decision.translation sends it to the
officer), whatever every check says, until a maintainer records a native-speaker review with
`python -m spandan.learning apply` (ledger entry type `language_review`, which writes spandan/language_reviews.json
with the reviewer and the digest of the pack that was reviewed). Editing a pack after its review changes its
digest, and the language falls back to `draft`.

Marker terms are regular-expression fragments. A leading '-' marks a suffix (no word boundary before it; Dravidian
negation such as Tamil 'செய்யவில்லை' ends in '-வில்லை'); a trailing '-' marks a stem (no boundary after it).
Terms that are also common words in the same language were left out where a wrong match would hide a negation;
where a wrong match only causes an extra question (a number word that is also a noun) the term was kept. A term
starting with 're:' is a raw regular expression (v8.1, for words that are only sometimes the marker).
"""
import hashlib
import json
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path

import regex

REGISTRY_VERSION = 'languages-v1'
REVIEWS_FILE = Path(__file__).with_name('language_reviews.json')
# The languages whose word lists rules.py has always held (rules.WORDS / rules.MARKERS); kept as they are.
LEGACY = ('en', 'gu', 'hi')
MARKER_CATEGORIES = ('polarity', 'approximation', 'uncertainty', 'reported speech')
INDIC_SCRIPTS = ('Devanagari', 'Gujarati', 'Bengali', 'Gurmukhi', 'Oriya', 'Tamil', 'Telugu', 'Kannada', 'Malayalam',
                 'Sinhala', 'Arabic', 'Meetei_Mayek', 'Ol_Chiki')
INDIC_LETTER = regex.compile('[' + ''.join(fr'\p{{Script={s}}}' for s in INDIC_SCRIPTS) + ']')
# Sentence ends beyond '.', '!', '?': danda and double danda (Devanagari, Bengali, Gurmukhi, Oriya...), Urdu full
# stop and question mark, Ol Chiki mucaad, Meetei Mayek cheikhei, Sinhala kunddaliya.
SENTENCE_ENDS = '।॥۔؟᱾᱿꯫෴'


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    scripts: tuple
    mt: dict = field(default_factory=dict)        # script -> IndicTrans2 (FLORES-200) code
    ocr: str | None = None                        # Tesseract language; None -> script model or vision/manual
    numbers: dict = field(default_factory=dict)
    months: tuple = ()
    markers: dict = field(default_factory=dict)   # category -> tuple of term fragments
    police_terms: str = ''
    romanised: frozenset = frozenset()            # function words typed in Latin letters (v7.4 detection)
    first_person: tuple = ()                      # v8.1: I / me / my / we / our, as term fragments
    roles: dict = field(default_factory=dict)     # v8.1: accused / complainant / witness -> term fragments

    def pack(self):
        return {'numbers': self.numbers, 'months': list(self.months),
                'markers': {k: list(v) for k, v in sorted(self.markers.items())},
                'police_terms': self.police_terms, 'romanised': sorted(self.romanised),
                **({'first_person': list(self.first_person)} if self.first_person else {}),
                **({'roles': {k: list(v) for k, v in sorted(self.roles.items())}} if self.roles else {})}

    def digest(self):
        return hashlib.sha256(json.dumps(self.pack(), ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @property
    def has_words(self):
        return bool(self.numbers or self.markers)


def _n(words, values):
    return dict(zip(words.split(), values))


TEN = range(11)
BIG = (20, 100, 1000, 100000, 10000000)

LANGUAGES = {lang.code: lang for lang in (
    Language('en', 'English', ('Latin',), {'Latin': 'eng_Latn'}, 'eng'),
    Language('hi', 'Hindi', ('Devanagari',), {'Devanagari': 'hin_Deva'}, 'hin'),
    Language('gu', 'Gujarati', ('Gujarati',), {'Gujarati': 'guj_Gujr'}, 'guj'),
    Language(
        'mr', 'Marathi', ('Devanagari',), {'Devanagari': 'mar_Deva'}, 'mar',
        numbers={**_n('शून्य एक दोन तीन चार पाच सहा सात आठ नऊ दहा', TEN), **_n('वीस शंभर हजार लाख कोटी', BIG)},
        months=tuple('जानेवारी फेब्रुवारी मार्च एप्रिल मे जून जुलै ऑगस्ट सप्टेंबर ऑक्टोबर नोव्हेंबर डिसेंबर'.split()),
        markers={'polarity': ('नाही', 'नव्हता', 'नव्हती', 'नव्हते', 'नका', 'नसून', 'नसलेल्या', 'विना', 'न'),
                 'approximation': ('सुमारे', 'जवळपास', 'अंदाजे', 'साधारण'),
                 'uncertainty': ('कदाचित', 'मला वाटते', 'शंका'),
                 'reported speech': ('सांगितले', 'म्हणाला', 'म्हणाली', 'म्हणाले', 'ऐकले', '-नुसार', 'प्रमाणे')},
        first_person=('मी', 'मला', 'माझा', 'माझी', 'माझे', 'माझ्या', 'आम्ही', 'आमचा', 'आमची', 'आमचे', 'आमच्या'),
        roles={'accused': ('आरोपी-',), 'complainant': ('फिर्यादी-',), 'witness': ('साक्षीदार-', 'साक्षी-')},
        police_terms='Marathi: फिर्यादी = complainant; आरोपी = accused; साक्षीदार = witness; कलम = section; '
                     'पोलीस ठाणे = police station; पंचनामा = panchnama (spot record).',
        romanised=frozenset({'aahe', 'ahe', 'hota', 'hoti', 'mhanala', 'sangitle', 'kaay', 'mala', 'tyala', 'aani',
                             'zhala', 'jhala'})),
    Language(
        'bn', 'Bengali', ('Bengali',), {'Bengali': 'ben_Beng'}, 'ben',
        # নয় is both 9 and "is not": kept as a negation, left out as a number.
        numbers={**_n('শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট', range(9)), 'দশ': 10,
                 **_n('বিশ একশো হাজার লাখ কোটি', BIG)},
        months=tuple('জানুয়ারি ফেব্রুয়ারি মার্চ এপ্রিল মে জুন জুলাই আগস্ট সেপ্টেম্বর অক্টোবর নভেম্বর ডিসেম্বর'.split()),
        markers={'polarity': ('না', 'নেই', 'নয়', 'নাই', 'ছাড়া', 'বিনা'),
                 'approximation': ('প্রায়', 'আনুমানিক', 'মোটামুটি', 'আশেপাশে'),
                 'uncertainty': ('হয়তো', 'সম্ভবত', 'মনে হয়', 'সন্দেহ'),
                 'reported speech': ('বলল', 'বলেছে', 'বলেছেন', 'জানাল', 'জানিয়েছে', 'শুনেছি', 'অনুযায়ী', 'মতে')},
        first_person=('আমি', 'আমার', 'আমাকে', 'আমরা', 'আমাদের'),
        roles={'accused': ('অভিযুক্ত-',), 'complainant': ('অভিযোগকারী-',), 'witness': ('সাক্ষী-',)},
        police_terms='Bengali: অভিযোগকারী = complainant; অভিযুক্ত = accused; সাক্ষী = witness; ধারা = section; '
                     'থানা = police station.',
        romanised=frozenset({'ami', 'amar', 'tumi', 'achhe', 'ache', 'chhilo', 'chilo', 'bollo', 'kintu', 'ebong',
                             'theke', 'korechhe', 'koreche'})),
    Language(
        'as', 'Assamese', ('Bengali',), {'Bengali': 'asm_Beng'}, 'asm',
        # ন is both 9 and the negative prefix: left out as a number.
        numbers={**_n('শূন্য এক দুই তিনি চাৰি পাঁচ ছয় সাত আঠ', range(9)), 'দহ': 10,
                 **_n('বিশ এশ হাজাৰ লাখ কোটি', BIG)},
        markers={'polarity': ('নাই', 'নহয়', 'নাছিল', 'নাছিলে', 'বিনা'),
                 'approximation': ('প্ৰায়', 'আনুমানিক'),
                 'uncertainty': ('হয়তো', 'সম্ভৱতঃ', 'বোধহয়'),
                 'reported speech': ('ক\'লে', 'কৈছিল', 'জনালে', 'শুনিছিলোঁ', 'অনুসৰি', 'মতে')},
        first_person=('মই', 'মোৰ', 'মোক', 'আমি', 'আমাৰ'),
        roles={'accused': ('অভিযুক্ত-',), 'complainant': ('অভিযোগকাৰী-',), 'witness': ('সাক্ষী-',)},
        police_terms='Assamese: অভিযোগকাৰী = complainant; অভিযুক্ত = accused; সাক্ষী = witness; ধাৰা = section; '
                     'থানা = police station.'),
    Language(
        'pa', 'Punjabi', ('Gurmukhi',), {'Gurmukhi': 'pan_Guru'}, 'pan',
        numbers={**_n('ਸਿਫ਼ਰ ਇੱਕ ਦੋ ਤਿੰਨ ਚਾਰ ਪੰਜ ਛੇ ਸੱਤ ਅੱਠ ਨੌਂ ਦਸ', TEN),
                 **_n('ਵੀਹ ਸੌ ਹਜ਼ਾਰ ਲੱਖ ਕਰੋੜ', BIG), 'ਹਜਾਰ': 1000},
        months=tuple('ਜਨਵਰੀ ਫ਼ਰਵਰੀ ਮਾਰਚ ਅਪ੍ਰੈਲ ਮਈ ਜੂਨ ਜੁਲਾਈ ਅਗਸਤ ਸਤੰਬਰ ਅਕਤੂਬਰ ਨਵੰਬਰ ਦਸੰਬਰ'.split()),
        markers={'polarity': ('ਨਹੀਂ', 'ਨਹੀ', 'ਨਾ', 'ਮਤ', 'ਬਿਨਾਂ', 'ਬਿਨਾ'),
                 'approximation': ('ਲਗਭਗ', 'ਤਕਰੀਬਨ', 'ਕਰੀਬ'),
                 'uncertainty': ('ਸ਼ਾਇਦ', 'ਸ਼ੱਕ', 'ਮੈਨੂੰ ਲੱਗਦਾ'),
                 'reported speech': ('ਦੱਸਿਆ', 'ਕਿਹਾ', 'ਸੁਣਿਆ', 'ਅਨੁਸਾਰ', 'ਮੁਤਾਬਕ')},
        first_person=('ਮੈਂ', 'ਮੈਨੂੰ', 'ਮੇਰਾ', 'ਮੇਰੀ', 'ਮੇਰੇ', 'ਅਸੀਂ', 'ਸਾਡਾ', 'ਸਾਡੀ', 'ਸਾਡੇ'),
        roles={'accused': ('ਦੋਸ਼ੀ-',), 'complainant': ('ਸ਼ਿਕਾਇਤਕਰਤਾ-',), 'witness': ('ਗਵਾਹ-',)},
        police_terms='Punjabi: ਸ਼ਿਕਾਇਤਕਰਤਾ = complainant; ਦੋਸ਼ੀ = accused; ਗਵਾਹ = witness; ਧਾਰਾ = section; '
                     'ਥਾਣਾ = police station.',
        romanised=frozenset({'nahin', 'sanu', 'tuhanu', 'mainu', 'gaya', 'ohne', 'dassiya', 'kiha', 'naal', 'vich'})),
    Language(
        'ur', 'Urdu', ('Arabic',), {'Arabic': 'urd_Arab'}, 'urd',
        numbers={**_n('صفر ایک دو تین چار پانچ چھ سات آٹھ نو دس', TEN), **_n('بیس سو ہزار لاکھ کروڑ', BIG)},
        months=tuple('جنوری فروری مارچ اپریل مئی جون جولائی اگست ستمبر اکتوبر نومبر دسمبر'.split()),
        markers={'polarity': ('نہیں', 'نہ', 'مت', 'بغیر', 'بنا'),
                 'approximation': ('تقریباً', 'تقریبا', 'لگ بھگ', 'قریب'),
                 'uncertainty': ('شاید', 'ممکن ہے', 'مجھے لگتا ہے', 'شک'),
                 'reported speech': ('بتایا', 'کہا', 'سنا', 'مطابق', 'بقول')},
        first_person=('مجھے', 'میرا', 'میری', 'میرے', 'ہم', 'ہمارا', 'ہماری', 'ہمارے'),
        roles={'accused': ('ملزم-',), 'complainant': ('مدعی-',), 'witness': ('گواہ-',)},
        police_terms='Urdu: مدعی = complainant; ملزم = accused; گواہ = witness; دفعہ = section; تھانہ = police station.'),
    Language(
        'ta', 'Tamil', ('Tamil',), {'Tamil': 'tam_Taml'}, 'tam',
        numbers={**_n('பூஜ்ஜியம் ஒன்று இரண்டு மூன்று நான்கு ஐந்து ஆறு ஏழு எட்டு ஒன்பது பத்து', TEN),
                 **_n('இருபது நூறு ஆயிரம் லட்சம் கோடி', BIG)},
        months=tuple('ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் மே ஜூன் ஜூலை ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்'.split()),
        markers={'polarity': ('இல்லை', '-வில்லை', 'மாட்டா-', 'அல்ல', '-ாமல்', 'கூடாது', 'இன்றி'),
                 'approximation': ('சுமார்', 'தோராயமாக', 'கிட்டத்தட்ட'),
                 'uncertainty': ('ஒருவேளை', 'சந்தேகம்', 'இருக்கலாம்'),
                 'reported speech': ('கூறினார்', 'கூறினான்', 'கூறினாள்', 'சொன்னார்', 'சொன்னான்', 'சொன்னாள்',
                                     'தெரிவித்தார்', 'கேள்விப்பட்டேன்', '-ின்படி')},
        first_person=('நான்', 'என்', 'எனது', 'என்னை', 'எனக்கு', 'நாங்கள்', 'எங்கள்'),
        roles={'accused': ('குற்றம் சாட்டப்பட்ட-',), 'complainant': ('புகார்தாரர்-',), 'witness': ('சாட்சி-',)},
        police_terms='Tamil: புகார்தாரர் = complainant; குற்றம் சாட்டப்பட்டவர் = accused; சாட்சி = witness; '
                     'பிரிவு = section; காவல் நிலையம் = police station.',
        romanised=frozenset({'naan', 'avan', 'aval', 'illai', 'illa', 'enna', 'sonnaan', 'sonnar', 'vandhaan',
                             'irundhu', 'appo', 'enakku'})),
    Language(
        'te', 'Telugu', ('Telugu',), {'Telugu': 'tel_Telu'}, 'tel',
        numbers={**_n('సున్నా ఒకటి రెండు మూడు నాలుగు ఐదు ఆరు ఏడు ఎనిమిది తొమ్మిది పది', TEN),
                 **_n('ఇరవై వంద వెయ్యి లక్ష కోటి', BIG), 'నూరు': 100},
        months=tuple('జనవరి ఫిబ్రవరి మార్చి ఏప్రిల్ మే జూన్ జూలై ఆగస్టు సెప్టెంబరు అక్టోబరు నవంబరు డిసెంబరు'.split()),
        markers={'polarity': ('లేదు', '-లేదు', 'కాదు', 'లేని', '-కుండా', 'వద్దు'),
                 'approximation': ('సుమారు', 'సుమారుగా', 'దాదాపు'),
                 'uncertainty': ('బహుశా', 'అనుమానం', 'అనిపిస్తుంది'),
                 'reported speech': ('చెప్పాడు', 'చెప్పింది', 'చెప్పారు', 'అన్నాడు', 'అన్నారు', 'విన్నాను',
                                     'ప్రకారం', 'తెలిపారు')},
        first_person=('నేను', 'నా', 'నాకు', 'నన్ను', 'మేము', 'మా'),
        roles={'accused': ('నిందితు-',), 'complainant': ('ఫిర్యాదుదారు-',), 'witness': ('సాక్షి-',)},
        police_terms='Telugu: ఫిర్యాదుదారు = complainant; నిందితుడు = accused; సాక్షి = witness; సెక్షన్ = section; '
                     'పోలీస్ స్టేషన్ = police station.',
        romanised=frozenset({'nenu', 'vaadu', 'aame', 'ledu', 'cheppadu', 'vachadu', 'emiti', 'naaku', 'kaadu'})),
    Language(
        'kn', 'Kannada', ('Kannada',), {'Kannada': 'kan_Knda'}, 'kan',
        numbers={**_n('ಸೊನ್ನೆ ಒಂದು ಎರಡು ಮೂರು ನಾಲ್ಕು ಐದು ಆರು ಏಳು ಎಂಟು ಒಂಬತ್ತು ಹತ್ತು', TEN),
                 **_n('ಇಪ್ಪತ್ತು ನೂರು ಸಾವಿರ ಲಕ್ಷ ಕೋಟಿ', BIG)},
        months=tuple('ಜನವರಿ ಫೆಬ್ರವರಿ ಮಾರ್ಚ್ ಏಪ್ರಿಲ್ ಮೇ ಜೂನ್ ಜುಲೈ ಆಗಸ್ಟ್ ಸೆಪ್ಟೆಂಬರ್ ಅಕ್ಟೋಬರ್ ನವೆಂಬರ್ ಡಿಸೆಂಬರ್'.split()),
        # '-ಲ್ಲ' alone would match ಎಲ್ಲ ("all"); only the past negative '-ಲಿಲ್ಲ' is used as a suffix.
        markers={'polarity': ('ಇಲ್ಲ', 'ಅಲ್ಲ', '-ಲಿಲ್ಲ', 'ಬೇಡ'),
                 'approximation': ('ಸುಮಾರು', 'ಅಂದಾಜು'),
                 'uncertainty': ('ಬಹುಶಃ', 'ಅನುಮಾನ', 'ಸಂಶಯ'),
                 'reported speech': ('ಹೇಳಿದರು', 'ಹೇಳಿದನು', 'ಹೇಳಿದಳು', 'ತಿಳಿಸಿದರು', 'ಪ್ರಕಾರ')},
        first_person=('ನಾನು', 'ನನ್ನ', 'ನನಗೆ', 'ನಾವು', 'ನಮ್ಮ'),
        roles={'accused': ('ಆರೋಪಿ-',), 'complainant': ('ದೂರುದಾರ-',), 'witness': ('ಸಾಕ್ಷಿ-',)},
        police_terms='Kannada: ದೂರುದಾರ = complainant; ಆರೋಪಿ = accused; ಸಾಕ್ಷಿ = witness; ಕಲಂ = section; '
                     'ಪೊಲೀಸ್ ಠಾಣೆ = police station.',
        romanised=frozenset({'naanu', 'avanu', 'avalu', 'illa', 'helidru', 'bandru', 'yenu', 'nanage'})),
    Language(
        'ml', 'Malayalam', ('Malayalam',), {'Malayalam': 'mal_Mlym'}, 'mal',
        numbers={**_n('പൂജ്യം ഒന്ന് രണ്ട് മൂന്ന് നാല് അഞ്ച് ആറ് ഏഴ് എട്ട് ഒൻപത് പത്ത്', TEN), 'ഒമ്പത്': 9,
                 **_n('ഇരുപത് നൂറ് ആയിരം ലക്ഷം കോടി', BIG)},
        months=tuple('ജനുവരി ഫെബ്രുവരി മാർച്ച് ഏപ്രിൽ മേയ് ജൂൺ ജൂലൈ ഓഗസ്റ്റ് സെപ്റ്റംബർ ഒക്ടോബർ നവംബർ ഡിസംബർ'.split()),
        markers={'polarity': ('ഇല്ല', '-ില്ല', 'അല്ല', '-ാതെ', '-രുത്', 'വേണ്ട'),
                 'approximation': ('ഏകദേശം', 'ഉദ്ദേശം', '-ോളം'),
                 'uncertainty': ('ഒരുപക്ഷേ', 'സംശയം', 'തോന്നുന്നു'),
                 'reported speech': ('പറഞ്ഞു', 'അറിയിച്ചു', 'കേട്ടു', 'പ്രകാരം', 'അനുസരിച്ച്')},
        first_person=('ഞാൻ', 'എന്റെ', 'എന്നെ', 'എനിക്ക്', 'ഞങ്ങൾ', 'ഞങ്ങളുടെ'),
        roles={'accused': ('പ്രതി', 'പ്രതിയെ', 'പ്രതികൾ'), 'complainant': ('പരാതിക്കാര-',), 'witness': ('സാക്ഷി-',)},
        police_terms='Malayalam: പരാതിക്കാരൻ = complainant; പ്രതി = accused; സാക്ഷി = witness; വകുപ്പ് = section; '
                     'പോലീസ് സ്റ്റേഷൻ = police station.',
        romanised=frozenset({'njan', 'avan', 'aval', 'illa', 'paranju', 'vannu', 'enikku', 'entha'})),
    Language(
        'or', 'Odia', ('Oriya',), {'Oriya': 'ory_Orya'}, 'ori',
        numbers={**_n('ଶୂନ୍ୟ ଏକ ଦୁଇ ତିନି ଚାରି ପାଞ୍ଚ ଛଅ ସାତ ଆଠ ନଅ ଦଶ', TEN), **_n('କୋଡ଼ିଏ ଶହେ ହଜାର ଲକ୍ଷ କୋଟି', BIG)},
        months=tuple('ଜାନୁଆରୀ ଫେବୃଆରୀ ମାର୍ଚ୍ଚ ଅପ୍ରେଲ ମେ ଜୁନ ଜୁଲାଇ ଅଗଷ୍ଟ ସେପ୍ଟେମ୍ବର ଅକ୍ଟୋବର ନଭେମ୍ବର ଡିସେମ୍ବର'.split()),
        markers={'polarity': ('ନାହିଁ', 'ନାହି', 'ନୁହେଁ', 'ନା', 'ନ', 'ବିନା'),
                 'approximation': ('ପ୍ରାୟ', 'ଆନୁମାନିକ', 'ପାଖାପାଖି'),
                 'uncertainty': ('ବୋଧହୁଏ', 'ହୁଏତ', 'ସନ୍ଦେହ'),
                 'reported speech': ('କହିଲେ', 'କହିଲା', 'କହିଥିଲେ', 'ଜଣାଇଲେ', 'ଶୁଣିଲି', 'ଅନୁଯାୟୀ', 'ଅନୁସାରେ')},
        first_person=('ମୁଁ', 'ମୋର', 'ମୋତେ', 'ମୋ', 'ଆମେ', 'ଆମର'),
        roles={'accused': ('ଅଭିଯୁକ୍ତ-',), 'complainant': ('ଅଭିଯୋଗକାରୀ-',), 'witness': ('ସାକ୍ଷୀ-',)},
        police_terms='Odia: ଅଭିଯୋଗକାରୀ = complainant; ଅଭିଯୁକ୍ତ = accused; ସାକ୍ଷୀ = witness; ଧାରା = section; '
                     'ଥାନା = police station.'),
    Language(
        'ne', 'Nepali', ('Devanagari',), {'Devanagari': 'npi_Deva'}, 'nep',
        # छ is both 6 and "is": left out as a number. Nepali dates use Bikram Sambat months: no month list.
        numbers={**_n('शून्य एक दुई तीन चार पाँच', range(6)), **_n('सात आठ नौ दश', range(7, 11)),
                 **_n('बीस सय हजार लाख करोड', BIG)},
        markers={'polarity': ('छैन', 'छैनन्', 'होइन', 'थिएन', 'थिएनन्', 'भएन', 'नभएको', 'बिना', 'न'),
                 'approximation': ('लगभग', 'करिब', 'झण्डै'),
                 'uncertainty': ('सायद', 'होला', 'शंका', 'मलाई लाग्छ'),
                 'reported speech': ('भने', 'भन्नुभयो', 'भन्यो', 'बताए', 'बतायो', 'सुनें', 'अनुसार')},
        first_person=('म', 'मैले', 'मलाई', 'मेरो', 'मेरा', 'हामी', 'हाम्रो'),
        roles={'accused': ('अभियुक्त-', 'आरोपी-'), 'complainant': ('उजुरीकर्ता-',), 'witness': ('साक्षी-',)},
        police_terms='Nepali: उजुरीकर्ता = complainant; अभियुक्त = accused; साक्षी = witness; दफा = section; '
                     'प्रहरी = police.'),
    # Registry only: translation and OCR codes, no word lists yet (a native speaker should write them).
    Language('kok', 'Konkani', ('Devanagari', 'Kannada', 'Latin'), {'Devanagari': 'gom_Deva'}, 'script/Devanagari'),
    Language('mai', 'Maithili', ('Devanagari',), {'Devanagari': 'mai_Deva'}, 'script/Devanagari'),
    Language('sa', 'Sanskrit', ('Devanagari',), {'Devanagari': 'san_Deva'}, 'san'),
    Language('sd', 'Sindhi', ('Arabic', 'Devanagari'), {'Arabic': 'snd_Arab', 'Devanagari': 'snd_Deva'}, 'snd'),
    Language('ks', 'Kashmiri', ('Arabic', 'Devanagari'), {'Arabic': 'kas_Arab', 'Devanagari': 'kas_Deva'},
             'script/Arabic'),
    Language('doi', 'Dogri', ('Devanagari',), {'Devanagari': 'doi_Deva'}, 'script/Devanagari'),
    Language('brx', 'Bodo', ('Devanagari',), {'Devanagari': 'brx_Deva'}, 'script/Devanagari'),
    Language('mni', 'Manipuri', ('Meetei_Mayek', 'Bengali'), {'Meetei_Mayek': 'mni_Mtei', 'Bengali': 'mni_Beng'},
             None),
    Language('sat', 'Santali', ('Ol_Chiki',), {'Ol_Chiki': 'sat_Olck'}, None),
    Language('si', 'Sinhala', ('Sinhala',), {}, 'sin'),
)}
# v8.6: a reviewed pack lives in spandan/language_packs/<code>.json (written by bench/review_kit.py import-words) and
# replaces the built-in word lists of that language; scripts and codes stay as above. Its digest is what a
# `language_review` ledger entry names, so the review covers exactly the words in the file.
PACK_DIR = Path(__file__).with_name('language_packs')


def _with_pack(lang, path):
    data = json.loads(path.read_text(encoding='utf-8'))
    return replace(lang, numbers={k: int(v) for k, v in data.get('numbers', {}).items()},
                   months=tuple(data.get('months', ())),
                   markers={k: tuple(v) for k, v in data.get('markers', {}).items() if v},
                   police_terms=data.get('police_terms', ''), romanised=frozenset(data.get('romanised', ())),
                   first_person=tuple(data.get('first_person', ())),
                   roles={k: tuple(v) for k, v in data.get('roles', {}).items() if v})


for _code, _lang in list(LANGUAGES.items()):
    if _code not in LEGACY and (PACK_DIR / f'{_code}.json').is_file():
        LANGUAGES[_code] = _with_pack(_lang, PACK_DIR / f'{_code}.json')

SCHEDULED = ('as', 'bn', 'brx', 'doi', 'gu', 'hi', 'kn', 'ks', 'kok', 'mai', 'ml', 'mni', 'mr', 'ne', 'or', 'pa',
             'sa', 'sat', 'sd', 'ta', 'te', 'ur')  # the 22 languages of the Eighth Schedule
# Scripts used by exactly one accepted language in practice: the script alone decides (as Gujarati did before v7.9).
# Devanagari, Bengali and Arabic are shared by several languages and go to model A.
SCRIPT_LANGUAGE = {'Gujarati': 'gu', 'Gurmukhi': 'pa', 'Oriya': 'or', 'Tamil': 'ta', 'Telugu': 'te', 'Kannada': 'kn',
                   'Malayalam': 'ml', 'Ol_Chiki': 'sat', 'Meetei_Mayek': 'mni', 'Sinhala': 'si'}


def get(code):
    return LANGUAGES.get(code)


def name(code):
    lang = LANGUAGES.get(code)
    return lang.name if lang else {'mul': 'Code mixed', 'und': 'Undetermined'}.get(code, code)


def mt_code(code, script=None):
    """IndicTrans2 source code for a language, choosing by script where a language has several."""
    lang = LANGUAGES.get(code)
    if not lang or not lang.mt or code == 'en':
        return None
    return lang.mt.get(script) or lang.mt.get(lang.scripts[0]) or next(iter(lang.mt.values()))


def ocr_code(code):
    lang = LANGUAGES.get(code)
    return lang.ocr if lang else None


_SCRIPT_RUNS = {script: regex.compile(fr'\p{{Script={script}}}') for script in INDIC_SCRIPTS}


def main_script(text):
    """The Indic script with the most letters in `text`, or None."""
    counts = {script: len(pattern.findall(text or '')) for script, pattern in _SCRIPT_RUNS.items()}
    script, count = max(counts.items(), key=lambda pair: pair[1])
    return script if count else None


def is_indic(text):
    return bool(INDIC_LETTER.search(text))


def reviews(path=None):
    path = Path(path) if path else REVIEWS_FILE
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding='utf-8')).get('languages', {})


def coverage(code, review_table=None):
    """{'code', 'status', 'digest', 'categories'}: how far the L1 word checks can check this language."""
    lang = LANGUAGES.get(code)
    if code in LEGACY:
        return {'code': code, 'status': 'reviewed', 'digest': None, 'categories': list(MARKER_CATEGORIES),
                'numbers': True, 'registry': REGISTRY_VERSION}
    if not lang:
        return {'code': code, 'status': 'none', 'digest': None, 'categories': [], 'numbers': False,
                'registry': REGISTRY_VERSION}
    digest = lang.digest()
    reviewed = (review_table if review_table is not None else reviews()).get(code)
    status = 'reviewed' if reviewed and reviewed.get('digest') == digest else ('draft' if lang.has_words else 'registry')
    return {'code': code, 'status': status, 'digest': digest[:16],
            'categories': [c for c in MARKER_CATEGORIES if lang.markers.get(c)], 'numbers': bool(lang.numbers),
            'registry': REGISTRY_VERSION, **({'reviewed_by': reviewed.get('reviewer')} if status == 'reviewed' else {})}


def marker_pattern(terms, boundary):
    """One alternation for a tuple of term fragments, honouring the '-suffix' and 'stem-' conventions."""
    parts = []
    for term in sorted(terms, key=len, reverse=True):
        if term.startswith('re:'):  # a raw expression, bounded on both sides (v8.1)
            parts.append(f'(?<!{boundary})(?:{term[3:]})(?!{boundary})')
            continue
        before = f'(?<!{boundary})' if not term.startswith('-') else ''
        after = f'(?!{boundary})' if not term.endswith('-') else ''
        core = unicodedata.normalize('NFC', term.strip('-')).casefold()
        parts.append(before + regex.escape(core).replace(r'\ ', r'\s+') + after)
    return '|'.join(parts)


def main(argv=None):
    """python -m spandan.languages list | show <code>: coverage of every language, or one pack for review."""
    import argparse
    parser = argparse.ArgumentParser(description=main.__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    show = sub.add_parser('show')
    show.add_argument('code')
    args = parser.parse_args(argv)
    if args.command == 'list':
        for code, lang in LANGUAGES.items():
            c = coverage(code)
            print(f"{code:4} {lang.name:10} {c['status']:9} scripts={','.join(lang.scripts)} "
                  f"mt={','.join(lang.mt.values()) or '-'} ocr={lang.ocr or 'vision/manual'} "
                  f"markers={','.join(c['categories']) or '-'} numbers={'yes' if c['numbers'] else 'no'}")
        return
    lang = LANGUAGES.get(args.code)
    if not lang:
        raise SystemExit(f'unknown language {args.code}')
    print(json.dumps({'code': lang.code, 'name': lang.name, 'digest': lang.digest(), **coverage(lang.code),
                      'pack': lang.pack()}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
