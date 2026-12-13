# SPANDAN-Bench protocol (Phase 1)

Status: **scaffolding implemented, no real-document result yet.** Every number below that is not marked as measured
is a placeholder of the form `[BENCHMARK_METRIC: field | script: name]`.

## 1. What is measured

| Stage | Metric | Script |
|---|---|---|
| Translation gates (rules only) | escape rate per injected critical error type, clean false-alarm rate, leave-one-out ablation | `bench/evaluate_symbolic.py` (model-free) |
| Translation gates (full stack) | same, with the real models, NLI and frames | `bench/evaluate_gates.py` |
| Released English | critical-error escape rate among released sentences, coverage, risk-coverage / AURC, per language | `bench/run_baselines.py` + `bench/score_annotations.py` |
| Baselines | B0 single pass, B1 self-check, B2 two models without rules/NLI, B4 full stack | `bench/run_baselines.py --config` |
| Per version v1–v6 | pipeline cost and holds | `bench/bench_pipeline.py --repo <worktree>` |
| Checklist (v5/v6) | checklist F1, law recall, officer actions | `bench/checklist/run_benchmark.py` |
| Hardware (O6) | per-stage latency, peak RSS of app + Ollama | `bench/profile_stages.py` |

Claim precision and section recall@5 keep their existing scripts (`spandan/evaluate_claims.py`,
`spandan/evaluate_retrieval.py`) on dev fixtures; a frozen-test version is Phase 3 work.

## 2. Critical errors (O2)

Defined in `bench/spandan_bench/taxonomy.py`. A released sentence has a **critical error** if, compared with the
source, it changes:

- **polarity**: whether the event happened (negation lost or added);
- **speaker**: who says it (complainant, accused, witness, officer swapped);
- **evidentiality**: firsthand vs hearsay vs suspicion/inference;
- **quantity**: a number, amount, count, date, time or age changed, dropped or invented;
- **entity**: a person, vehicle, phone, place or object changed, swapped between parties or invented.

Everything else (fluency, a minor omission, a transliteration variant of the same name) is minor and does not count
toward α. The unit is the released sentence; a released sentence with any critical error counts once.

## 3. Splits (rule 4)

`bench/spandan_bench/splits.py`:

- Split by **document**, never by passage. Assignment is a keyed hash of the document id (salt recorded), 50/25/25.
- All 35 FIRs and 5 chargesheets used up to v6 were read by the authors while writing rules: they are
  `seen_by_authors` and can be train or dev, **never frozen test**. A frozen test needs new documents.
- `freeze()` writes `frozen_test.json` once (ids + sha256), committed. Every tuning script calls `tuning_ids()`,
  which raises `FrozenTestLeak` on a frozen id (wired into `bench/checklist/calibrate_trust.py --frozen`).
- Fixtures authored with the rules (`fixtures/`, `bench/spandan_bench/data/fictional_dev.jsonl`) are dev-only.

## 4. Annotation guide (two annotators)

For each released English sentence, with the source beside it, each annotator independently records
`{doc, id, config, critical: true|false, types: [...]}` using §2. Annotators do not see the configuration name or the
gate results. Disagreements are adjudicated by a third person or by discussion, recorded in `adjudicated.jsonl`.
Agreement: Cohen's κ on the critical yes/no label and per type (`score_annotations.py`). Report κ before any
escape-rate number; if κ < 0.6 on critical, fix the guide and re-annotate before scoring.

All label files are private and stay on the authorised machine.

## 5. α, δ and clustering (O2, provisional)

Planning values: **α = 0.02, δ = 0.05** (critical escapes per released sentence, one-sided confidence 95 %).
They are not acceptance criteria until the baseline has been measured on the dev split.

Errors cluster within a FIR (one hard layout, one bad translator pass), so sentences are not independent.
`stats.alpha_check` reports three upper bounds and uses the most conservative:

1. exact Clopper-Pearson over sentences (optimistic under clustering);
2. a document-level bootstrap (resamples whole FIRs);
3. Clopper-Pearson with the effective sample size n / DEFF, where DEFF = 1 + (m − 1)·ICC is estimated from the data.

With zero observed escapes, 149 independent released sentences are needed for a 2 % bound at δ = 0.05
(`stats.sentences_needed`); clustering raises that by the design effect.

## 6. Privacy

Case-level output (English, verdicts per passage, labels) goes only to `--private` paths, which the scripts refuse if
they are inside the repository. Aggregates are refused if they contain a Gujarati or Devanagari run of 40+ characters
or a phone number. `tests/test_no_real_text.py` scans every committed JSON under `bench/`.
