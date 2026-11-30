# v5 research notes: a situation-aware investigation checklist

These notes record what we looked at, what we found, and why v5 is built the way it is, so they can become the
related-work, problem and method sections of a paper. Results and the benchmark protocol are in
[BENCHMARK.md](BENCHMARK.md). Code: `spandan/checklist.py`, rules: `spandan/checklist_rules.json`.

Status of the legal content: every rule is a draft written by the project team with AI assistance. None of it has
been reviewed by a lawyer or a police trainer. The sources below were read in secondary form (commentary, news,
bare-act sites) unless noted; the BNS/BNSS/BSA texts themselves are the Gazette texts in `kb/`.

---

## 1. The problem

The investigating officer (IO) gets an FIR and must decide what to do first. SPANDAN's brief has shown an
"investigation checklist" since v2. In v4 it was a flat list built by eight fixed triggers in `brief.checklist()`:
named accused gives "arrest procedure", a vehicle or an amount gives "seize the property", hurt sections give
"medical examination", and special laws get a fixed list (MV Act 185: breath analyser…).

Reading the 35 real Bopal FIRs and 5 real Dhandhuka chargesheets side by side with that list showed five problems.
Each is measured in BENCHMARK.md.

1. **Legally wrong advice.** For a named accused, v4 always proposed "arrest procedure". For offences punishable
   with up to seven years, BNSS 35(3) makes a notice of appearance the rule and arrest the exception
   (*Arnesh Kumar v. State of Bihar*, 2014; *Satender Kumar Antil v. CBI*, January 2026). Two real chargesheets
   show IOs doing exactly that: the accused was released on a 35(3) notice. v4 proposed arrest in 7 of the 35
   FIRs where the reference says notice.
2. **Missing statutory duties.** v4 had no notion of the punishment: no forensic team for offences punishable with
   seven years or more (BNSS 176(3)), no video of search and seizure as its own duty (BNSS 105), no 90-day update
   to the victim (BNSS 193(3)(ii)), no inquest for a death (BNSS 194), no accident report to the Claims Tribunal,
   no written complaint of the public servant for BNS 223 (without it the court cannot take cognizance,
   BNSS 215(1)(a)), and nothing for a missing child.
3. **It could not see the case.** The triggers read only the form header. The fatal hit-and-run FIR (…0058) printed
   its sections only in a closing index, so v4 found no section and gave a generic list: no inquest, no
   hit-and-run tracing. A dead victim, an injured person, a child or a crowd written in the narrative changed nothing.
4. **It did not know what was already done.** All 12 drunk-driving FIRs record a panchnama of the person's
   condition, made by smelling the breath ("મોઢુ સુંઘી"). None records a breath-analyser reading or a blood test
   (MV Act 203, 204; Gujarat Prohibition Act 129A and the 1959 Medical Examination and Blood Test Rules). Gujarat
   courts have acquitted on exactly this gap. A useful checklist should say "condition panchnama: done; breath or
   blood test: not in the record". v4 printed both as to-dos, without distinguishing them.
5. **It never changed.** The list was built once from the form. A statement saying the victim was injured, an
   arrest memo, or an officer's answer did not change it.

The same pattern appears in medicine. Static checklists produce "checklist fatigue" and are ignored when most
items do not apply (Fletcher 2014; Degani & Wiener 1993 on cockpit checklists). Computerised *dynamic* checklists
that show only the items relevant to the patient's current state reduce omissions in trauma resuscitation (Kulp,
Sarcevic et al., CHI 2020 and related AHRQ work).

## 2. Related work and theory

**Checklists and cognitive aids.** Degani & Wiener's NASA studies of flight-deck checklists treat length and
irrelevant items as a primary failure cause; checklist length includes the time to read and act, not just the
item count (NASA Ames, Burian). Fletcher (2014) reports "checklist fatigue" from overuse and recommends aids that
are adaptable to context and built from a needs analysis. Gawande's surgical checklist work popularised
"read-do" versus "do-confirm" checklists. Dynamic digital checklists in trauma care (Sarcevic and colleagues)
compute which items apply from the patient's state and log completion. v5 transfers this design to investigation:
items appear only when the case situation calls for them, and items already done in the record are confirmed
rather than re-asked.

**Investigative doctrine.** The UK College of Policing's investigation guidance (from the Core Investigative
Doctrine) defines *fast-track actions*: actions that, done immediately, establish facts, preserve evidence or
resolve the case early; and the *golden hour*: the first chance to obtain material may be the last. v5's urgency
classes (*do now*, *first days*, *before the report*) follow this; CCTV, injury certificates and breath tests are
"do now" because the evidence decays (footage is overwritten, injuries heal, alcohol is metabolised).

**Neuro-symbolic legal reasoning.** Recent legal-AI work separates *fact extraction* by a language model from
*rule application* by a symbolic engine, so conclusions are auditable: L4L/L4M (LLM agents extract fact tuples,
an SMT solver checks the statutory logic; arXiv 2511.21033), logic programs for insurance contracts
(arXiv 2502.17638), and structured decomposition into entities, properties and rule application
(arXiv 2506.16335). Logic-LM (Pan et al., 2023) is the general pattern. v5 is a small instance: rules (and
optionally a 4B model) extract 24 typed facts with quotes; a three-valued rule engine applies cited rules.

**Statute identification on Indian data.** IL-TUR (Joshi et al., ACL 2024) includes a legal statute identification
task; ILSIC (2026) adds lay queries and judgment facts; LeSICiN (Paul et al., AAAI 2022) learns statute citations
from case facts. These predict *which sections apply*. Our problem is downstream: given the sections and the
facts, *which investigative steps does the law and good practice require*, and which are done. We found no public
benchmark for this.

**Operational systems.** MahaCrimeOS AI (Maharashtra Police with Microsoft, 2025) reads Marathi FIRs and generates
investigation plans from police protocols and court guidelines, running in a cloud service with retrieval over the
criminal laws. Its coverage was reported in press releases; we found no published evaluation of plan accuracy.
SPANDAN differs in running offline on CPU-class hardware and in measuring the checklist against annotated real
documents.

**Selective prediction and grounding.** A system that may abstain trades coverage for risk (Geifman & El-Yaniv
2017); in clinical abstraction, letting the model decline improves accuracy at a known cost (PMC10746316).
Requiring verbatim supporting quotes is a cheap grounding check (Menick et al. 2022, "Teaching language models to
support answers with verified quotes"). v5 uses both: a fact is True, False or *unknown*; a model's answer counts
only if its Gujarati quote is found in the document.

**Value of information.** Asking the officer is costly. Active feature acquisition (survey: arXiv 2502.11067) and
classic decision analysis (Howard 1966) distinguish information gain from *decision value*: a question is worth
asking only if its answer changes the decision. v5 ranks questions by how many checklist steps the answer would
settle, weighted by level (law 3, proof 2, lead 1), and asks nothing whose answer changes nothing.

**Process mining and next-best action.** Prescriptive process monitoring recommends next actions from event logs
(Weinzierl et al. 2020; Kubrak et al. 2022, "Quo vadis"). With chargesheets as event logs, this is the route to
learning which steps IOs actually take (future work, section 5).

## 3. The legal content of the rules (what each step rests on)

| Step (rule id) | Applies when | Rests on |
|---|---|---|
| FIR copy, report to Magistrate | every FIR | BNSS 173(2), 176(1) |
| Visit scene, spot panchnama | an offence with a scene (theft, hurt, death, accident, kidnapping…) | BNSS 176(1) |
| Forensic expert and video at the scene | highest punishment ≥ 7 years (once the State notifies) | BNSS 176(3) |
| CCTV | public place and (unknown accused, theft, accident, missing person) | evidence decays; BSA 63 certificate |
| Statements | every FIR | BNSS 180 |
| Woman officer; Magistrate statement; medical within 24 h; two-month limit | sexual offences (BNS 63–79; rape 64–71) | BNSS 173(1) proviso, 176(1) proviso, 183(6), 184, 193(2) |
| Missing child protocol; after recovery (POCSO check, CWC) | missing person who is a child | *Bachpan Bachao Andolan* (SC 2013); POCSO 19, 27; JJ Act 31 |
| Age proof | child victim | JJ Act 94 |
| Injury certificate | someone injured | BSA 39 |
| Inquest and post-mortem | a death | BNSS 194 |
| Accident report to the Claims Tribunal; vehicle inspection; hit-and-run tracing and compensation | road accident (with victim; driver fled) | MV Act 159, 136, 161; BNS 106(2) |
| Licence and RC | driving offence | MV Act 19, 206(4) |
| Breath or blood test within two hours | drunk driving | MV Act 185, 203, 204 |
| Prohibition medical and blood sample | GPA 66(1)(b) | GPA 129A; 1959 Rules |
| Seizure list; video of the seizure | property seized, drunk-driving vehicle, accident vehicle, weapon, raid | BNSS 105, 106 |
| Notice of appearance instead of arrest | named or caught accused, highest punishment ≤ 7 years | BNSS 35(3), 35(1)(b); *Arnesh Kumar*; *Satender Kumar Antil* (2026) |
| Arrest safeguards | accused caught, or named with an offence > 7 years | BNSS 47, 48, 53, 58 |
| Default-bail clock | accused in custody for a non-bailable offence | BNSS 187(3) |
| Absconder: warrant, proclamation | named accused ran away | BNSS 84 |
| Phone records; preserve app data; bank records | phone or online evidence; money trail | BNSS 94, 106; BSA 63 |
| Order disobeyed: order, publication, public servant's complaint | BNS 223 / IPC 188 | BNSS 215(1)(a) |
| Raid formalities; copyright proof; money-lender licence; Arms Act sanction | Gambling Act, Copyright Act, Money-Lenders Act, Arms Act | Gambling Act 6; Copyright Act 64; Arms Act 39 |
| Victim update within 90 days | complainant is not the police | BNSS 193(3)(ii) |

Open legal questions we could not settle from our sources: whether Gujarat has notified BNSS 176(3) (until it
does, the forensic visit is good practice rather than a duty); the punishment ceilings of the special-law sections
(treated as below seven years, which matches the Acts as we read them, but the KB has no schedule for them); and
whether a person caught in the act under MV Act 185 should be shown "arrest" or "notice" first (v5 shows both, as
the chargesheets show both practices).

## 4. Method (what v5 does)

```
documents of the case ──► situation: 24 facts, each True/False/unknown + quote + source
(FIR, statements,           (form fields → cited sections & Gazette punishment → cue words → accepted
 attachments)                evidence facts → officer answers; later sources override earlier ones)
                                   │
cited rules (48 steps) ───► three-valued evaluation: applies / may apply (unknown fact) / does not apply
                                   │
                            completion: words in any document show the step done (negation-aware)
                                   │
                            checklist: open steps by urgency and level, each with why + legal basis;
                            "may apply" steps; done steps with the quote; questions ranked by decision value
```

Design choices and the reasons for them:

- **Facts, not keywords, drive the rules.** A rule reads "accused named and punishment ≤ 7 years", not "the
  word આરોપી". The 24 facts are small enough to annotate, so extraction and rule logic can be measured separately.
- **Three-valued logic (Kleene).** Silence in an FIR is not "no". A fact is unknown when the offence makes it
  plausible but the text does not say (injuries in a hurt case, the age of a missing person). A step that depends
  on an unknown fact is shown as "may apply", never silently dropped or asserted.
- **Punishment from the Gazette text.** The subsection's punishment is parsed from the BNS text in the KB
  ("may extend to ten years", "not be less than seven years", "imprisonment for life"), so BNS 106(2) (10 years)
  and 106(1) (5 years) are told apart. The section-level schedule is the fallback.
- **Every step cites its basis and its level.** *Law* (statute or binding SC direction), *proof* (needed to prove
  an element), *lead* (discretionary). Officers and reviewers can audit and correct the rule file without code.
- **Completion is evidence, not a checkbox.** A step is "done in the record" only if a document's words say so
  (with a negation check: "કબ્જે કરવાના બાકી" = still to seize). An officer can mark a step done or not applicable
  with a note; the record is append-only.
- **Dynamic.** The case view recomputes the checklist from every document, attachment name, accepted evidence fact
  and officer answer. No state is cached except the offence profile read with the KB when the brief is built.
- **Small models are optional and must quote.** `bench/checklist/model_situation.py` asks qwen3:4b or gemma3:4b
  for the 24 facts; an answer counts only with a verbatim quote. The benchmark measures whether this helps.

## 5. Limitations and what next

- One police station's FIRs (Bopal) and one station's chargesheets (Dhandhuka); 35 + 5 documents. The rule
  vocabulary will miss other stations' phrasing; unknowns are then asked, not guessed.
- Single annotator (the project author with AI assistance); inter-annotator agreement is not yet measured. The
  reference checklist (T2) is the rule set applied to gold facts, so T2 measures extraction, not the legal
  validity of the rules; T3 (chargesheets) is the independent check but has only 24 actions.
- The rules need review by a lawyer and an experienced IO. A disagreement should change the JSON file and be
  re-measured with the same script.
- Next: (1) a second annotator and Cohen's kappa on the 24 facts; (2) an expert panel rating each proposed step as
  required / useful / wrong for 20 FIRs; (3) FIR–chargesheet pairs of the same case, to measure which proposed
  steps IOs actually took, and learn step priorities from them (process mining); (4) a prospective study: time to
  first action and omissions with and without the checklist.

## Sources

Works named in the text without a link below (Gawande's surgical checklist, Geifman & El-Yaniv 2017, Logic-LM by Pan et al. 2023, LeSICiN by Paul et al. 2022, Howard 1966) were cited from memory and should be checked against the originals before submission.

- BNSS 2023, BNS 2023, BSA 2023: Gazette texts in `kb/law/provisions.jsonl`.
- BNSS 176(3) commentary: [iPleaders](https://blog.ipleaders.in/mandatory-forensic-investigation-bnss-section-176-3/), [ThePrint](https://theprint.in/judiciary/what-new-criminal-law-says-about-forensic-evidence-how-this-could-put-immense-stress-on-labs/2164108), [J&K Police SOP](https://www.jkpolice.gov.in/WebImages/SOPofAudio-Video.pdf).
- BNSS 35(3) and *Satender Kumar Antil v. CBI* (2026): [LiveLaw judgment PDF](https://www.livelaw.in/pdf_upload/2026/03/03/2026-livelaw-sc-114-satender-kumar-antil-v-central-bureau-of-investigation-15-jan-2026-659474.pdf), [SCC Online](https://www.scconline.com/blog/post/2026/02/07/mandatory-issue-of-notice-under-s353-bnss-to-accused-sc/), [JSA note](https://www.jsalaw.com/wp-content/uploads/2026/03/JSA-Prism-Dispute-Resolution-March-Satender.Final_-1.pdf).
- BNSS 105 and e-Sakshya: [iPleaders](https://blog.ipleaders.in/videography-of-search-and-seizure-under-section-105-bnss/), [LiveLaw](https://livelaw.in/articles/recording-of-search-and-seizure-electronic-mode-section-105-bnss-281366); BNSS 193(3)(ii): [NACIN newsletter](https://nacin.gov.in/ZCLucknow/Images/Documents/Newsletter/2024-07-NEWSLETTER-(JULY-2024)-26072024.pdf).
- BNSS 173(3) preliminary enquiry, *Imran Pratapgadhi v. State of Gujarat*: [LiveLaw](https://livelaw.in/articles/supreme-court-judgment-imran-pratapgadhi-vs-state-of-gujarat-explains-preliminary-inquiry-section-173-bnss-287964).
- MV Act 185, 203, 204: [Lawgist s.203](https://lawgist.in/motor-vehicles-act/203), [Advocate Khoj s.204](https://www.advocatekhoj.com/library/bareacts/motor/204.php).
- Gujarat Prohibition Act medical examination and acquittals: [Gujarat HC 2026, State v. Rajubha Natubha Jadeja](https://www.latestlaws.com/judgements/gujarat-high-court/2026/april/2026-latest-caselaw-2714-guj), [Gujarat HC 2025](https://www.verdictum.in/pdf_upload/2025gujhc57972w11-1747683.pdf).
- Checklists: [Degani & Wiener, NASA](https://ntrs.nasa.gov/citations/19930068509); [Burian, NASA Ames](https://hsi.arc.nasa.gov/flightcognition/Publications/EA_Checklist_Design.pdf); [Fletcher, cognitive aids (CDC stacks)](https://stacks.cdc.gov/view/cdc/226186); [Sarcevic et al., dynamic trauma checklist (AHRQ report)](https://www.ahrq.gov/sites/default/files/2024-05/sarcevic-report.pdf); [Kulp et al., CHI 2020](https://cci.drexel.edu/faculty/asarcevic/pub/paper5471-kulp.pdf).
- Policing: [College of Policing, investigation process](https://www.college.police.uk/app/investigation/investigation-process); [HMICFRS, golden hour](https://hmicfrs.justiceinspectorates.gov.uk/glossary/golden-hour-principle/).
- Legal AI: [IL-TUR (ACL 2024)](https://aclanthology.org/2024.acl-long.618); [ILSIC (EACL Findings 2026)](https://aclanthology.org/2026.findings-eacl.354); [L4L/L4M](https://arxiv.org/html/2511.21033v1); [Logical LLMs in law](https://arxiv.org/abs/2502.17638v1); [structured legal reasoning](https://arxiv.org/html/2506.16335v1).
- Zero-shot entailment: [Yin, Hay & Roth, EMNLP 2019](https://aclanthology.org/D19-1404/). Grounding and abstention: [Menick et al. 2022](https://arxiv.org/pdf/2203.11147); [selective prediction in clinical abstraction](https://pmc.ncbi.nlm.nih.gov/articles/PMC10746316/).
- Value of information: [AFA survey](https://arxiv.org/html/2502.11067); [Saar-Tsechansky, Melville & Provost](https://pages.stern.nyu.edu/~fprovost/Papers/AFA-d.pdf).
- Process monitoring: [Kubrak et al., PeerJ CS 2022](https://peerj.com/articles/cs-1097); [Weinzierl et al. 2020](https://arxiv.org/pdf/2008.08693).
- MahaCrimeOS AI: [Microsoft](https://news.microsoft.com/source/asia/2025/12/12/maharashtra-leads-indias-ai-powered-cybercrime-fight-microsoft-unveils-mahacrimeos-ai-to-combat-cybercrime-at-scale/), [Vision IAS summary](https://visionias.in/current-affairs/upsc-daily-news-summary/article/2025-12-15/the-indian-express/security/satya-nadella-launches-ai-powered-tool-for-maharashtra-police-how-will-it-change-crime-investigation-in-state-1).
