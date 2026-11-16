# SPANDAN architecture

SPANDAN helps an investigating officer (IO) turn a typed complaint into a
reviewed FIR and, later, a police report. Small local models do the reading
and checking. The officer makes every decision.

## One pipeline per case

Each case is one run of a [LangGraph](https://langchain-ai.github.io/langgraph/)
state graph (`spandan/pipeline.py`). The graph has two kinds of node:

- **Automatic nodes** call the local models and save their results.
- **Officer gates** pause the graph with `interrupt()` until someone acts in the workspace.

```mermaid
flowchart TD
    upload([Complaint or witness statement uploaded]) --> V
    V["verify_translation<br/>two models translate · checks L0–L3"] --> C
    C["extract_claims<br/>model A extracts · model B + NLI verify"] --> R{route}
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
    A --> V
    IM --> V
    T & K & F & P & I & PR & S & CF -. officer acts .-> V
```

Rounded boxes are automatic. Double-bordered boxes are officer gates.

**The loop is the main idea.** Every officer action resumes the graph at
`verify_translation`. If a new witness statement or corrected passage is
waiting, it is checked before anything downstream continues. If nothing is
waiting, the automatic nodes finish in milliseconds and the router picks the
next gate.

### How LangGraph is used

| Feature | Where | Why |
|---|---|---|
| `StateGraph` with a thread per case | `build()`, `thread_id = case id` | Each case keeps its own position and history |
| Conditional edge (`route`) | after `extract_claims` | One function decides the next stage from the case data |
| `interrupt()` / `Command(resume=…)` | officer gates | The graph waits for a person, then continues where it stopped |
| `Command(goto=…)` | gates → `analyze_sections`, `assess_impact` | An officer request starts a specific automatic node |
| `SqliteSaver` checkpointer | `data/pipeline.sqlite3` | A restarted app continues every case from its last step |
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

## The automatic nodes

| Node | Input | What it checks | Output |
|---|---|---|---|
| `verify_translation` | Queued passages (≤750 chars) | **L0** structure and placeholders · **L1** numbers, dates, negation, reported speech · **L2** the two English versions entail each other (NLI ≥ 0.80) · **L3** who did what, to whom, when and where matches the original | Checked English, or a clarification question |
| `extract_claims` | Checked English, five passages per batch | Exact quote present, fields grounded, model B and NLI (≥ 0.75) agree, every statement covered; up to two repair rounds | Claims with quotes and attribution, or escalations |
| `analyze_sections` | Officer-selected incident, signed KB | Candidate BNS sections by keyword and exact search; each legal element and exception checked against verified quotes; schedule must be unambiguous | Section findings with evidence and open questions |
| `assess_impact` | A cleared new statement and the baseline analysis | Same legal check, restricted to the incident; differences in sections, elements, exceptions and schedule | No change, evidence change, or material change |

English passages skip translation but still pass L0–L3. A failed check is
retried once if it was a service error. Otherwise the passage waits for the
officer.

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

## Data

| Store | Holds |
|---|---|
| `data/complaints.sqlite3` | Original files and hashes, passages and revisions, verification runs, claims, officer decisions, guidance and report records, evidence and custody |
| `data/pipeline.sqlite3` | LangGraph checkpoints, one thread per case |
| `SPANDAN_KB_DIR` | Legal knowledge base: versioned JSONL tables with source locators, built by `python -m spandan.kb` |

Approvals record the SHA-256 digest of the exact draft. If the evidence or the
KB changes, the approval no longer matches and the draft must be checked again.

## Design decisions

1. **Staged checks, not one prompt.** A single prompt could write an FIR, but
   a mistranslation or unsupported section would be hard to find. Each node
   checks one thing and stops at the failing passage or claim.
2. **Two different local models.** Model A (`qwen2.5:3b`) and model B
   (`llama3.2:3b`) translate independently and verify each other's claims.
   Agreement between them is only one signal, so L1 and L3 compare directly
   with the original.
3. **The KB supplies the law.** Sections come from a signed, versioned KB.
   Model output can never become a legal rule.
4. **The graph routes; the database records.** Routing reads the case
   database, so the graph and the workspace always agree on the next step.
5. **Local first.** Everything runs on one workstation. Ollama listens on
   loopback, NLI runs in-process, and no case data leaves the machine.

## Limits and next steps

- Accuracy is untested on real cases. The repository has a claims development
  set (50 fictional cases) and evaluators (`spandan.evaluate`,
  `spandan.evaluate_claims`), but no independently labelled held-out set.
- The KB is a draft. Legal review and signing are needed before a pilot.
- One workstation, one model server. Shared deployment needs a job queue,
  identity integration and backups.
- Typed text only: there is no OCR or handwriting support.
