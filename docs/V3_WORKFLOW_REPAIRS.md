# SPANDAN v3 workflow repairs

These changes are based on the two workflows found in the running v3 instance at commit `1c5daac`. One case had a registered FIR and a saved report with outstanding evidence and a missing checklist. The other had checked text and open account decisions.

## What officers and reviewers can do

| Workflow | Behavior |
| --- | --- |
| Pick up a case | The case list uses the same next-action logic as the overview. A case with checked text can still say **Review accounts**. A case with evidence blocking the report can open those items from the overview. |
| Resolve outstanding evidence | The report distinguishes unresolved passages from newly queued checks. Its actions open the exact passage, claim, investigation step, update, or report field when that record has a destination. The Brief and English page shows the text status and comparison shortcuts above the case brief. |
| Recover a historical checklist | A reviewer can inspect and save a separate checklist supplement from the analysis ID frozen at registration. The app checks the registered KB digest and the section mapping. If the original analysis has no recoverable rows, an officer can record a legal review request and continue drafting. The report remains blocked at approval until the necessary evidence and rules are available. |
| Prepare a new FIR | The FIR page names sections with missing report checklists. The pilot approval and registration endpoints enforce that preflight. Demo mode uses the explicit warning so draft KB data can still be used for practice. |
| Print a report | The print button carries the saved draft or approval ID. Printing draft A continues to show A after draft B is saved. The disposition determines the print title. Older URLs using `print_version=latest` still work. |
| Add or correct a statement date | Supply the date the statement was made at upload or edit it in Documents. The timeline uses that date to resolve relative dates in firsthand statements. Missing reference dates produce a clarification instead of an invented date. A reported person's relative date still needs its own reference. |
| Review a form update | For an older brief, select **Review updated form extraction** and preview the changes. Applying the preview saves a new brief and queues previously skipped passages that the extractor can no longer account for. Already checked and manually reviewed passages retain their existing histories. |
| Review scans | App uploads create pending OCR work for each scanned page. The local worker takes one page per turn and presents its draft for human transcription review. PDF pages with sparse text and an image enter this queue. The source page remains available when local OCR is unavailable or yields an unusable result. |

## Data and API contracts

- **Case state.** The backend uses `case_summary()` and `next_work()` for the officer's list and overview. The report exposes `blockers` and `current_readiness` alongside saved readiness messages. Blockers identify the item, its destination and the relevant role. Approval recalculates readiness against the current case.
- **Checklist provenance.** The supplement is a separate case record keyed to the registration ID and linked to its saved analysis. It can fill an empty checklist slot for a registered section. It carries the KB digest and the recording reviewer. The context version changes when the supplement is saved, so an earlier report draft must be reviewed again. If the historical analysis is missing the needed rules, technical recovery ends with a recorded legal review request. A qualified reviewer still has to resolve the legal content.
- **Date provenance.** The additive `statement_dates` table stores a date per uploaded document. Date edits append an audit record and use a compare-and-set check. The graph version includes explicit dates. Older documents default to an unknown statement date. The date is deliberately omitted during multi-file intake because individual records can have different dates.
- **Officer commands.** The workspace sends an `Idempotency-Key` to the existing analysis and impact endpoints, along with `If-Match` when the browser has the graph version. It receives HTTP `202` with a command ID and a status URL. The case worker processes pending commands in order. It rechecks evidence version and current pilot permissions before inference and again before saving. Successful domain records and command outcomes commit together. On checkpoint replay the worker can read the recorded outcome. Clients that omit the idempotency header retain the synchronous behavior.
- **Case evidence.** The FIR's selected incident limits pilot claim suggestions. Report suggestions use the frozen incident and current, verified same-incident additions where such a scope exists. Evidence Q&A filters by the bound incident and requires an informative word match before asking the local model. This is conservative lexical retrieval. The answer still goes through citation and entailment checks.
- **Bounded translation recovery.** If the writer exhausts its output budget, it can retry using two sentence-sized source parts. The app records the split offsets relative to the effective source and rechecks the assembled English against the whole passage. A failed split returns a length review. Local inference failures retain their service category and the bounded retry behavior.
- **Continued access checks.** Cross-case relevance decisions include the preceding decision ID. A second tab editing an older decision gets a conflict. Status and source routes continue to use case membership checks. OCR drafts are marked as machine transcriptions until an officer checks them.

## Run, back up, and restore

Rebuild the current Docker service using the same Compose project, port configuration, and optional GPU override as the current deployment.

```powershell
docker compose up -d --build spandan
docker compose ps
```

The updated app creates its additive tables when it opens the case store. Use a separate copied workspace for a migration rehearsal. For a rollback point, stop only the app service so case records and LangGraph checkpoints stop changing, then copy the entire data directory from the existing stopped container. Include SQLite WAL files when they are present. Keep this local backup with the same protections as the original case data.

```powershell
docker compose stop spandan
$spandanContainer = docker compose ps --all --quiet spandan
$spandanBackup = Join-Path $env:LOCALAPPDATA ('SPANDAN\backups\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $spandanBackup -Force
docker cp "${spandanContainer}:/data/." $spandanBackup
docker compose up -d spandan
```

For rollback, use the image and data copy from the same backup point. Mount the copy into a separate test container or set `SPANDAN_DATA_DIR` to a local copy for the Python test launcher. Confirm case counts, existing reviewer actions, and saved report IDs and digests before switching over. A fresh checkpoint can reconstruct routing from the authoritative case data, but it does not reproduce the complete historical graph trace.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
Get-ChildItem spandan/web -Filter *.js | ForEach-Object { node --check $_.FullName }
git diff --check
```

The full suite ran 112 tests with 111 passing and one skipped. The added regressions exercise exact report printing, recovery from the analysis referenced by the frozen registration, duplicate command submission, pending command recovery from a restored database, background OCR including mixed PDFs, revision-safe statement dates, and short Gujarati observations inside forms.

A Chrome smoke test verified the case-list action, the bilingual shortcuts, navigation focus, and saving the statement date in a temporary workspace. A read-only SQLite backup of the two running Docker cases restored in a temporary workspace under the updated schema. Case-list actions matched their overviews, the historical FIR's saved draft printed by ID, and the complaint no longer showed FIR-only missing fields. The rebuilt `spandan:v3-workflow-fixes` image served the app from isolated storage and reported real local model, OCR, and PDF rasterizer readiness.

The benchmark now distinguishes the saved brief and first verified claim timestamps from API observations. Stored timestamps have one-second resolution. The harness marks gate timeouts and counts cache hits within model-client calls.

On the same Docker Ollama service with GPU access, `gemma3:4b` and `qwen3:4b`, the warm-model smoke test used a fictional one-sentence English statement. V2.1 reached the FIR review gate in 10.2 seconds and the updated v3 reached it in 8.2 seconds. Both made three model-client calls, recorded one verified claim, and had zero cache hits. The fixtures ran once per version with a fresh case store in sequence. This establishes that the real model path runs through the updated workflow. Broader throughput, held-out Gujarati accuracy, and time to a correct officer decision still require representative measurements. Legal review of the bundled draft KB remains outstanding.
