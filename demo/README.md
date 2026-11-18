# Demo case: snatching of a mobile phone with hurt

A complete fictional case for trying every part of SPANDAN, from the first complaint to the court filing.
All names, addresses, numbers and the police station are invented. Nothing here is a real record.

**The story.** On 12 October 2026 at about 8:40 PM, two men on a black scooter snatch a schoolteacher's
phone on Lakeview Road, Ahmedabad, and push her down. A tea-stall owner notes the scooter number. A neighbour
takes her to hospital. Three days later a man tries to sell the phone at a repair shop. Police trace the
scooter, recover the phone and arrest both men.

## What is in this folder

| Folder | File | Use it at | What it tests |
|---|---|---|---|
| `1_intake` | `complaint_ritu_desai.pdf` | New complaint | Typed PDF intake; letter heading and sign-off; uncertainty ("I think ... but I am not sure"); reported speech ("Rameshbhai told me") |
| `2_witnesses` | `witness_rameshbhai_parmar_gujarati.docx` | Accounts and timeline: add a witness | Gujarati intake, translation by model A, the second translation and the NLI comparison, police vocabulary, the scooter number as a protected value |
| `2_witnesses` | `witness_ankit_shah.txt` | Accounts and timeline: add a witness | Plain-text intake; "she told me" versus "I did not see it myself" |
| `3_scans` | `medical_certificate_photo.jpg` | Accounts and timeline: add a witness (language English) | Photo or scan intake through OCR, with officer transcription review |
| `4_investigation_evidence` | `report_to_magistrate.pdf`, `statements_index.pdf`, `seizure_panchnama.pdf`, `arrest_memo.pdf`, `cctv_still_cam03.jpg` | Investigation steps | Evidence upload, SHA-256 fingerprint, chain of custody |
| `5_new_statement` | `statement_imran_shaikh.txt` | Investigation: new statements and evidence | The impact check: does a new statement change the legal picture? |
| `6_reference_outputs` | `FIR_LKV-0187-2026.pdf`, `police_report_LKV-0187-2026.pdf` | Compare at the end | A hand-made FIR and police report for this case, to compare with what SPANDAN drafts. Not uploaded |

`make_demo.py` regenerates every file (`pip install reportlab pillow`, then `python demo/make_demo.py`).

## Before you start

Follow **Run it** in the main [README](../README.md) once: create the venv, install the requirements and run
`python -m spandan.setup_models`. Setup pulls `gemma3:4b` (writer), `qwen3:4b` (checker), `bge-m3`
(retrieval) and the NLI model. Then start the app:

```powershell
.\.venv\Scripts\python.exe -m spandan
```

The console prints the address (<http://127.0.0.1:8765/>) and the legal KB it loaded (`kb`). Ollama may
also show its own pages on other ports. Those are not SPANDAN.

**How long it takes.** Measured on a laptop with an RTX 4060 and the default 4B models: about 15 minutes for the
four documents to be translated, checked and turned into claims, and about 6 minutes for the first section
analysis. Most of that analysis time is embedding the whole KB once; the result is cached in
`models/retrieval-cache` and later analyses take about 3 minutes. A CPU-only machine takes several times longer.
Leave the page open: the pipeline keeps working and the page refreshes itself. The top-left status says
**Ready to check** when the models are available. Every officer form asks for an **Officer name or ID**; use `PSI A. R. Chauhan`.

## Walk-through

Open **How it works** in the side bar first. It draws the LangGraph pipeline the app runs for every case.
Each case also has a **Pipeline** tab that shows where that case is and can replay the steps it has run.

### 1. Complaint intake and translation check (`translate`, `check_translation`)

1. **New complaint** → upload `1_intake/complaint_ritu_desai.pdf`, case reference `LKV-0187/2026`, mode
   *Live*.
2. **Complaint text** splits the letter into sections and checks each one: language, translation (English
   passes through), digits and meaning markers (L1), the checker model's review (L2) and an exactly quoted
   statement for every part (L3). "To, The Police Inspector, ... Respected Sir," and "Yours faithfully"
   are recognised as letter lines, not statements.
3. A section that is held says which words it could not account for. You can correct the wording, or
   choose **Leave open and continue the case** with a reason.

### 2. Witnesses, scan and claims (`extract_claims`, gate `review_claims`)

On **Accounts and timeline**, add three statements to the case:

| File | Witness name or reference | Notes |
|---|---|---|
| `2_witnesses/witness_rameshbhai_parmar_gujarati.docx` | `Rameshbhai Parmar` | Gujarati: each section gets two independent English versions that must not contradict each other |
| `2_witnesses/witness_ankit_shah.txt` | `Ankit Shah` | |
| `3_scans/medical_certificate_photo.jpg` | `Dr. Neha Joshi (medical certificate)` | Choose language English. The OCR draft opens for you to compare with the photo before it is checked |

The claim extractor turns checked text into quoted claims (who did what, when, where, how sure). The
checker model and the NLI model must both agree that each quote supports its claim. **Accounts and timeline**
then shows:

- **The timeline** across all accounts: 8:30 PM walking, 8:40 PM snatching, 9:05 PM at the neighbour's house,
  9:30 PM at the hospital, 9:35 PM examination.
- **Attribution**: Ritu's "the tea stall owner told me" is *reported*. Rameshbhai's own account of the number is
  *direct*. Ankit says "I did not see the snatching myself".
- **Uncertainty**: "I think the scooter number ended with 4521, but I am not sure" next to the witness's exact
  `GJ-01-HK-4521`.
- **Needs your review.** With the 4B models, expect around 15 escalated claims and a few questions. In the
  test run: claims where the two models disagreed on negation ("I did not give anyone permission") or on
  attribution, time questions such as *Which calendar date did the reporter mean?* (12/10/2026 can be read
  day-first or month-first), and one sentence of hearsay with no claim. For each one:
  - **Confirm** when the claim says what the quote says.
  - **Correct** a field (actor, time, polarity...) when the model got it wrong. Values must come from the quote.
  - **Leave unresolved** with a reason when it needs the witness. The case moves on; in pilot mode an FIR
    cannot be approved until these are cleared.

  You can also merge "Rameshbhai" with "Rameshbhai Kalubhai Parmar".

The Gujarati statement shows the second-translation check at work: in testing, one model translated
*ચાની લારી* (tea cart) as "truck". When the two English versions contradict each other, the section is held
and shows both, and the officer records what the witness said.

### 3. Sections and FIR (gate `review_fir`, action `analyze_sections`)

On **FIR**:

1. **Check applicable sections.** Set the confirmed offence date `2026-10-12` and jurisdiction *Inside*.
   (In pilot mode you also pick the anchor event.)
2. Retrieval searches the BNS knowledge base (keyword, embedding and re-ranking). The two models then propose
   and blindly verify each legal element against the checked quotes. In the test run the candidates were
   snatching (BNS 304), voluntarily causing hurt (BNS 115) and theft (BNS 303), plus weaker matches (127, 305,
   106). With the 4B models each came back as *question to resolve*, with questions such as *How was the
   property taken from the person?* and *What injury or pain did the victim suffer?*
3. A section with open questions cannot be accepted as a system suggestion. Use **Add a KB section** for
   `BNS:304` and `BNS:115` with a **Reason for addition** (for example "Phone pulled from her hand; abrasions in
   the medical certificate"), and reject the others with a reason.
4. Fill the FIR fields the template leaves to the officer. Sections, occurrence date, received time and the
   narrative (quoted from the checked claims) are filled in for you. The template is labelled *not legally
   approved* because the KB is a draft pending legal review.

   | Field | Value |
   |---|---|
   | District and police station | `Ahmedabad City / Lakeview Police Station` |
   | FIR number and date | `LKV-0187/2026, 13/10/2026` |
   | Place of occurrence | `Lakeview Road near the AMTS bus stop, Maninagar` |
   | Complainant or informant details | `Ritu Kiran Desai, 34, schoolteacher, 14 Shantivan Society, Maninagar` |
   | Known, suspected or unknown accused | `Two unknown men on a black scooter, possibly GJ-01-HK-4521` |
   | Properties stolen | `Blue Samsung Galaxy A35, IMEI 356789104523781, about Rs. 18,000` |
   | Action taken | `Case registered; investigation taken up by PSI A. R. Chauhan` |

5. Approve the exact draft (as `Inspector M. K. Rana`), then record registration: FIR number `LKV-0187/2026`,
   registration time `2026-10-13 10:15`.
5. Compare the draft with `6_reference_outputs/FIR_LKV-0187-2026.pdf`.

### 4. Investigation plan (gates `start_plan`, `investigate`)

On **Investigation**, start the plan. It is built from the KB's procedure rules for the registered sections:

| Plan step | Attach (`4_investigation_evidence`) | Evidence type | Acquired at | Field values |
|---|---|---|---|---|
| Report to the Magistrate (BNSS 176) | `report_to_magistrate.pdf` | Document | 2026-10-13 12:00 | Sent on `2026-10-13`, dispatch ref `LKV/D/2311/2026` |
| Record statements (BNSS 180) | `statements_index.pdf` | Document | 2026-10-17 18:00 | Persons examined: the five names in the index, latest `2026-10-17` |
| Medical examination (BNSS 51) | `../3_scans/medical_certificate_photo.jpg` | Document | 2026-10-12 21:35 | Certificate ref `MLC/CGH/2026/3381` |
| Search and seizure (BNSS 105) | `seizure_panchnama.pdf`, `cctv_still_cam03.jpg` | Document, Photo | 2026-10-18 15:05 | Confirm it applies (the phone was recovered); seizure list `LKV-0187/2026/SL-1`, recording `LKV_20261018_142011.mp4` |
| Arrest (BNSS 47) | `arrest_memo.pdf` | Document | 2026-10-18 16:30 | Confirm it applies; memo `LKV-0187/2026/AM-1`, informed on `2026-10-18` |

Search and arrest steps ask you to confirm they apply before you can work on them. Each upload is
fingerprinted (SHA-256) and starts a chain-of-custody record you can extend with transfers.

**New statement and the impact check.** Under **New statements and evidence**, add
`5_new_statement/statement_imran_shaikh.txt` (reporter `Imran Shaikh`) and run the impact check. Its text is
verified like any other. The legal check is then re-run with it and compared with the registered FIR. It should
report an evidence change (the phone offered for sale, the same scooter number) but no new section.

### 5. Police report (gate `police_report`)

On **Final report**, choose disposition *charge-sheet*, add both accused (`Vikram alias Vicky Solanki`,
`Jayesh Makwana`) against each registered section, and link each legal element to the claims that support
it. Fill the BNSS 193(3) fields from the KB template. Use
`6_reference_outputs/police_report_LKV-0187-2026.pdf` for the values: parties, persons acquainted with the
case, arrest and custody status, the phone's chain of custody, and the date the informant was told of
progress. **Readiness checks** list anything still missing before the report can go for review.

### 6. Supervisory review and court (gates `supervisory_review`, `court_follow_up`)

On **Review and court**, send the report for review. A *different* reviewer (for example `Inspector
M. K. Rana`) recommends approval or returns it with a reason. After approval, record the filing (official
reference `CC/1442/2026`) and court events.

### 7. Checks and questions

This page lists what is still open at every stage. Choose **Ask your own question** and try:

- *When was the phone taken and did the complainant allow it?*
- *Who saw the scooter number?* (Rameshbhai saw it himself; Ritu was told.)
- *What injuries did the complainant have?*

Each answer is written by the local model only from checked claims. Every sentence cites its evidence
(`[E1]`), and the NLI model removes sentences the cited quotes do not support. Statements still waiting for
your review are not used, and the answer says so.

## What the demo shows about the app

| Feature | Where you see it |
|---|---|
| One LangGraph state machine per case, paused at officer gates and checkpointed in SQLite | How it works; each case's Pipeline tab; restart the app and the case continues where it stopped |
| Writer and checker are different model families; nothing leaves the machine | Complaint text → *What the app checked* |
| Translation checked four ways (rules, review, second translation with NLI, quoted statements) | The Gujarati witness |
| Claims keep their source, attribution and certainty | Accounts and timeline |
| Section suggestions backed by element-by-element evidence from a cited KB | FIR → Section findings |
| Officer decisions recorded with name, reason and time | Every review form; Technical history |
| Investigation plan from procedure rules, evidence with hashes and custody | Investigation |
| New evidence re-checked against the registered FIR | Investigation → impact check |
| Report readiness, independent supervisory review, court follow-up | Final report; Review and court |
| Questions answered only from verified evidence | Checks and questions |

## If something looks wrong

- **A section is held.** Read the reason: it quotes the words it could not match. Edit the text or leave it
  open with a reason. Open sections are excluded from claims but do not stop the case.
- **"Setup needed" in the corner.** Ollama is not running, or `setup_models` has not finished.
- **Section checks are unavailable.** The app was started without the KB (`SPANDAN_KB_DIR=none`).
- **Start again.** Stop the app and delete the `data` folder, or start with `SPANDAN_DATA_DIR=demo-data`
  to keep demo cases apart from other work.

## v2: the case brief (two minutes, no model needed)

`7_v2_brief/` holds two fictional FIRs written in the real Gujarat form layout (invented names and numbers).

1. **New complaint**, select **both** files at once, **Check complaint**. Two cases open, one per file.
2. Open either case. The **Case brief** is already there: crime number, sections with KB punishment and
   classification, complainant and accused with romanised names and ranks, time and place, officers, vehicle.
   Hover a value to see the Gujarati text it came from.
3. In the drunk-driving FIR, **Check these on the form** flags IPC 279 cited for a 2025 offence (BNS 281 applies),
   and the checklist lists the MV Act 185 and Prohibition Act evidence to collect.
4. **Linked cases**: both FIRs name vehicle GJ01AB1234.
5. **Complaint text**: header lines show *In case brief* and skip the models; **Translate and check this line**
   sends one back. The narrative is translated and checked as before.
