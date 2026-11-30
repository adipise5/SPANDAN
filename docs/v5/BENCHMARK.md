# v5 checklist benchmark: protocol and results

How the investigation checklist is measured, on what data, and what v4 and v5 scored. The why and the related work
are in [RESEARCH_NOTES.md](RESEARCH_NOTES.md). Everything here can be rerun with the commands at the end.

## 1. Data

| Set | Documents | Used for |
|---|---|---|
| Real FIRs, Bopal police station, Jan–Feb 2025 | 35 (one is a duplicate upload of 0063; two different FIRs share number 0048) | T1, T2, T4 |
| Real chargesheets, Dhandhuka police station, 2025–2026 | 5 (fatal accident, rash driving, BNS 223, motorcycle theft, jewellery theft) | T3, T4 |

Offence mix of the FIRs: drunk driving (MV Act 185 with Prohibition Act 66(1)(b)) 12; disobeying a notification
(BNS 223) 5; rash driving 3; vehicle theft 2; kidnapping of a girl 3; gambling and betting raids 3; robbery with a
pistol 1; assault by a crowd 2; molestation and assault 1; extortion by money-lenders 1; fatal hit and run 1;
copyright raid 1.

The documents stay on the test machine (`Downloads/FIR-…`, `Downloads/chargesheet-…`); they contain names, phone
numbers and addresses of real people. Only labels, counts and step ids are committed. The texts are extracted with
SPANDAN's own intake (`spandan.intake.extract`) into a scratch folder.

**Split.** Documents sorted by number and alternated into *dev* (18 FIRs) and *test* (17 FIRs); chargesheets
CS-A and CS-C are dev, CS-B, CS-D and CS-E test. Only dev errors were used to change the cue words and the code
after the first run. The first run, before any change, is kept as `results/v5.0_pre_tuning.json`.
Caveat: the author read every document while annotating, so "test" here means "not used for tuning", not "never
seen".

## 2. Annotation

**Situation facts (T1),** `gold_situation.json`. 24 facts per FIR, each true, false or null (the FIR does not let a
reader decide; not scored). Definitions:

| Fact | True when the FIR shows |
|---|---|
| accused_named / accused_unknown | an accused identified by name / an offender not yet identified (including unnamed members of a crowd) |
| accused_caught / accused_absconding | an accused caught or arrested at the time / a *named* accused who ran away or was not found |
| multiple_accused | more than one accused |
| victim_injured / victim_died | anyone hurt (including a hurt section charged) / a death |
| victim_female / victim_minor | the victim of this offence is a woman or girl (offence against her body or modesty, or a missing girl) / under 18 |
| missing_person | a person missing or kidnapped |
| vehicle_involved / vehicle_stolen | a vehicle driven, used or stolen in the offence (not one merely mentioned) / a stolen vehicle |
| property_lost / property_seized | property or money taken from the victim / property seized at the scene |
| weapon_used | a weapon or object used to attack or threaten |
| digital_evidence / financial_trail | phone, app or online activity that is evidence / money moved by bank, cheque or online transfer |
| alcohol | the accused was drunk |
| public_place | road or public place (where cameras are likely); not an address mentioned elsewhere |
| police_complainant | a State complaint by a police officer |
| group_offence | a crowd or unlawful assembly |
| road_accident / hit_and_run | a road accident / the driver left the scene |
| threat | a threat was made |

Single annotator (the project author, AI-assisted), done before the extractor was written. During error analysis
three labels were found wrong with an unambiguous quote and corrected; each correction is logged in the gold file
(`adjudication`): 0048b names three accused on its accused line; 0107 describes a ₹1,50,000 online betting credit;
0023 records a formal arrest.

**Reference checklist (T2).** For each FIR: the v5 rules applied to the gold facts and the corrected sections
(0058's sections are only in its closing index). It therefore measures *extraction*, assuming the rules are right;
it cannot show that the rules themselves are legally right. A bug in shared code shows up in both (see 4.6).

**Steps taken (T3),** `gold_chargesheets.json`. For each real chargesheet, the steps the IO recorded: the roles in
the witness list (inquest panch, scene-visit panch, FSL officer who examined the scene, doctor who gave the injury
certificate or PM note, RTO officer who inspected the vehicle, the officer who issued the disobeyed notification)
and the notes (FIR sent to the court, arrest memo, released on a BNSS 35(3) notice, absconders shown in red,
CCTV footage seized). 24 steps in all, mapped to v5 step ids. This label does not depend on either system.

**Completion (T4),** `gold_completion.json`. Steps an FIR records as already done or started (the drunk-driving
condition panchnama in all 12; FSL requested in the fatal accident; RC copy produced; raid formalities and
seizures).

## 3. Tasks and metrics

- **T1 situation:** per fact and micro-averaged precision, recall, F1 and accuracy over the non-null labels.
  *Unknown* answers are counted as abstentions (wrong for accuracy; a missed positive for recall).
- **T2 checklist:** micro precision, recall and F1 over (FIR, step) pairs, excluding POLICE_REPORT (proposed for
  every case by both versions). Steps the reference cannot decide (they depend on a null fact) are not scored.
  Also: recall of *law*-level steps, and P/R/F1 on *case-specific* steps (excluding steps that apply to every FIR
  and discretionary leads), which removes the easy wins. v4's checklist lines are mapped to step ids by a fixed
  table (`V4_MAP` in `run_benchmark.py`); on average 0.49 of its ~10 lines per FIR map to nothing.
  95% intervals by bootstrap over FIRs (2000 resamples). **Legal flag:** v4 proposes arrest where the reference
  says notice (named accused, punishment ≤ 7 years, not caught).
- **T3 chargesheet concordance:** recall of the 24 steps the IOs took, by each version, given only the charge
  paragraph (sections and "તે એવી રીતે કે…"), i.e. what was known at the start; the witness list and notes are cut
  off. Precision is not meaningful here: an IO's record omits steps that should have been done.
- **T4 completion:** precision and recall of "done in the record" against T4 gold on the FIRs, and against the T3
  steps on the full chargesheets.
- **T5 burden:** steps per case, steps to do now, questions per case, runtime.
- **T6 officer effort:** the actions an officer needs to bring the app's list to the reference for an FIR: answer
  a question, dismiss a step that does not apply, add a required step the app missed, mark a step done that the
  app did not see in the record, reopen one it wrongly saw as done. Reported per FIR, with the share of FIRs that
  need no action at all ("zero touch"). The design goal is that the app does the work and the officer confirms,
  so this number should fall without accuracy falling.

## 4. Results

### 4.1 Headline (v5.1 = after dev-only tuning; all 35 FIRs unless marked)

| | v4 | v5.0 (first run) | v5.1 |
|---|---|---|---|
| T1 situation facts, micro F1 (test) | n/a (v4 has no fact model) | 0.954 | **0.965** |
| T2 checklist F1 (all) | 0.667 [0.603, 0.725] | 0.973 | **0.983** [0.968, 0.997] |
| T2 checklist F1 (test) | 0.649 | 0.970 | **0.972** |
| T2 recall of law-level steps (all) | 0.596 | 0.993 | **0.996** |
| T2 case-specific steps F1 (all · test) | 0.683 · 0.659 | not measured | **0.976 · 0.962** |
| Arrest proposed where notice is the default | 8 FIRs | 0 | **0** |
| T3 steps IOs actually took, proposed at the start | 11/24 = **0.46** | 0.71 | **17/24 = 0.71** (0.75 with "may apply") |
| T4 completion on FIRs, P / R | none (v4 has no completion) | 0.75 / 0.57 | **0.88 / 1.00** |
| T4 completion on chargesheets, P / R | none | 0.88 / 0.29 | **0.95 / 0.75** |
| Steps per FIR (open + done) | 10.3 lines | 12.4 | 12.4 (5.8 to do now) |
| Questions asked per FIR | 0 | 0.20 | 0.17 |
| T6 officer actions per FIR to reach the reference | 6.46 | not measured | **0.63** (0.17 questions + 0.46 corrections) |
| T6 FIRs needing no officer action | 0% | not measured | **74%** |
| Runtime per FIR | ≈2 ms | 3.6 ms | ≈4 ms (rules only) |

The v4→v5.1 difference in T2 F1 is +0.318, 95% interval [0.262, 0.376]. T3 rests on 24 steps in 5 chargesheets:
it shows the direction (v5 proposed 6 more of the steps IOs took), not a precise size.

### 4.2 What v4 missed most (T2, FIRs where the reference requires the step)

FIR copy to the informant 35; previous record 29; notice of appearance 26; victim update within 90 days 12;
forensic team (≥ 7 years) 8; order and complaint for BNS 223 5; expert examination 5; CCTV 5; tracing the unknown
accused 4; video of seizure 4; ownership proof 4; identification parade 4; age proof 4. The first two are easy
(universal or discretionary); the case-specific metric excludes them and v4 still scores 0.68.

### 4.3 T3, per chargesheet

| | Offence | Steps the IO took | v4 proposed | v5 proposed | v5 missed, and why |
|---|---|---|---|---|---|
| CS-A (dev) | fatal accident | 8 | 4 | 7 | forensic team: BNS 106(1) is 5 years, so 176(3) does not require it; the IO sent FSL anyway |
| CS-B (test) | rash driving, caught | 2 | 1 | 2 | — |
| CS-C (dev) | BNS 223 | 3 | 1 | 2 | arrest: the IO arrested and bailed; the rules propose a notice for a one-year offence |
| CS-D (test) | motorcycle theft | 2 | 2 | 2 | — |
| CS-E (test) | jewellery theft from a bus | 9 | 3 | 5 | arrest, absconder, seizure, tracing: the charge paragraph does not say the accused were unknown at first, were later arrested with the gold, or that some ran away |

Two of v5's "misses" are arguably the rules being right and practice differing (CS-C), or practice going beyond the
law (CS-A). Both are candidate rule changes for legal review, not tuning: the forensic visit in deaths could become
a *proof*-level step.

### 4.4 Situation facts, per fact (T1, all FIRs, v5.1)

All 24 facts score F1 ≥ 0.86. Errors (fp/fn/abstain): accused_named 0/1/2; victim_minor 1/0/0 (a two-year-old
daughter of the dead victim mentioned in passing); weapon_used 1/0/0 ("pipes" loaded in the vehicle);
digital_evidence 1/0/0 (the victim worked for a delivery app); alcohol 1/0/0 (liquor bottles found in a betting
raid, no Prohibition section charged: arguably a missed charge, not a reading error); public_place 2/1/2 (a
construction site "on X road"); victim_injured and victim_female 0/0/2 each (asked, not guessed). Abstention:
8 of 836 labels (1%), which become questions to the officer: 0.17 per FIR.

### 4.5 Ablations (T2 F1, all · test; T4 completion recall on FIRs)

| Configuration | T1 F1 | T2 F1 | case-specific F1 | T4 recall |
|---|---|---|---|---|
| v5.1 (full documents, Gazette punishment) | 0.978 | 0.983 · 0.972 | 0.976 · 0.962 | 1.00 |
| Header and brief facts only (v4's view of the document) | 0.975 | 0.990 · 0.982 | 0.987 · 0.978 | **0.00** |
| Punishment from the section schedule, not the Gazette subsection | 0.978 | 0.978 · 0.970 | 0.967 · 0.958 | 1.00 |

Reading: (a) on these FIRs the brief facts summarise the case well enough that reading the whole narrative does
not improve fact extraction; it costs a little precision (stray mentions of vehicles, places, ages). The narrative
is what makes completion and dynamic updates possible, and a later statement is often the only source of a fact,
so v5 keeps reading it. (b) Reading the subsection's punishment from the Gazette text changes the outcome in
3 FIRs (for example extortion under BNS 308(5) is 10 years; the section-level schedule says 7), which flips arrest
versus notice.

### 4.6 What the benchmark caught during development

- **A punishment-parser bug in the shared code.** BNS 351(3) describes a threat "to cause an offence punishable
  with … imprisonment for life" and is itself punishable with 7 years. The first parser read the description and
  treated 351(3) as a life offence, which proposed arrest and a forensic team in a molestation case. Because the
  reference checklist uses the same parser, T2 did not see it; the ablation diff did. Now only "shall be punished
  with" clauses are read, and 26 sections are checked in the tests.
- **Generic completion words.** "બાતમીદાર" (informant) appears in every chargesheet form, so "raid on prior
  information" was marked done everywhere. Completion cues were narrowed, and "done although not required" is
  shown only for evidence steps (scene, forensic, inquest, injury, inspection, statements, notice, arrest).
- **A test leak, removed.** One scene-visit cue was first taken from a test chargesheet; it was removed before
  the numbers above.

### 4.7 Small models reading the facts (CPU-class, quote-checked)

Each model gets the brief facts and the first 6000 characters, a JSON schema with the 24 facts, and must quote the
words each answer rests on; an answer whose quote is not in the FIR word for word is discarded (abstention).
Temperature 0, seed 7, Ollama, laptop GPU.

| Reader | P | R | F1 | Abstained | Time per FIR |
|---|---|---|---|---|---|
| Rules (v5.2) | 0.968 | 0.989 | 0.978 | 8 / 836 | ≈4 ms |
| qwen3:4b alone | 0.911 | 0.617 | 0.736 | 567 / 836 | ≈20 s (5 of 35 replies were broken JSON) |
| Rules, qwen3:4b filling only the unknowns | 0.968 | 0.989 | 0.978 | 7 / 836 | |
| gemma3:4b alone | 0.641 | 0.694 | 0.667 | 631 / 836 | ≈13 s (1 of 35 broken JSON) |
| Rules, gemma3:4b filling only the unknowns | 0.953 | 0.995 | 0.973 | 4 / 836 | |

Reading: the 4B model is less precise than the rules (0.91 against 0.97) and, once quotes are checked, abstains on
two thirds of the facts: most of its quotes are paraphrases or English, not the FIR's words. Used only where the
rules abstain, it answered 1 of the 8 open facts (correctly), taking questions per FIR from 0.17 to 0.14 and
officer actions from 0.63 to 0.60, with no change to checklist accuracy. The rules therefore stay on the hot path;
the model is a fallback whose answers are quote-checked, never an override.

gemma3:4b is the cautionary case for automation. Filling the unknowns it answers 4 of the 8 (questions per FIR
0.17 → 0.11) but some answers are wrong even with a verbatim quote, so checklist F1 falls (test 0.972 → 0.963) and
officer actions *rise*, 0.63 → 0.69: each wrong answer costs a correction, and a correction is worse than a
question because the officer must first notice it. Fewer questions is not less work. Neither model is switched on
in the app; a model fill would be shown as "read by the model, please confirm", which is still a question.

## 5. Threats to validity

- Small, single-station data; drunk-driving FIRs are a third of it and are easy. Per-fact numbers rest on a handful
  of positives (one death, one hit and run, two crowds).
- Single annotator; no agreement statistic yet. The author also wrote the rules, so the reference checklist shares
  the author's reading of the law.
- T2 is not independent of the rules (section 2). T3 is independent but small.
- The FIRs and chargesheets are different cases, so T3 uses the chargesheet's own charge paragraph as the "start of
  investigation" view.

## 6. Reproduce

```powershell
# 1. extract the local documents to text (stays outside the repository)
.\.venv\Scripts\python.exe bench\checklist\extract_texts.py --out $env:TEMP\spandan-texts "$HOME\Downloads\FIR-20261106T154650Z-1-001\FIR" "$HOME\Downloads\chargesheet-20261106T154650Z-1-001\chargesheet"
```

```powershell
# 2. rules only, and the two ablations
.\.venv\Scripts\python.exe bench\checklist\run_benchmark.py --texts $env:TEMP\spandan-texts --out bench\checklist\results\v5.1_ablation_none.json
```

```powershell
.\.venv\Scripts\python.exe bench\checklist\run_benchmark.py --texts $env:TEMP\spandan-texts --ablation header_only --out bench\checklist\results\v5.1_ablation_header_only.json
```

```powershell
# 3. a small model reads the facts (Ollama running), then scored alone and filling the rules' unknowns
.\.venv\Scripts\python.exe bench\checklist\model_situation.py --texts $env:TEMP\spandan-texts --model qwen3:4b --out bench\checklist\results\model_situation_qwen3-4b.json
```

```powershell
.\.venv\Scripts\python.exe bench\checklist\run_benchmark.py --texts $env:TEMP\spandan-texts --model-situation bench\checklist\results\model_situation_qwen3-4b.json --out bench\checklist\results\v5.2_with_model_qwen3-4b.json
```

Unit tests: `python -m unittest tests.test_checklist_v5`.
