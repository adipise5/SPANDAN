# Source-backed case review — paused implementation

The original deployment is healthy on port 8775. Only one SPANDAN app instance may run at any time, including tests. The local WIP commit is a resume point. No rollout has taken place.

## Next integration work

1. Wire the evidence router and extractor into app startup, intake document_status and the existing sequential pipeline. Check old checkpoint recovery, stopping/restarting, and bounded failed/incomplete runs. Respect historical re-review and human OCR release.
2. The extractor currently reads only checked English. Include original language and form coverage, compare actor/owner/identifier against original text, and preserve cross-passage source bounds. Prevent any unsafe historical translation from seeding verified facts.
3. Align the actual evidence GET/correction contract and revision checking across brief.js, the brief API, FIR, plan, report and Q&A. Verify immutable, linked corrections. The real endpoint is POST /evidence/facts/{fact_id}/corrections. The extractor exposes case_evidence and statuses verified/confirmed/corrected; remove guessed provider names and fallback paths that would reintroduce old claims. Validate conflicting facts and source scope before drafting.
4. Test explicitly that a numbered draft remains editable, confirmed imported FIR timing comes from the station record, historical frozen reports do not change and superseded dependencies prevent approval. Compare edited classifications across the UI and backend. Test actual live screens and transitions.
5. Stop the current app before any test that constructs another app. Run full tests, OpenSSL on PATH, JS checks and real local model acceptance against fictional Gujarati, mixed and alternative-layout fixtures. Verify the historical case on a backed-up copy and compare frozen source hashes. Measure latency and memory before shipping. Restore the single original instance if release checks fail.

## Verification so far

An interim run of 47 tests passed. A subsequent run of the original 112 tests found one legacy-plan missing rule ID; that was fixed, and its focused chargesheet suite passed. The 35 new FIR/investigation unit tests and the vehicle/placeholder regression passed on interim code. The final combined tree has not been tested. The previously saved bad H07 translation failed both the new vehicle and bracketed-placeholder checks in a read-only probe.

## Local resume details

Claude CLI used claude-sonnet-5-5 with the Pro subscription. All task workers exited. Resume only on user instruction. Session IDs:

- Evidence: caca71b3-9c16-4a3d-9658-ddcc9c1d15ac
- Workspace: e04bcc55-0bef-4b5c-b86a-201df276f85c
- FIR/investigation: b7725566-678f-4e9c-821c-268fd9d5a051
- Backend integration: fcf4a656-a1d0-49fc-8361-80429355b063

Prompts, terminal runners, result reports and test logs are under %TEMP%/spandan-sonnet-20261118235315. Database backup is under %LOCALAPPDATA%/SPANDAN/backups/pre-evidence-20261118-235904. All three backup databases passed SQLite quick_check. Original image is tagged spandan:pre-evidence-review. Use the same Compose project, GPU override, port 8775 and volumes.
