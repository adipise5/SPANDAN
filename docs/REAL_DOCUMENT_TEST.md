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

### Bake-off: which model writes? (20 real passages, same prompt, RTX 4060)

| Model | Untranslated | L1 numbers and markers both pass | Time per passage | Reading the output side by side |
|---|---|---|---|---|
| `qwen2.5:3b` (round 2) | 4 | — | 2.0 s | Often copied Gujarati back |
| `qwen3:8b` | 0 | 15 | 2.6 s | Invented an "accused" in a passage about police officers; romanized one address |
| `gemma3:12b` | 0 | 15 | 12.4 s | Most faithful: kept police roles, expanded taluka/district/mobile abbreviations |

The rule checks scored the two larger models the same; only reading the pairs showed the difference. That is
why model B's independent review (L2) exists.

### Round 3–4: what still failed, and why

| Failure | Cause | Change |
|---|---|---|
| Numbers "added" in English | The translator saw neighbouring passages and copied facts from them | Translation sees only its passage |
| `⟦TAG1⟧` placeholders in the English | Model invented protected-value tokens | Prompt forbids new tokens; L0 still catches them |
| Times and number words (`દશેક વાગ્યે`, "about ten o'clock") | Exact role-and-order comparison across languages | L1 now requires every number written in digits to survive and amounts to keep their order; words go to model B |
| Passages over 750 characters | Long comma-chained FIR sentences | Split at clause breaks |
| L3 slot mismatches on correct translations | Facts extracted separately from Gujarati and English never matched exactly | L3 now structures the English only; source fidelity is L1 plus model B's review |

### Round 5 — first real passes (gemma3:12b writes, qwen3:8b checks, GPU)

| FIR | Passages | Passed every check | Claims extracted |
|---|---|---|---|
| Theft | 15 | **7** | 18 |
| Rash driving | 13 | **3** | 9 |

Held passages carried a specific question for the officer (polarity, quantity or statement). No passage was
released with a detected error.

## Round 6 — target hardware: CPU only, 16 GB RAM

The workstation that will run SPANDAN has an i7 CPU, 16 GB RAM and no GPU, so models must be 3–4B. With no GPU
there is also no swapping: both models and the embedding model stay in RAM. `SPANDAN_CPU_ONLY=1` reproduces
this on a machine with a GPU.

### CPU bake-off (20 real passages)

| Model | Untranslated | Romanized | L1 numbers pass | Time per passage (CPU) | Reading the output |
|---|---|---|---|---|---|
| `gemma3:4b` | 0 | 0 | 19 | 18 s | Best meaning on narrative; one empty result; stray Devanagari in a name |
| `qwen3:4b` | 0 | 1 | 17 | 14 s | Better with names in header lines; garbled two narrative passages |

Chosen: `gemma3:4b` writes, `qwen3:4b` checks. Both mistranslated "પીધેલ હાલત" (in a drunken state), which is now
in the police vocabulary.

### End to end on CPU (theft FIR and rash-driving FIR)

| FIR | Passages | Passed every check | Time |
|---|---|---|---|
| Theft | 15 | 5 | about 18 min |
| Rash driving | 13 | 4 | about 28 min |

**Claims are the weak stage with 4B models.** The first run cleared 1 of 5 claims: the writer and checker worded
fields differently, and multi-passage batches failed to parse. After recording wording differences instead of
failing on them and extracting one passage per call: 18 claims, 1 cleared. Most of the rest put actor or object
words in a field that are not in the quote (for example "unknown person"), which the grounding check correctly
rejects. A stricter extraction prompt did not help (14 claims, 2 cleared). With so few cleared claims, section
analysis found the registered section among its candidates for the theft FIR but could not confirm the elements,
and had no evidence for the rash-driving FIR.

**Takeaway.** On a CPU-only workstation, SPANDAN reliably holds what it cannot verify, but most of the work still
goes to the officer. The design scales with the hardware: the same pipeline with `gemma3:12b` on a GPU passed
nearly half of the passages of the best FIR.
