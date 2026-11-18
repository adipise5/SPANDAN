# SPANDAN architecture

SPANDAN helps an investigating officer (IO) turn a typed complaint into a
reviewed FIR and, later, a police report. Small local models do the reading
and checking. The officer makes every decision.

## One pipeline per case

Each case is one run of a [LangGraph](https://langchain-ai.github.io/langgraph/)
state graph (`spandan/pipeline.py`). The graph has two kinds of node:

- **Automatic nodes** call the local models and save their results.
- **Officer gates** pause the graph with `interrupt()` until someone acts in the workspace.
- **`route`** is the hub. It reads the case from SQLite and its conditional edge `next_gate()` sends the case to
  whatever has work waiting. Every other path returns to it.

The workspace draws this graph from the compiled LangGraph under **How it works**, with the steps and models inside
each node.

```mermaid
flowchart TD
    upload([Complaint or witness statement uploaded]) --> R{route}
    R -->|no brief yet| B["brief<br/>rules only · form fields · KB · checklist"]
    B --> R
    R -->|text waiting| TR["translate<br/>model A · rules L0–L1"]
    TR --> CT["check_translation<br/>model B · NLI · L2–L3"]
    CT --> C["extract_claims<br/>model A extracts · model B + NLI verify"]
    C --> E["extract_evidence (v4)<br/>facts with roles and dates · model B, NLI and rules verify against the original"]
    E --> R
    R -.->|only checking, claims or evidence waiting| CT & C & E
    R -->|a passage failed a check| T[[review_text]]
    R -->|a claim or conflict is open| K[[review_claims]]
    R -->|no FIR registered| F[[review_fir]]
    R -->|no investigation plan| P[[start_plan]]
    R -->|tasks or updates open| I[[investigate]]
    R -->|report not ready| PR[[police_report]]
    R -->|report submitted| S[[supervisory_review]]
    R -->|report approved| CF[[court_follow_up]]
    F -. run analysis .-> A["analyze_sections<br/>retrieve BNS sections · verify each element"]
    I -. check a new statement .-> IM["assess_impact<br/>re-run legal check · compare with baseline"]
    A --> R
    IM --> R
    T & K & F & P & I & PR & S & CF -. officer acts .-> R
```

Rounded boxes are automatic. Double-bordered boxes are officer gates.

**The loop is the main idea.** Every officer action, and every analysis, returns
to `route`. If a new witness statement or corrected passage is waiting, it goes
through `translate` and `check_translation` before anything downstream continues;
otherwise `route` picks the next gate. Translation and checking are separate nodes
so that all of model A's work runs before model B's, which keeps model swaps down,
and the hand-off between them is saved in the case database (status `review`).

### How LangGraph is used

| Feature | Where | Why |
|---|---|---|
| `StateGraph` with a thread per case | `build()`, `thread_id = case id:graph revision` | Each case keeps its own position and history |
| Conditional edge `next_gate()` | out of the `route` node | One function decides the next stage from the case data |
| `interrupt()` / `Command(resume=…)` | officer gates | The graph waits for a person, then continues where it stopped |
| `Command(goto=…)` | gates → `analyze_sections`, `assess_impact` | An officer request starts a specific automatic node |
| `SqliteSaver` checkpointer | `data/pipeline.sqlite3` | A restarted app continues every case from its last step |
| `interrupt_before` at invoke time (v2) | `Pipeline._fast_loop` | A rules-only worker runs a new case's thread through `brief` and stops before the first model node; the model worker continues the same thread |
| Runtime context | `Context` | Nodes receive the store and models without global state |

The graph state is small: the case ID, the current stage, the last officer
request and its outcome, and a short log of node runs. The evidence itself
lives in the case database (`data/complaints.sqlite3`).

### Running the graph

`Pipeline` in `spandan/pipeline.py` runs the graphs.

- **Background.** An upload or any successful officer action calls
  `notify(case)`. One background thread resumes that case's graph until it
  reaches a gate. Using one thread keeps the local models from competing for the CPU.
- **Inline.** Section analysis and impact checks are officer requests that
  need an answer. The API calls `act(case, action)`, which resumes the graph
  with that request and returns the saved record.
- `GET /api/cases/{id}/pipeline` returns the current stage and node history.
  The case overview shows it as a progress strip.

## The case brief (v2)

`brief` runs first for every new case and calls no model (`spandan/brief.py`, about 2 ms per document). It reads
the fixed header of a Gujarat FIR (crime number, sections, complainant, accused, time and place of offence, time of
report, registering and investigating officer, brief facts) or a chargesheet (chargesheet and FIR numbers, accused,
witnesses, panch, muddamal, IO), keeping the exact source quote for every field. It looks up each cited section in
the KB, builds an investigation checklist, flags contradictions (report before offence, IPC cited after 1 July 2024
with the BNS counterpart), and records identifiers that link cases. Header lines and the closing formula get status
`form`: they skip the models, are not pending, and the officer can send any of them for translation.

## The automatic nodes

### Two models: a writer and a checker

| Role | Default model | Does |
|---|---|---|
| **Model A, the writer** | `gemma3:4b` | Translates each passage; extracts claims; proposes legal elements |
| **Model B, the checker** | `qwen3:4b` (a different model family) | Reviews each translation against the source; structures the English; verifies claims and elements |

Both are about 4B parameters and run on the CPU of a 16 GB workstation, alongside the `bge-m3` embedding
model and a small NLI model. The checker never sees the writer's reasoning, only the source and the output, so
the two do not share mistakes the way one model checking itself would. Each node does all of model A's work
first and then all of model B's, which keeps model loading to a minimum. The models were chosen by bake-offs on
real Gujarati FIRs ([REAL_DOCUMENT_TEST.md](REAL_DOCUMENT_TEST.md)).

| Node | Input | What it checks | Output |
|---|---|---|---|
| `translate` | Queued passages (≤750 chars) | Language from the script or model A; translation by model A · **L0** English script, length, protected values, not romanized · **L1** every number written in digits survives, amounts keep their order, negation and reported speech survive | English awaiting the checker, or a clarification question |
| `check_translation` | Translated passages | **L3** model B breaks the English into exactly quoted statements (leading title and letter lines excepted); uncovered wording is quoted back to the officer · **L2** model B finds the English faithful to the source, then writes its own English and the NLI model must not find the two versions contradicting each other both ways | Checked English, or a clarification question |
| `extract_claims` | Checked English, up to 25 passages | Exact quote present, fields grounded, model B and NLI (≥ 0.75) agree, every statement covered; up to two repair rounds | Claims with quotes and attribution, or escalations |
| `extract_evidence` (v4) | Checked English of every document, in overlapping chunks | Each fact's exact quote is in the original, values grounded, placeholders intact, model B and NLI agree; a fact read two ways or contradicting another is kept as a conflict, not merged | Immutable, versioned facts for officer review; drafts pin the evidence revision they used |
| `analyze_sections` | Officer-selected incident, KB | Hybrid retrieval and re-ranking (below), then each legal element checked against verified quotes; schedule must be unambiguous | Section findings with evidence and open questions |
| `assess_impact` | A cleared new statement and the baseline analysis | Same legal check, restricted to the incident; differences in sections, elements, exceptions and schedule | No change, evidence change, or material change |

English passages skip translation but still pass L0–L3. A failed check is
retried once if it was a service error. Otherwise the passage waits for the
officer, who can correct the wording or leave it open with a reason. A passage
left open is excluded from claims and does not stop the case in demo mode; in
pilot mode it still blocks FIR approval. With one model configured, L2 is a
self-review and is labelled as such.

### Finding the right sections

| Step | Technique | Why |
|---|---|---|
| 1 | **BM25** over statute text, element statements and retrieval aids | Exact words: "knife", "motorcycle", "threatened" |
| 2 | **Dense retrieval** with `bge-m3` (multilingual embeddings, cached per KB version) | Meaning: "took my phone" finds theft |
| 3 | **Reciprocal rank fusion**, summed over all of the incident's claims | A section supported by several claims rises |
| 4 | **Retrieval aids (doc2query):** example complaints per offence, written by model A from the statute and kept only if NLI shows they support the offence's elements | Bridges how people talk and how statutes are written |
| 5 | **Element-coverage re-ranking:** how strongly the best claim entails each element (NLI) | Explains each candidate; small accuracy gain |
| 6 | Top 6 sections go to LLM element verification | Keeps the slow step small |

On a labelled set of 45 incidents (`python -m spandan.evaluate_retrieval kb`):

| Configuration | hit@1 | recall@5 | MRR |
|---|---|---|---|
| BM25 only (previous default) | 0.16 | 0.36 | 0.27 |
| Dense only | 0.44 | 0.72 | 0.59 |
| Hybrid | 0.38 | 0.77 | 0.56 |
| Hybrid + aids | 0.56 | 0.84 | 0.69 |
| **Hybrid + aids + re-rank** | **0.56** | **0.87** | **0.70** |

## The legal knowledge base

`kb/` is built from the Gazette texts of the three new criminal laws with `python -m spandan.kb`:

| Content | Count | Source |
|---|---|---|
| Provisions (BNS 358, BNSS 531, BSA 170) | 1,059 | Parsed by `spandan/kb/parse_act.py`; every text verified verbatim against its source |
| Offence classification (cognizable, bailable, court) and punishment | 247 | BNSS First Schedule; punishment quoted from the BNS section (`parse_schedule.py`) |
| Element checklists | 68 elements, 31 offences | Drafted from the statute (`kb/authoring/draft_rules.py`); the offences most cited in real Gujarat FIRs |
| Retrieval aids | 142 | Generated and NLI-filtered (`kb/authoring/retrieval_aids.py`); tier 5, not law |
| FIR template, drafting rules, procedure steps, glossary | 36 | Drafted from BNSS sections 173, 176, 180, 105, 47, 51, 193 |
| Gujarat Prohibition Act, 1949 | 175 sections | Official Gujarat government print (as modified to 2015), parsed from its arrangement of sections; the 2017 amendment is registered and flagged |
| Special-law detection | 5 rules | Prohibition Act sections 65, 66, 85 and Motor Vehicles Act sections 184, 185, 3/181 (cited from the 2019 Amendment Act) |

Every authored row is a **draft pending legal review**. `kb/scope.json` lists the offences this release covers;
other offences are retrieved but withheld at analysis. A pilot loads only legally approved rows from a signed
release.

## The officer gates

| Gate | What the officer does | UI tab |
|---|---|---|
| `review_text` | Clarifies or corrects a held passage | Complaint text |
| `review_claims` | Confirms, corrects or prefers accounts; merges entities | Accounts and timeline |
| `review_fir` | Selects the incident, runs analysis, accepts sections, fills fields; an approver signs the exact draft; the officer records the FIR number | FIR |
| `start_plan` | Starts the KB-driven investigation plan | Investigation |
| `investigate` | Completes steps, attaches evidence, adds statements and checks their impact | Investigation |
| `police_report` | Links each element to supporting and contrary evidence; saves a version | Final report |
| `supervisory_review` | A different reviewer recommends approval or returns the report | Review and court |
| `court_follow_up` | Records filing and court events against the approved version | Review and court |

**Checks and questions** is not a gate: it lists what is still open at each stage and answers questions.
For a question in the officer's own words, the most related verified claims are numbered as evidence, model A
drafts at most four sentences that each cite evidence ids, and the NLI model drops any sentence its cited
quotes do not support. If nothing survives, the related evidence is shown instead of an answer.

## Data

| Store | Holds |
|---|---|
| `data/complaints.sqlite3` | Original files and hashes, passages and revisions, verification runs, claims, officer decisions, guidance and report records, evidence and custody |
| `data/pipeline.sqlite3` | LangGraph checkpoints, one thread per case |
| `data/model_cache.sqlite3` | v2: exact-request cache of local model answers (temperature 0, fixed seed), keyed by request and model digest |
| `SPANDAN_KB_DIR` | Legal knowledge base: versioned JSONL tables with source locators, built by `python -m spandan.kb` |

Approvals record the SHA-256 digest of the exact draft. If the evidence or the
KB changes, the approval no longer matches and the draft must be checked again.

## Design decisions

1. **Staged checks, not one prompt.** A single prompt could write an FIR, but
   a mistranslation or unsupported section would be hard to find. Each node
   checks one thing and stops at the failing passage or claim.
2. **A writer and an independent checker.** Two weak models translating
   everything mostly added noise. One model writes and a model from a different
   family checks, so the check is independent without doubling the work.
3. **The KB supplies the law.** Sections come from a signed, versioned KB.
   Model output can never become a legal rule.
4. **The graph routes; the database records.** Routing reads the case
   database, so the graph and the workspace always agree on the next step.
5. **Local first.** Everything runs on one workstation. Ollama listens on
   loopback, NLI runs in-process, and no case data leaves the machine.

## Limits and next steps

- Real Gujarati FIRs were tested ([REAL_DOCUMENT_TEST.md](REAL_DOCUMENT_TEST.md)), but there is no
  independently labelled held-out set, so accuracy is not yet measured. 4B models on a CPU hold many passages
  for the officer; larger models (`gemma3:12b`) pass more when a GPU is available.
- The KB is a draft. Legal review and signing are needed before a pilot. Special laws common in Gujarat FIRs
  are only partly covered: the Motor Vehicles Act is detected and cited, but its consolidated text is not in the KB.
- One workstation, one model server. Shared deployment needs a job queue,
  identity integration and backups.
- Typed text only: there is no OCR or handwriting support.
