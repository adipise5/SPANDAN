# Phase 2: verifiability and gated self-improvement (O1, O3)

Branch `phase2-verifiability`, cut from `phase1-measurement` (36e402b). Labels: **implemented** (code and tests in this
branch), **measured** (a number from a run, with the command), **proposed** (not done).

## Summary

1. Every model call records the sha256 of the exact system prompt it sent; all 16 prompt texts are locked in
   `spandan/prompts.lock.json`, and a test fails if a prompt changes without a new `PROMPT_VERSION`.
2. Every write to the 15 case tables lands in an append-only, hash-chained `events` table through SQLite triggers,
   in the same transaction, with content hashed, not copied. Graph node runs are logged too.
3. Every released English sentence points to a character span of the uploaded document; FIR narrative quotes are
   located in the original or flagged.
4. `python -m spandan.replay` recomputes a passage's rule checks exactly, and re-runs its model checks from the
   response cache, reporting any difference.
5. Officer corrections are harvested as labelled, feature-only records. Proposals (marker terms, the L2 limit) are
   accepted only if critical escapes do not rise in total or for any type. Every proposal goes to a hash-chained
   ledger, and nothing goes live until a person runs `apply`.

## 1. What changed

| Item | Label | Where |
|---|---|---|
| Prompt registry and lock: 16 prompt texts hashed; `python -m spandan.prompts --write` refuses a changed prompt with an unchanged `PROMPT_VERSION`. `PROMPT_VERSION` typed-prompts-v2 -> v3 (v4.0 changed `REVIEW_PROMPT` without a bump). Prompt text unchanged; the cache key does not include the version, so Phase 1 cached responses stay valid | implemented | `spandan/prompts.py`, `spandan/prompts.lock.json`, `spandan/models.py`, `spandan/component3.py` (element prompts moved to constants, text unchanged) |
| Each model call records `prompt_sha256` and `cache_key`; each passage run records `prompt_digest` | implemented | `spandan/models.py`, `spandan/validation.py` |
| Hash-chained event log: AFTER INSERT/UPDATE/DELETE triggers on 15 case tables, `events` refuses UPDATE and DELETE, tables created later get triggers on the next connection, graph nodes append `graph` events. Schema version 1 -> 2 | implemented, measured | `spandan/events.py`, `spandan/store.py`, `spandan/pipeline.py` |
| Provenance: per English sentence, the source span (sentence-level when sentence counts match, otherwise passage-level, labelled), offset and source-hash checks; FIR narrative quotes located exactly or with whitespace collapsed | implemented | `spandan/provenance.py` |
| Replay: L0+L1 recomputed from the stored masked source and English; versions and prompt digest compared; model checks re-run against the response cache | implemented | `spandan/replay.py` |
| Correction harvester: feedback, reviews, claim decisions, evidence revisions -> labelled records (`escape`, `clean`, `caught`), salted hashes, no text and no officer names by default; `--with-text` masks identifiers and marks every record `needs_human_deid`; refuses to write inside the repository; skips frozen-test documents | implemented | `spandan/learning.py` |
| Proposal generator and acceptance test: marker terms evaluated model-free on dev pairs (`tuning_ids` refuses frozen-test documents); L2 limit chosen from officer-labelled recorded scores, minimum 30 labels; hash-chained ledger; `apply` writes `spandan/learned.json`, and `RULES_VERSION` then gains `+learned-<digest>` | implemented, measured (fictional) | `bench/learn.py`, `spandan/learning.py`, `spandan/rules.py`, `spandan/validation.py` |
| Real-FIR replay and harvest, adjudicated labels, held-out acceptance set | **proposed**: needs the authorised machine and officers | |

## 2. Metrics

| Metric | Before | After | Data / command |
|---|---|---|---|
| L0+L1 critical escapes (no overlay applied) | 33/80 | 33/80 | fictional dev, `python bench/evaluate_symbolic.py --out ...` (unchanged by design) |
| L0+L1 clean false alarms (no overlay applied) | 0/28 | 0/28 | same |
| Events written for one test case (upload to FIR review) | none | 32 (15 passages, 7 graph, 10 other) | measured in container |
| Write cost per feedback insert, triggers on vs off | 67-97 us | 112-159 us | 2000 inserts x 3, container (4 CPU, SQLite 3.53.1), not the target workstation |
| Ledger demo, proposal 1 (uncertainty/gu `એવું લાગે છે`) | 33/80 escapes, 0 false alarms | 31/80, 0: accepted | `bench/learn.py markers --proposals bench/results/phase2_learning_terms_fictional.json --ledger bench/results/phase2_learning_ledger_fictional.jsonl` |
| Ledger demo, proposal 2 (reported speech/en `saw`, a negative control) | 33/80 | 34/80 (evidentiality 2 -> 3): rejected | same |
| Full test suite | 308 OK | 333 run: 332 OK, 1 error, fixed (see 3) -> file re-run OK | `python -m unittest discover -s tests` (offline) |

The ledger demo shows the mechanism works; it is not a claimed accuracy gain. The 28 fictional pairs were written by
the authors and are the only dev data here, so a term accepted on them is tuned and measured on the same pairs.
Neither accepted proposal is applied in this branch.

## 3. What got worse

- Writes to a case table cost about 50 us more (measured above). Negligible beside model calls, but real.
- A write to the case database from outside SPANDAN (for example the `sqlite3` shell on a restored backup) now
  fails with `no such function: sha256` unless the writer registers it (`events.register(conn)`). This is a deliberate
  fail-closed choice, but it broke one existing test that wrote to a restored backup; the test now registers the
  function. Backups themselves (SQLite backup API, file copy) are unaffected.
- The database grows by one `events` row per write (about 200 bytes).

## 4. Not verified

- Nothing here was run on real FIRs or with the real models; replay of model checks was tested with scripted models.
- The event log is tamper-evident only against an anchor kept off the machine (`python -m spandan.events anchor`);
  someone with file access can drop the triggers and rebuild a consistent chain.
- `--with-text` masking does not remove names or places; a person must de-identify before any fixture.
- Threshold proposals use officer labels, not adjudicated ones, and recorded scores from one model build.

## 5. Commands for the authorised machine

    python -m spandan.events verify --data <data folder>
    python -m spandan.events anchor --data <data folder>          # record the output off the machine
    python -m spandan.provenance --data <data folder> --case <id>
    python -m spandan.replay --data <data folder> --case <id> --models
    python -m spandan.learning harvest --data <data folder> --out <private dir>/harvest.jsonl --salt <secret> \
        --frozen bench/spandan_bench/frozen_test.json --summary <private dir>/harvest_summary.json
    python bench/learn.py threshold --harvest <private dir>/harvest.jsonl --ledger <private dir>/ledger.jsonl
    python -m spandan.learning curve --ledger <private dir>/ledger.jsonl

Share `harvest_summary.json` and the ledger (counts only). Keep `harvest.jsonl` private.

## 6. Gate

Phase 2 is complete in code when the suite is green and Aditya approves the commits. Real-FIR replay and harvest
wait for the Phase 1 runs on the authorised machine.
