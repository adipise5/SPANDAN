# SPANDAN versions

Each version of the pipeline and the app is kept so they can be compared. A version is a git branch plus an
annotated tag on its last commit:

| Version | Branch | Tag | One line |
|---|---|---|---|
| v1 | `v1-baseline` | `v1.0` | LangGraph case pipeline; every passage goes through translate → check → claims |
| v2 | `v2` | `v2.0` | Instant case brief from the form, models only on the narrative, caches, batch upload, cross-case links |
| v3 | `v3` | `v3.0` | Officer decisions beside the original: brief and English up front, fair model scheduling, FIR and chargesheet drafting, Docker only |
| v4 | `v4` | `v4.0` | Source-backed evidence node, bilingual brief with rule English for the header, rule checks for mistranslations that passed v3 |
| v5 | `v5` | `v5.0` | Investigation checklist from a situation model and cited rules: three-valued, asks when unsure, updates from the case file; benchmarked on real FIRs and chargesheets |
| v6 | `v6` | `v6.0` | Generic reader: retrieval + one narrow question to a small model, per-fact trust measured on dev, officer sees untrusted readings as suggestions |
| phase 1 | `phase1-measurement` | (none yet) | Fail-closed NLI checks, number-word anchors, local-only model enforcement, benchmark kit; see [PHASE1.md](PHASE1.md) |

To run an old version next to the current one:

```powershell
git worktree add ..\SPANDAN_v1 v1-baseline
Copy-Item -Recurse models ..\SPANDAN_v1\     # the NLI model is not in git
```

Every version is measured with the same script on the same real FIRs (`bench/bench_pipeline.py`, below). The real
documents stay on the test machine; the results in `bench/results/` hold counts and timings only.

---

## v1 (baseline, tag `v1.0`)

What it is: the state on `main` at commit `fabf075`, described in [ARCHITECTURE.md](ARCHITECTURE.md) as it was then.
One LangGraph `StateGraph` per case. After upload, `route` sends all text to `translate` (model A, `gemma3:4b`),
then `check_translation` (model B, `qwen3:4b`: statement split "Frame", review, second translation, NLI), then
`extract_claims` (A extracts, B and NLI verify), then the officer gates.

### What we measured on v1 (real Gujarati FIRs)

See the results table under v2. In short, on an RTX 4060 laptop GPU:

- about **4 minutes per FIR** before the officer sees anything useful, and on a CPU-only workstation 18–28 minutes
  ([REAL_DOCUMENT_TEST.md](REAL_DOCUMENT_TEST.md));
- the **statement split (Frame) alone used about 45% of model time**;
- most passages the officer was asked to fix were **form header lines** (crime number, names, addresses), not the
  complaint narrative;
- the money-lending FIR (`…0057`) **crashed the case pipeline** (`KeyError: 'quote'` in the claim graph), so that case
  never reached an officer;
- every FIR page, section analysis and plan request **re-validated the whole legal KB: 43 s each time**.

---

## v2 (tag `v2.0`)

Goal: the most useful investigation assistant by the end of the day, with the same constraints: everything offline,
LangGraph at the centre, small CPU-friendly models (`gemma3:4b`, `qwen3:4b`, MiniLM NLI, `bge-m3`). No model was
changed; the gains come from not asking the models to do what rules do better, and from not repeating work.

### The changes, and why

**1. A `brief` node: the case sheet in under a second, before any model runs.**
*Why:* a Gujarat FIR opens with a fixed, officer-filled header: crime number and sections, complainant, accused,
time and place of offence, time of report, registering and investigating officer, and brief facts (ટુંકી વિગત).
v1 sent these lines through translation like any other text, where small models fail on them (names, abbreviations,
no verbs). Rules read them reliably.
*What it does* (`spandan/brief.py`): reads those fields with patterns written from the 35 real FIRs; converts
Gujarati digits; recognises police ranks (અ.હે.કો. → Armed Head Constable); romanises names for English readers;
reads vehicle numbers written in Gujarati letters (જીજે ૦૧ એસ આર ૬૮૧૦ → GJ01SR6810), chassis and engine numbers,
mobiles and amounts. Every field keeps the exact source quote it came from (hover in the UI). Cited sections are
looked up in the KB (offence, punishment, cognizable, bailable, court, elements). Chargesheets get their own reader
(chargesheet no., FIR no., accused, witnesses, panch, muddamal, IO) and a BNSS 193 completeness check.
*In the graph:* `route` sends an unbriefed case to `brief` first; `brief` returns to `route`.
*Result:* on 35 real FIRs the crime number, police station, sections, offence time/place and report time are found
in 34 of 35 (the 35th uses a different form), in about 2 ms per document.

**2. Form lines skip the models.**
*Why:* the header lines are already in the brief, and they were most of what v1 asked the officer to fix.
*What it does:* `brief.triage()` marks header lines (except the brief facts) and the closing formula/signature block
as `form`. They are not translated, not counted as pending, and the officer can send any of them for translation
with one click ("Translate and check this line").
*Result:* 225 of 609 passages (37%) in the 35 FIRs need no model.

**3. Checks the officer can act on.**
The brief lists facts that contradict each other or the law in force: report date before offence date (found in a
real FIR: offence 30-12-2024, reported "14-01-2024"); IPC cited for an offence after 1 July 2024, with the BNS
counterpart (three real FIRs cite IPC 188 for 2025 offences; BNS 223 applies); BNS cited for an older offence. It also
lists header facts the form does not show, and an investigation checklist built from the sections, the accused
(unknown → trace; named → arrest procedure; absconding → named), the property, and special-law checklists
(MV Act 185: breath analyser, medical certificate…; Gambling Act 12: raid panchnama, cash and cards…).

**4. Cross-case links.**
*Why:* an investigator wants to know whether a vehicle, phone or person already appears in another case.
*What it does:* each brief records its identifiers; the brief view lists other cases that share one. Officers' own
numbers are excluded (they appear in every case they file).
*Result:* in the 40 real documents, vehicle GJ08BL7490 appears in two different drunk-driving FIRs.

**5. Batch upload with instant briefs.**
*Why:* a station receives many FIRs; v1 took one file at a time, and with one background worker the 40th file
would wait for the model work of the first 39.
*What it does:* the upload form takes many files. A second, rules-only worker runs each new case's LangGraph thread
through `brief` and stops before the first model node (`interrupt_before`), then hands the same thread to the model
worker. *Result:* 40 real documents uploaded at once all had their brief within seconds of the KB being loaded.

**6. The KB is validated once, not on every request.** (`component3.load_release`)
*Why:* KB validation re-reads the Gazette sources: 43 s on the laptop, repeated on every FIR page and analysis in
v1. *What:* the validated release is kept in memory while no KB file changes (the key is every file's size and
modification time). It is also warmed in the background at start-up. *Result:* 43 s → 0.01 s per request.

**7. Model calls are not repeated.**
- *Frame retry with feedback.* v1 retried the statement split with the identical request. All calls use temperature
  0 and a fixed seed, so the retry returned the identical answer: a second slow call for nothing. v2's retry tells
  model B which words its first answer missed.
- *Response cache.* An exact-request cache (`models.ResponseCache`, keyed by the full request and the model
  digest) makes re-runs, rechecks and duplicate uploads free. The real FIR set contains a duplicate ("- Copy").
- *keep_alive 30 min.* Both models stay loaded while an officer works, so the next step does not wait for a reload.

**8. Better text for the models.**
- *Segmentation.* Short Gujarati abbreviations (પ્રા.લી., રહે., મો.સા.) no longer end a sentence: 847 → 784
  passages over the 40 documents, fragments under 60 characters 64 → 41.
- *Unspaced documents (two experiments, both dropped).* 4 of 35 FIRs were typed with no spaces between words.
  (a) Their Word files keep many words in separate runs, so we restored a space at every run boundary between
  Gujarati letters. On the unspaced theft FIR this raised passages that cleared every check from 1 to 3 and verified
  claims from 2 to 3, but run boundaries also fall inside words (ફરી યાદી, પો લીસ): the stored text broke and the
  brief lost the complainant. Reverted. (b) Telling the translator "this passage has no spaces" instead gave 0
  passes on the same FIR. Removed. Next version: respace only the copy sent to the translator, never the stored text.

**9. Bug fix.** The claim graph read a `quote` field that events do not have; any passage with two claims joined
by a clause cue stopped the case. v2 reads the quote from its offsets (`claim_graph._links`).

### Docker (added to v2 after the `v2.0` tag)

**Why:** Running v2 natively means installing Python, Ollama, LibreOffice and Tesseract and running four commands, and on Windows the paths differ.
With Docker, any machine with Docker gets the same environment with one setup command and one `up`.
That helps when comparing versions, because each version runs the same way.

**What:**
- `Dockerfile` builds the app image. It contains Python 3.13, LibreOffice for `.doc` files, and Tesseract with eng/guj/hin plus Poppler for scans. It runs as a non-root user.
- `docker-compose.yml` runs the app next to the official `ollama/ollama` image.
- A `setup` profile downloads the models once.
- `docker-compose.gpu.yml` adds an NVIDIA GPU.

The code needed three small changes:
- `SPANDAN_OLLAMA_URL` points the app at the Ollama container. The default is unchanged.
- `SPANDAN_HOST` lets the app bind inside the container. The default is still `127.0.0.1`.
- `setup_models` pulls through the Ollama HTTP API when the `ollama` binary is not on the PATH.

**Checked:**
- The image builds at 1.1 GB, including LibreOffice and Tesseract.
- `setup` found the models and the stack started healthy, with both models and NLI ready.
- A demo FIR uploaded into the container produced the brief, including the IPC-after-2024 warning, and the models processed its passages.
- The case survived a container restart and its work resumed.
- Once the KB had loaded, a new upload had its brief in 0.7 s, linked to the earlier case through the shared vehicle.
- The 63 tests still pass natively.

**Unchanged:**
- The pipeline, the models and every check.
- Offline running: the only network step is the one-off model download.
- Loopback only: compose publishes the port on `127.0.0.1`.

### Results: v1 vs v2

Same three real FIRs, same models (`gemma3:4b` writes, `qwen3:4b` checks), a fresh case and cold caches for each.
Full numbers, including model calls and time by role and why each passage was held: `bench/results/summary.json`.

**Drunk-driving FIR (MV Act 185), CPU only: the target workstation**

| | v1 | v2 |
|---|---|---|
| First useful information for the officer | 23.7 min (nothing until the gate) | **2 s** (case brief) |
| Time until the case waits for the officer | 23.7 min | **19.3 min** (−18%) |
| Model calls | 52 | **40** |
| Passages held for the officer to fix | 8 | **1** |
| Claims verified / escalated | 3 / 5 | 3 / **2** |

**Laptop GPU (RTX 4060)**

| FIR | | v1 | v2 |
|---|---|---|---|
| Drunk driving (MV Act 185) | time to officer · model calls | 236 s · 62 | **159 s · 31** |
| | held for officer · claims verified | 7 · 1 | **2 · 4** |
| Money lending (BNS 308) | time to officer | **crashed**, never reached an officer | **472 s**, 4 claims verified |
| Theft, typed without spaces (BNS 303(2)) | time to officer · model calls | 222 s · 57 | **93–163 s · 20–26** |
| | passages cleared · claims verified | 4 · 3 | 0–1 · 0–2 (3 · 3 with the respacing experiment) |

The theft FIR is the one case where v2 clears fewer passages than v1. It is one of the 4 FIRs typed without spaces;
v1's cleared passages likely included header and closing lines that v2 now leaves to the brief, but v1's run did
not record which passages passed, so this is not confirmed. Restoring word breaks for the translator is the most
promising fix (see the experiments above) and the first item for v3.


### What did not change, and what is next

- The models, prompts for translation and claims, the checks L0–L3 and the officer gates are unchanged: v2 is
  faster and asks less of the officer without lowering any check.
- The weak stage is still 4B translation of narrative Gujarati. Next (v3): respace only the translator's copy of
  unspaced FIRs; split a passage in two when the translator runs past its 900-token budget (7 passages of the
  money-lending FIR, about 40% of its translation time); give the translator the brief's names and numbers as
  protected values.
- The brief's patterns were written from one police station's forms. A different layout yields fewer fields; the
  brief then says what it did not find instead of guessing.

---

## How to measure a version

```powershell
.\.venv\Scripts\python.exe bench\bench_pipeline.py --repo <checkout> --label "vN GPU" --out bench\results\vN_gpu.json FIR1.docx FIR2.docx ...
```

Each file becomes a fresh case in a temporary folder (cold caches). The script waits until the graph stops at an
officer gate and records: time to the gate, time to the first brief, passages by status, claims by status, model
calls by role with time, and the reason for every passage held for the officer. Set `SPANDAN_CPU_ONLY=1` to
reproduce the CPU-only workstation.

## v3 (tag `v3.0`)

Goal (from [V3_HANDOFF.md](V3_HANDOFF.md)): the officer reaches a correct, traceable decision on an unfamiliar case
faster. The unit of machine work is a small batch of passages; the unit of officer work is one decision with the
original evidence beside it. Same constraints: offline, LangGraph at the centre, `gemma3:4b` and `qwen3:4b` on CPU.
v3 runs in Docker only (`docker compose up -d --build`); the native venv is kept for the unit tests.

### The changes, and why

**1. Header text the brief does not hold now reaches the models** (`brief.residual`). *Why:* v2 skipped a header
passage once the brief recognised its form label, so a witness remark typed between two header rows was never
translated. v3 subtracts the values the brief read and the form words; a passage is skipped only when the rest has
no narration. On the 35 real FIRs this returned 29 lines to the models (184 → 155 skipped), 22 of them from one FIR
whose whole narrative v2 skipped. Vehicles now point at the line they came from.

**2. Linked cases respect access and show both source lines.** A case shared with an officer lists only linked cases
that officer may open. Each shared identifier shows the line in both cases, and the officer records whether the
link matters (follow up / not relevant) with a reason.

**3. Fair model scheduling** (`pipeline.py`). *Why:* v2's worker finished one case before starting the next, so a
second complaint waited behind a long first one, and an officer action on a busy case failed after 5 s ("checks are
still running"). v3 translates 4 passages, checks one batch and extracts one batch per pass; after a batch, a case
hands the worker to a waiting case or officer action. Each run does at least one batch before it can yield, so two
cases cannot pass the worker back and forth without work. Officer actions wait up to 180 s and then run to their gate.

**4. The officer's view of a held passage.** The brief and its English are on the case overview and in a
**Brief and English** tab. A held passage says in plain words which check failed and shows both model translations.
Choosing one sends it back to the checker against the original (rule checks, independent review, a fresh second
translation and the NLI contradiction check); the source text is never replaced by English.

**5. Claim review that does not dead-end.** One decision can correct several details, and a refusal names the detail
that is not in the quote. When the models miss a sentence of a statement, the officer can add it as a checked detail:
the statement's exact words are the quote, the act must use those words, and the negation, hearsay, suspicion and
value checks must pass. Before v3 the only choice was "leave open", which blocked the statement's impact check.

**6. FIR help.** The app pre-ticks the BNS sections on the form and the BNS counterparts of IPC sections, offers
Use / Reject / Decide later with a reason for every suggested section, and pre-fills the officer fields (station,
place, complainant, accused, property) from the brief and the checked claims, each with its source. The draft says
whether it is ready, approved or registered.

**7. Investigation and impact.** Attachments are named by file. A new statement's impact check on a large case
covers every detail of the new statement and the most direct earlier events (24 in all), says what it left out,
and is then advice only: it is not published as the section analysis and does not change the plan.

**8. Section elements.** Element support now rests on the one claim both models cited (exact quote, affirmed,
first-hand, not uncertain, entailment ≥ 0.75), not on every claim model A listed; verification that could not
decide says so (`verification_unavailable`) instead of "missing".

**9. Documents tab, chargesheet drafting (below), Docker only, `bench/bench_contention.py`.**

### Reviewed by a second model

The v3 diff was reviewed by Codex (`gpt-6.2-astra`, read-only). It found a scheduler livelock (two cases yielding to
each other before doing work), that choosing a translation replaced the source (so the re-check compared English
with English), unground officer-added acts, and partial impact results being published. All four were fixed with
tests; see the commit "v3 step 4". Open items from that review are listed under **Still open** below.

### Results: v2.1 vs v3

Two real FIRs uploaded together, the long money-lending FIR (A) first and the short drunk-driving FIR (B) right
after; same models, cold caches, a fresh data folder per version; laptop RTX 4060 (`bench/bench_contention.py`, one
run each). Seconds from upload:

| | v2.1 | v3 |
|---|---|---|
| B: first checked passage | 703 | **176** (−75%) |
| B: first verified claim | 735 | **199** (−73%) |
| B: waits for the officer | 735 | **445** (−39%) |
| A: first checked passage | 493 | **57** (−88%) |
| A: first verified claim | 601 | **394** (−35%) |
| A: waits for the officer | **601** | 685 (+14%) |
| Both done · model calls | 735 · 119 | **685 · 114** |
| Brief, each case | 2 | 2 |
| Passages held for the officer (A · B) | 14 · 2 | 15 · 2 |

v3 gives the second case the worker between batches, so the short FIR reaches its officer about 5 minutes earlier
and both cases show checked text within 3 minutes. The cost is the long case: it now shares the worker and reaches
its gate 84 s later. Total work went down slightly (5 fewer model calls, mainly statement splits). The money-lending
FIR holds one more passage than in v2.1: header text with narration now goes to the models instead of being skipped.

**v3 in Docker, CPU only** (the target workstation): the fictional demo complaint (16 passages) showed its brief
about a minute after the container started, including the one-time KB load, and reached the first officer gate after 22 minutes.

**One source-backed decision, end to end** (fictional demo case, witness Rameshbhai, Gujarati line H10
"હું તેને ફરી જોઉં તો ઓળખી શકું છું"): model A wrote "I won't be able to recognize him", a negation; the
cross-translation check held it (the two English versions contradicted each other). The officer read both versions
beside the original and chose version 2. The choice went back to the checker with the Gujarati as the source: rule checks,
model B's independent review, a fresh second translation and NLI (entailment 0.99 both ways) all passed, and
"I can recognize him again if I see him again" became checked English, then a claim, then a line of the FIR narrative.

Tests: 93 scripted-model tests pass (`python -m unittest discover -s tests`, about 2.5 minutes).


### Still open, and what needs officer or legal validation

- **The legal KB is a draft.** No section checklist is expert-approved, so a police report can be saved but never
  passes readiness ("An approved section checklist is required"), and the court stage cannot be reached. This is
  deliberate. The BNS counterparts of IPC sections, the FIR field rules and the procedure steps all need legal review.
- **Section elements on small models.** v3 checks the one claim both models cite; whether that releases clearly
  supported elements on real cases has been shown on scripted models only, not yet re-measured on the 4B models.
- **Suggestions stay suggestions.** Pre-ticked sections, pre-filled FIR fields and chargesheet fields name their
  source; the officer confirms each. An officer-added detail rests on the officer's reading, not on a model check,
  and is labelled "Confirmed by an officer".
- **From the Codex review, not fixed in v3:** several officers waiting on one case are not queued individually;
  a short Gujarati observation without a narration word can still be skipped as header; cases created under v2.1 keep
  their old brief; FIR pre-fill is not limited to the pilot incident; the print view prints the latest version, not
  the one on screen, and an insufficient-evidence report prints under the title "Chargesheet"; two tabs can record
  opposite link decisions and the later one wins.
- **Translation of narrative Gujarati by 4B models** is still the weak stage, and FIRs typed without spaces (4 of
  the 35) are not respaced yet.


### v3: chargesheet drafting

Officers testing the case workspace had trouble finding the chargesheet and had to copy case details into the
police report by hand. The report page now names the chargesheet and offers **Fill the draft from the case**.

The fill action uses the registered FIR, case brief, attached statements, and investigation records. It fills
blank report fields, shows source references, and lists missing details as **Officer to complete**. Brief facts
quote cleared claims with claim and passage references and keep the reporter's attribution. The officer reviews
the suggestions and saves a version through the existing workflow.

Saved drafts and approved snapshots have a numbered HTML print view with Gujarati font fallbacks. The view
shows the report version, approval status, and SHA-256 digest. Approved reports can also be exported as JSON.

Checked with the existing workflow tests and four new temporary-case tests using scripted models. They cover
source-backed suggestions, missing information, preservation of officer text, and the draft and approved
print views. The JavaScript was checked with `node --check`.


## v4 (tag `v4.0`)

Goal: every fact an officer relies on points at the words in the original document, and English that the v3
checks passed but that is wrong is held instead of shown as checked. Same constraints: offline, LangGraph at the
centre, `gemma3:4b` and `qwen3:4b`, Docker only.

### The changes, and why

**1. A fifth automatic node, `extract_evidence`** (`spandan/evidence.py`). *Why:* v3's claims were per passage; an
officer drafting the FIR or police report needs the facts of the whole case (people and their roles, dates,
places, property, identifiers) and needs to see where two documents disagree. *What:* after `extract_claims`, the
checked English of every document is read in overlapping chunks. Model A extracts facts; model B, the NLI model and
rules verify each against its exact quote, protect identifiers and placeholders, and check the quote is in the
original. A fact read twice in an overlap is merged; a fact read two ways, or contradicting another document, is
kept as a linked conflict. Fact records are immutable: an officer's confirmation, correction or rejection is a new
version, and drafts pin the evidence revision they used. *In the graph:* `extract_claims → extract_evidence → route`,
and `extract_evidence` is one of the model nodes the brief lane stops before and the scheduler yields between.
`GRAPH_REVISION` is 4, so checkpoints from older graphs are not resumed into missing nodes.

**2. The officer reviews only unresolved evidence.** The case overview leads with the first item that needs a
decision ("Open the first one"), shows the source passage and the conflicting readings side by side, and keeps
historical FIR and report exports on the records they were made from.

**3. A bilingual brief whose header English comes from rules** (`brief.gloss_place`, `english_when`,
`what_happened`). *Why:* in v3 the header lines a model translated produced English such as "Gujarat, Tata"
(for ગુ.બ.તા.ટા., the form's date-and-time label) and "Bhopal" (for the Bopal police station), and these had passed
the checks. *What:* place, address, offence window and a one-line reading of the brief facts are written by rules
from words the rules know; unknown words stay in Gujarati (romanisation is not a translation and is no longer
shown). A model's English for a header line the brief already reads is discarded. Relations (son of / daughter of),
ranks written after a name, and station names glued to it are read. A year near the offence year that is not the
offence year (2024 on a 2025 form) is flagged; a birth year is not.

**4. Rule checks for mistranslations the model checks missed** (`rules._wording_checks`, L1). Found while walking FIRs
through v3, each with English that had passed the checks: a time written in words (અગ્યારેક વાગ્યે, about 11) became 8:30; સાડા આંઠ
(half past eight) became 8:45; એક્ટીવા (the Activa scooter) became "active"; મ.નં (house number) became "Mobile
No."; ગુજરાન (livelihood) became "Gujarat"; આપ સાહેબ (the officer addressed) became "the complainant"; and words
typed without spaces became one invented English name. Each is now an L1 rule. Stored English that breaks one is
moved back to the officer when the brief is rebuilt, and is never shown as checked.

### Checked

- 209 tests pass with scripted models (`python -m unittest discover -s tests`, about 3 minutes), including the new
  `test_brief_bilingual.py` built from the real failures above.
- In Docker on the laptop GPU, the source-review build ran on fictional inputs: a short English input, a mixed
  input and a Gujarati draft reached officer review in about 78 s, 112 s and 145 s under queue load (one run each).
- Rolled out over an existing v3 data volume after a backup; historical FIR and report digests matched.

### Not measured yet

- v4 has not been re-run through `bench/bench_contention.py` against v3. The evidence node adds model work after
  claims, so time to the first officer gate is expected to rise; the brief lane and the first checked passage are
  unchanged.
- The rule glossary for places and the brief-facts sentence were written from a few FIRs of one police station.
  An unknown word stays in Gujarati rather than being guessed, but coverage on other stations is unknown.

---

## v5 (tag `v5.0`)

Goal: an investigation checklist that is right about the law for this case, explains itself, asks when it cannot
tell, and updates as the case file grows. Measured on real FIRs and chargesheets against fixed gold labels, with a
dev/test split. Rules only on the hot path (about 4 ms per case); a small model is optional and only fills facts
the rules leave unknown. Full protocol and numbers: [v5/BENCHMARK.md](v5/BENCHMARK.md); problem analysis,
theory and sources: [v5/RESEARCH_NOTES.md](v5/RESEARCH_NOTES.md).

### The changes, and why

**1. A situation model between the documents and the checklist** (`spandan/checklist.py`). *Why:* v4 matched
keywords straight to checklist lines, so it could not tell "the accused is named" from "the accused was caught",
proposed arrest where BNSS 35(3) makes a notice the default (8 of 35 real FIRs), and missed what the law requires
for the case (law-level recall 0.60). *What:* 24 facts about the case (accused named / unknown / caught /
absconding, victim injured / died / female / minor, vehicle, weapon, digital, money trail, alcohol, public place,
police complainant, crowd, accident, hit and run, threat), each true, false or unknown, with the quote it came from
and its source (document, evidence fact, or officer answer).

**2. Steps as cited rules** (`spandan/checklist_rules.json`, 48 steps). Each step has a level (*law*: the statute
requires it; *proof*: the case will fail without it; *lead*: good practice), an urgency, its legal basis linked to
the KB, the condition on the facts and the offence, and the words that show it is done. The offence profile reads
the subsection's punishment from the Gazette text, so the 7-year line of BNSS 35(3) and 176(3) is decided for
BNS 308(5) (10 years), not the section (7). New duties v4 did not know: forensic visit for 7 years or more,
video of search and seizure, 90-day update to the victim, inquest, written complaint of the public servant for
BNS 223, breath or blood test for drunk driving (MV Act 185, 203, 204), medical examination under the Prohibition
Act, the 35(3) notice.

**3. "May apply" and questions instead of guesses.** Conditions use three-valued logic: a step that hangs on an
unknown fact is shown as "may apply", and the unknown facts are asked, ranked by how much they would settle (law
steps count 3, proof 2, lead 1). An answer is stored and the list recomputes. A question is asked only when a
legal duty or a proof step hangs on it; a lead that may apply is shown, not asked.

*Automation policy:* the app decides whenever the record decides; the officer only confirms. Facts come from
rules first, then (optionally) a small model whose answer is used only for a fact the rules left unknown and only
if its quote is found word for word in the document; completion is read from every document added; the officer's
marks are optional overrides. Measured as officer actions per FIR (below).

**4. Dynamic.** The checklist is recomputed on every view from the complaint, statements, attachment names,
accepted evidence facts, the officer's answers and the officer's own marks (done / not applicable, with a note).
A step found in a document is marked done with the quote; negated mentions ("…બાકી છે", "…ન હતી") are not.
New API: `GET /api/cases/{id}/checklist`, `POST …/checklist/answer`, `POST …/checklist/item`.

### Measured (35 real FIRs, 5 real chargesheets; v4 vs v5)

| | v4 | v5 |
|---|---|---|
| Checklist F1 against the reference, all · test | 0.667 · 0.649 | **0.983 · 0.972** |
| Recall of law-level steps | 0.596 | **0.996** |
| Case-specific steps F1 | 0.683 | **0.976** |
| Arrest proposed where notice is the default | 8 FIRs | **0** |
| Steps the IOs actually took (5 chargesheets), proposed at the start | 11/24 | **17/24** |
| Completion read from the record (FIRs, P / R) | none | **0.88 / 1.00** |
| Situation facts F1 (test split) | none | **0.965** |
| Questions per case · runtime | 0 · ≈2 ms | 0.17 · ≈4 ms |
| Officer actions per FIR to reach the reference · FIRs needing none | 6.46 · 0% | **0.63 · 74%** |

The v4→v5 F1 gain is +0.32, 95% bootstrap interval [0.26, 0.38]. The reference checklist applies the v5 rules to
hand-labelled facts, so it measures reading, not legal correctness; the chargesheet test is the independent one,
and is small.

### Found in the data

- All 12 drunk-driving FIRs rest on a smell-and-gait panchnama only; none records a breath or blood test.
- One FIR (hit and run) cites its sections only in the closing index; v5 now reads them there.
- Two chargesheets show 35(3) notice practice; one shows an arrest for a one-year offence.

### Not measured yet

- Officers have not used the v5 panel; usefulness is argued from recall, not observed.
- Single annotator, one police station for the FIRs, one for the chargesheets.

---

## v6 (tag `v6.0`)

Goal: make the checklist less dependent on the phrase lists written from one station's FIRs, using the local
models more. Full method, prompt experiments and numbers: [v6/RESULTS.md](v6/RESULTS.md).

### The changes, and why

**1. A generic reader** (`spandan/reader.py`). For each fact the rules could not settle, bge-m3 finds the five most
relevant sentences of the case file and model B answers one narrow question about them, naming the sentence it
rests on; the quote is that sentence. No keywords: the model gets the fact's definition.

**2. A new LangGraph node, `read_case`**, right after `brief`, once per change of the case file. The officer sees
the rules checklist at once; the reading refines it. `GRAPH_REVISION` is 5.

**3. Trust is measured, per fact.** `calibrate_trust.py` uses the dev split only: an answer direction is trusted at
precision ≥ 0.9. Untrusted readings are shown on the officer's question as "the model reads this as …" with the
sentence, never applied silently and never pre-selected.

**4. Privacy guards in code.** Model calls only to 127.0.0.1; quotes from real documents stay outside the repo;
`tests/test_no_real_text.py` checks the committed benchmark files.

### Measured (test FIRs; qwen3:4b)

| | v5 rules | v6 app default | v6 calibrated mode |
|---|---|---|---|
| Checklist F1 | 0.972 | 0.972 | 0.975 |
| Steps IOs took, proposed incl. "may apply" | 0.750 | 0.750 | 0.792 |
| Officer actions per FIR | 0.63 | 0.63 | 1.80 |
| Phrase lists off: checklist F1 · actions | 0.886 · 3.0 | — | 0.886 · 5.0 |

Honest reading: with 4B models the reader does not beat the phrase lists on these documents, and on unseen
wording it raises fact recall (0.61 → 0.94) but at precision 0.73, which costs officers more corrections than it
saves. v6 therefore ships the reader in the safe mode (only facts the rules left unknown, trusted answers only) and
keeps the stronger mode one setting away, to be switched on when a larger model passes the same benchmark.

**5. Fixes from using the app end to end** (fictional demo cases, local models; `tests/test_v6_ui_fixes.py`):

| Found | Fix |
|---|---|
| English phrases matched inside words: "mob" in *mobile*, "rape" in *scraped*; a phone snatching read as a crowd and a sexual offence | Word boundaries on the English phrases |
| "No accused is named" did not bring the unknown-offender steps (trace, CCTV) | Derived: nobody named means an offender is unidentified |
| Header lines the brief had fully read (date and place, officers) still went to translation, failed on the form abbreviations and waited for the officer | The station name, a direction before the distance and PSI are form words; these lines skip the models |
| The brief facts' label came back as "Summary:" and failed the English check every time | A leading label needs no statement |
| Translated facts passed the independent check, then a second pass reset them; the FIR draft then refused with no accepted fact | The independent cross-language check stands; the error says where to confirm facts |
| A timeline that only knew the day replaced the form's offence time in the FIR draft | The form's date and time win over a whole-day timeline |
| Section review asked Use/Reject on weak search hits (theft, cheating on a drunk-driving FIR) and 19 questions | Only cited and supported sections are decided; weak hits stay folded, undecided |
| Checklist questions needed name, dropdown, save | Yes / No buttons that save; still nothing pre-selected |
| Smaller: several-file upload dropped the case reference; one case had three titles; "Left open" items counted as waiting; an action blocked by an earlier step said so only after submit | Fixed in place |

### Checked

- All tests pass (`python -m unittest discover -s tests`), including `test_reader_v6.py`, `test_v6_ui_fixes.py` and
  `test_no_real_text.py`. The benchmark rerun after the fixes gives the same headline numbers.
- Live against local Ollama on fictional FIRs: cases with no unknown fact need no model call; a fictional missing
  girl's age was misread by qwen3:4b and correctly stayed a question.

---

## Phase 1 (branch `phase1-measurement`, from `v6.0`)

Not a product version: the research plan's measurement phase. Verification paths that passed when a check could
not run now hold the passage (NLI down, NLI input too long, evidence NLI errors); number words and added numbers
are checked by rule; two matching bugs are fixed (English uncertainty markers, the Gujarati month key); the app and
the benchmark processes refuse non-loopback connections and the Docker runtime Ollama has no route out; the
benchmark kit (taxonomy, injected errors, statistics, frozen split, slices, baselines, profiler) is in `bench/`.
What changed, the fictional-data numbers and the exact commands for the real-FIR runs: [PHASE1.md](PHASE1.md).
Completing the phase: the reader's trust table now applies only to the model build it was measured on, is
calibrated with the app's own decoding, and needs a 95% lower bound (not a point estimate) to let the model act
alone; the shipped table therefore trusts nothing until it is recalibrated. The case database carries a schema
version. `bench/phase1_gate.py` builds the gate table from the authorised machine's aggregates.

## Phase 2 (branch `phase2-verifiability`, from `phase1-measurement`)

Not a product version: the verifiability and gated self-improvement phase. Every model call names the exact prompt
it sent (prompt lock, `PROMPT_VERSION` typed-prompts-v3); every case-table write is in a hash-chained, append-only
event log (schema version 2); every released English sentence points to its source span; a passage's checks can be
replayed. Officer corrections are harvested as labelled records, and proposed rule or threshold changes are accepted
only if critical escapes do not rise; accepted changes go live only through an explicit `apply`, which changes the
rules version. Details, numbers and what got worse: [PHASE2.md](PHASE2.md).
