# SPANDAN v3 implementation brief

**Decision.** Keep the offline, source-linked workflow. Make the unit of machine work a small batch of versioned passages. Make the unit of officer work a specific decision with the original evidence beside it. The central evaluation question is how quickly a person can reach a *correct, traceable* decision on an unfamiliar case.

## What v2.1 actually does

Reviewed baseline: tag `v2.1`, commit `790c3f8`. Docker packaging is the main change after v2.0. The previous review ran 63 tests, with 62 passing and one skipped. It exercised fictional FIRs using scripted models. The CPU timings below are historical real-model results.

- The case already has a compiled LangGraph, a SQLite checkpointer, a thread keyed by case and graph revision, conditional routing, and eight officer gates using `interrupt()`. The router reconstructs the next stage from persisted case records. An officer sees a next action. New evidence and impact comparison already exist. Preserve these investments. [Case graph](../spandan/pipeline.py) · [Impact review](../spandan/impact.py)
- The quick worker advances new cases to their brief and stops before model work. A separate worker then advances a case under a case lock. Translate, check and claim nodes each drain available work in loops. Individual results are already saved with revision checks, but the graph advances and records the node summary only after a loop finishes. A large case can occupy the processor while another case waits for its first checked passage. Measure that delay under mixed loads. [Worker and nodes](../spandan/pipeline.py) · [Passage persistence](../spandan/store.py)
- The review found three concrete defects. An unfamiliar observation inside a form header was skipped despite having no extracted field. A linked case appeared in the API but stayed invisible in Chrome until reload because an expanded checklist suppressed rendering. By code inspection, cross-case matching applies no per-result case access filter. These are v3's first fixes. [Triage](../spandan/brief.py) · [Refresh](../spandan/web/app.js) · [Link lookup](../spandan/brief_api.py)

## Proposed execution graph

```mermaid
flowchart TD
  A[Document received or revised] --> B[Preserve original, segment and identify source spans]
  B --> C[Publish provisional brief and classify span coverage]
  C -->|Recognized fields| D[Show source-linked fields and permitted case matches]
  C -->|Narrative or unexplained spans| E[Queue a small passage batch]
  C -->|Unreadable scan| O[Request transcription against original]
  O -->|Reviewed revision| E
  E --> F[Prepare model input and run writer]
  F --> G[Verify anchors, meaning, attribution and coverage]
  G -->|Supported| H[Extract and verify quoted claims]
  G -->|Source ambiguity| I[Publish review item with source]
  H -->|Conflict or insufficient support| I
  I -->|Officer correction| E
  I -->|Recorded disposition| J[Reconcile current claims and open issues]
  H -->|Supported| J
  J --> K[Determine affected findings and check case readiness]
  K -->|Review due| L[Case gate with versioned human decision]
  L -->|Eligible and approved| M[FIR, plan, report or supervisory handoff]
  M -->|New evidence| A
  F -->|Service failure| R[Retry with backoff or pause machine work]
  G -->|Service failure| R
  H -->|Service failure| R
  R -->|Dependency ready| E
```

The diagram describes proposed behavior. The passage queue and review inbox persist separately so an ambiguous passage can wait while other passages finish. A provisional brief is readable as soon as form extraction completes. Publishing the brief never satisfies the evidence requirements of an approval gate.

### Implementation decisions and reasons

| Change | Implementation | Why it earns its place |
|---|---|---|
| Give fast triage an explicit coverage decision | Record source document, revision, offsets and the recognized field for each consumed span. Route unexplained text inside headers and closing blocks for checking. Publish the basic brief before slow KB enrichment, and show when enrichment is pending or unavailable. | An unfamiliar line can contain the only witness observation. Slow legal lookup should not hide fields already read from the form. |
| Schedule bounded work | Keep a parent case graph for lifecycle decisions. Use a passage-processing subgraph for one bounded batch. Start with one active inference worker and compare batch sizes on the actual CPU and GPU. After a batch, persist results and return control to a fair scheduler outside the graph invocation. Prefer the brief narrative early and give older work a turn. | Adding nodes alone does not release the existing worker or case lock. Yielding between batches makes the first verified evidence available sooner while batching limits model swaps. |
| Make different failures take different edges | Preserve the existing writer, independent checker, NLI and source checks. On truncation, split at a sentence boundary with an original-offset map. For unspaced Gujarati, test spacing changes on the translator's input copy. Retry a transient service failure within a fixed budget and then show “local model unavailable”. Ask the officer about source ambiguity or a material disagreement. | Each recovery action addresses a different cause. The current validation exception path can turn infrastructure failure into a clarification question. Keep that work out of the officer's inbox. |
| Represent decisions explicitly | Give every review item an ID, source revision, failed check, quoted passage, allowed actions and required role. On submit, validate role, revision and outstanding decision in SQLite, then resume the correct thread or enqueue its work. Show who confirmed, corrected or left an item open. Preserve existing pilot approval rules. | A reviewer can tell exactly what needs judgment. A second browser or old tab cannot silently resolve a newer revision. |
| Make replay safe | Persist a job ID before dispatch. Give each machine result a unique key derived from stage, input revisions and configuration digest. Give officer commands a client-stable ID. In one domain transaction save the result, complete the job and record the event. On replay, return the previous committed result. Checkpoint graph state with IDs and cursors, keeping original evidence and decisions in the case store. | Case records and graph checkpoints live in separate SQLite databases. A crash between a domain write and the next checkpoint must yield one logical decision. A checkpoint alone cannot guarantee this. |
| Explain what new evidence changes | Extend existing impact comparison with dependencies from source revisions to claims, claims to findings and findings to draft versions. On new evidence, search for *new* candidate findings as well as revisiting existing dependencies. Fall back to a full reassessment when dependency coverage is uncertain or the KB changes. Preserve the registered baseline and show the difference for review. | A witness correction can invalidate a finding while leaving most of the case usable. Selective recomputation is credible only if it agrees with a full run and can discover a new issue. |
| Expose actual execution | Retain the compiled graph view. Add structured, local events for batch queued, verification complete, held, decision recorded, resumed and outputs affected. Include run ID, elapsed time, source reference and plain-language reason. Publish changes after the database commit. Keep detailed timings behind the officer view. | The professor can follow one piece of evidence through a real branch and resume. The officer can see why work stopped and what to do. |

**Backend boundaries.** Start with a jobs table in the existing case database and one local process. Enqueue work in the transaction that creates its input. Claim jobs atomically, recover expired claims and reject late writes against superseded input. Return a job ID for long-running section analysis and impact checks, which currently run via the inline `Pipeline.act()` path. Preserve existing API behavior until its client consumes the new status contract. Keep readiness checks authoritative at approval time. Profile repeated `case_summary()` and cross-case lookup before introducing incremental summary tables. Use the current per-graph revision convention to start v3 from stored v2 case records, and test an existing paused case during migration.

**LangGraph ownership.** The parent graph owns case transitions, eligibility, human interrupts and resume. The passage subgraph owns verification branches and bounded repair. SQLite owns evidence, work items and decisions. The scheduler owns resource limits and fairness. The model proposes translations and claims, while deterministic checks and authorized people control release. An interrupted node may execute again on resume, so perform irreversible work through replay-safe writes. [LangGraph guidance on node boundaries and interrupts](https://docs.langchain.com/oss/javascript/langgraph/thinking-in-langgraph)

## Other product improvements

| Area | Deliverable and acceptance check |
|---|---|
| Officer workspace | Put the next decision, open issues and possible case matches above the full checklist. Add a keyboard-accessible **View original** action for each field, including vehicle numbers. A user can open both source lines for a match and mark its relevance. |
| Live updates and efficiency | Update individual regions while a checklist is open or a review is being typed. Combine the three overview reads behind a versioned response, or fetch changes since an event cursor. An idle case should incur little work. Test two tabs, lost connectivity and reconnect. |
| Case isolation and search | Apply the same membership and station checks to every returned match as to directly opening a case. Index normalized identifiers and distinguish exact identifier matches from weaker name matches. A restricted match must reveal no title, section, count or identifier. |
| Review priorities | Distinguish “machine working”, “you can decide now”, “another reviewer needed” and “local service needs attention”. On the case list, filter by needs-review and search by case reference. In bulk intake, say that each FIR opens a separate case and show per-file outcomes with retry. |
| Evidence and legal guidance | Label form-extracted, machine-checked and officer-confirmed information. Retain firsthand versus reported speech and source revision in exports. Display the KB release and review status for a legal finding, show unsupported elements explicitly, and distinguish a section cited on a form from one assessed against evidence. |
| Language and accessibility | Compare Gujarati and checked English side by side, preserve original digits and spellings, and highlight the exact disputed phrase. Use text labels as well as color. Check keyboard use, zoom and readability on the presentation projector. |
| Offline operations | Add a local readiness screen for writer, checker, OCR language data, NLI and KB warm-up. State which functions are available during a partial outage. Rehearse on a separate fictional data directory and test restore from a consistent backup of the case store and checkpoints. |

## Delivery order and proof

1. **Tomorrow's presentation.** Rehearse the shipping v2.1 build. Correct slides 19–20 about graph scope and persistent checkpoints. Show a completed fictional run, the node history and one actual officer gate. Put the proposed graph on a separately labeled v3 slide. A saved trace of an actual run is a dependable fallback for slow local inference.
2. **First v3 increment.** Fix span triage, stale overview and cross-case authorization. Add regressions for the extra header note, an expanded checklist receiving a new match, and two officers with disjoint case access. Ship source inspection for both sides of a permitted vehicle match.
3. **Second increment.** Implement one full passage path with bounded scheduling, durable jobs, distinct service/ambiguity routes and a versioned review. Test two cases arriving together, duplicate submits, a correction during inference and restart immediately after a result is committed. A completed job produces one current result, an old result cannot overwrite the correction, and later cases make progress.
4. **Third increment.** Implement the impact difference view, then selective recomputation. Compare the incremental and full results on additions, corrections, retractions and KB changes. Introduce optimization only where they agree. A frozen FIR remains tied to its approved input.

**Faculty demonstration of v3 once implemented.** Use Ankit's fictional statement. He directly observed Ritu's injury and explicitly says he did not see the snatching. Show the original sentence, the claim and its attribution. In a clearly labeled scripted fault-injection run, supply a candidate that calls him an eyewitness. Show the failed check, the branch to human review, a correction, the resumed run and the affected draft finding. Display a before/after count of recomputed items alongside their source references. The audience can judge whether the system made the right decision. [Witness fixture](../demo/2_witnesses/witness_ankit_shah.txt)

**Evaluation.** Compare v2.1 and v3 on the same hardware, models, KB and documents. Report cold and warm runs separately. Measure time to brief, first checked claim, first actionable review and first *correct* officer decision. Record model calls, queue time, rechecks and officer minutes per case. Use independently labeled, held-out forms and witness narratives, including another station's layout, OCR errors, negation, hearsay and conflicting dates. Report counts and denominators for incorrect claims released, correct claims unnecessarily held and source spans silently omitted. Compare officers or proxy users performing the same task from source documents alone and with SPANDAN, counterbalancing case order. Label proxy users as such.

**Baseline to beat.** On one recorded CPU FIR, the first brief appeared in 2.2 seconds, the officer gate took 19.3 minutes and one passage was held. Across 35 familiar FIRs, 225 of 609 passages skipped model processing. These measurements establish speed and triage coverage. Officer time saved and correctness on new forms remain open evaluation questions. [Timing data](../bench/results/summary.json) · [Coverage data](../bench/results/brief_coverage.json)
