# Real-document test

We tested SPANDAN on real Gujarati police documents supplied for the course
(35 FIRs and 5 chargesheets). The documents stay on the test machine. This
report gives counts only: no names, places, dates or text from them.

## Round 1 — intake (all 40 files)

| What failed | Count | Cause | Fix |
|---|---|---|---|
| `.doc` chargesheets rejected | 4 of 5 chargesheets | Legacy `.doc` import had been removed | Restored (Word or LibreOffice converts) |
| A `.doc` file rejected as invalid | 1 | It was a `.docx` with a `.doc` name | Word format is now detected from the file contents |
| Text cut into tiny passages | 1,851 passages from 35 FIRs; median 17 characters | Gujarati dotted abbreviations (તા., નં., પો.સ્ટે.) read as sentence ends; one-line form fields became passages | Indic abbreviations and list numbers kept inside sentences; short form fragments merged with neighbours |
| One FIR over the 250-passage limit | 1 (573 passages) | Same over-splitting | — |

After the fixes: all 40 files load, 617 passages from the 35 FIRs (median
141 characters), and the largest file has 70 passages.

## Round 2 — translation gate (3 FIRs + 1 chargesheet, 90 passages)

Models: `qwen2.5:3b` and `llama3.2:3b`, both translating every passage.

| Result | Count |
|---|---|
| Passages that passed | **0 of 90** |
| Time | about 5 s per passage on an RTX 4060 laptop |

First failing check per held passage:

| Check | Passages | What was actually wrong |
|---|---|---|
| L1 numbers, dates and roles | 24 | Partly checker false alarms (below), partly real changes |
| L0 English output | 16 | The model returned Gujarati text untranslated |
| L1 meaning markers | 14 | Mostly "No." (number) counted as a negation |
| Model service errors | 9 | Incomplete or malformed model output |
| L2 agreement of the two translations | 13 | The two weak models disagreed |
| Other (language, protected values, L3) | 14 | Mixed |

**Checker false alarms on police forms**, fixed and covered by tests:

- "FIR No.", "Mobile No." read as the word *no*: 59 occurrences.
- Clock times written `ક.18/30` or `… વાગે` not recognised as times.
- List enumerators (`1)`, `(2)`) counted as facts.

**Re-run after the checker fixes:** still 0 of 90. Of the candidate English
translations, 47 still contained Gujarati, and 35 dropped, changed or
invented numbers. The checks were now catching real translation errors.

### Conclusion

The pipeline and the checks worked: no bad translation reached a claim or an
FIR. The two 3B models could not translate Gujarati police text, so nothing
got through. Two weak models also added noise rather than independence.

## Round 3 — model selection

Change: one stronger generator model translates and extracts. A second model
from a different family only **checks** its work: translation faithfulness,
claim support and legal elements. Work is ordered by model (all translations,
then all checks) so the 8 GB GPU swaps models a few times per document
instead of per passage.

Results are recorded below as the evaluation runs.
