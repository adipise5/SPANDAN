# Phase 1: measurement, fail-closed checks, local-only models

Branch `phase1-measurement`, cut from tag `v6.0` (136203b). Every item is labelled **implemented** (code and tests in
this branch), **measured** (a number from a run, with the command) or **proposed** (not done).

## 1. What changed

| Item | Label | Where |
|---|---|---|
| Cross-translation NLI fails closed: NLI down -> hold (slot `service`); pair over 512 tokens -> compared sentence by sentence when the sentence counts match, else hold (slot `length`). Before, both cases let the passage pass | implemented | `spandan/validation.py` (`cross_translation_check`), `spandan/models.py` (`NLIInputTooLong`) |
| Evidence NLI veto fails closed: a batch error is retried pair by pair; a pair that still cannot be checked sends the fact to needs-review (`nli_unchecked`) instead of passing | implemented | `spandan/evidence.py` |
| Number words: L1 checks "Number words kept" and "No numbers added" (Gujarati, Hindi, English number words and digits; 1 and English clock times excluded) | implemented, measured | `spandan/rules.py` |
| Bug: English uncertainty markers ("I think", "I suspect", "I am not sure") never matched after casefold | implemented | `spandan/rules.py` (`marker_anchors`, `regex.I`) |
| Bug: the Gujarati month key for December held zero-width spaces and never matched | implemented | `spandan/rules.py` |
| Silent normaliser repairs are now recorded as checks (`Normaliser repair`, `Normaliser repairs`) so the officer view and the benchmark can count them | implemented | `spandan/validation.py`, `spandan/claims.py` |
| Flaky scheduler test (one-second timestamps tie on fast machines; failed on v3.0 to v6.0): the log carries a sequence number | implemented | `spandan/pipeline.py`, `tests/test_v3_scheduler.py` |
| O5 local-only models: model URL must be loopback or an allow-listed host; socket-level egress guard in the app and in every benchmark process; model digests locked by setup and checked at runtime | implemented, tested | `spandan/netguard.py`, `spandan/models.py`, `spandan/setup_models.py`, `bench/spandan_bench/runner.py` |
| O5 Docker isolation: the app and the runtime Ollama sit on internal networks only (no route out); a port gateway from the same image is the only runtime container on a routed network and cannot reach Ollama; downloads only under the `setup` profile | implemented, measured in Docker | `docker-compose.yml`, `spandan/portforward.py`, `tests/docker/isolation_check.sh` |
| Romanised Gujarati / Hindi number words ("be", "tran", "paanch hajaar") account for numbers in the English, so clean romanised passages are not held | implemented, measured | `spandan/rules.py` (`romanised_numbers`) |
| Pinned Python dependencies | implemented | `requirements.lock` |
| Benchmark kit: error taxonomy, injected-error generator, statistics (Clopper-Pearson, document bootstrap, design effect, risk-coverage, AURC, kappa), split and freeze rules, privacy guards, adversarial slices | implemented | `bench/spandan_bench/` |
| Model-free gate evaluator with ablations and slices | implemented, measured | `bench/evaluate_symbolic.py` |
| Real-model gate evaluator, baselines B0/B1/B2/B4, annotation scorer, stage profiler, passage maker | implemented (smoke-tested with scripted models only) | `bench/evaluate_gates.py`, `bench/run_baselines.py`, `bench/score_annotations.py`, `bench/profile_stages.py`, `bench/make_passages.py` |
| Calibration refuses frozen-test documents | implemented | `bench/checklist/calibrate_trust.py --frozen` |
| Reader trust: calibration asks the model exactly as the app does (same client, answer schema, seed, context, token budget); the table records the model digest and the app trusts it only for that build; "auto" needs the one-sided 95% lower bound on dev precision to reach 0.9 (v6 used the point estimate over 3 or more answers) | implemented, measured on the v6 counts | `spandan/reader.py`, `bench/checklist/read_cases.py`, `bench/checklist/calibrate_trust.py`, `spandan/reader_trust.json` |
| Case database schema version (`PRAGMA user_version`); a database from a newer SPANDAN is refused | implemented | `spandan/store.py` |
| Rule-gate (L0+L1) table for every tagged version v1.0 to v6.0 | measured (fictional) | `bench/evaluate_symbolic.py --repo` |
| Gate table builder: the baselines-with-CIs table from the aggregate files, with what is missing | implemented | `bench/phase1_gate.py` |
| Protocol: metrics, critical-error definitions, annotation guide, alpha/delta with clustering | implemented (document) | [BENCHMARK_PROTOCOL.md](BENCHMARK_PROTOCOL.md) |
| Baselines on real FIRs, per-version pipeline table, latency and memory on the target workstation, trust recalibration | **pending**: Aditya runs section 3 on the authorised machine | |
| B3 (retrieval-augmented baseline) | proposed | |

Version constants: `VALIDATOR_VERSION` typed-validator-v3 -> v3.2, `RULES_VERSION` typed-anchors-v2 -> v3.1,
`EVIDENCE_VERSION` evidence-v2 -> v2.1, claims `VERSION` claims-v3 -> v3.1, `READER_VERSION` reader-v6.0 -> v6.1,
store `SCHEMA_VERSION` 0 -> 1.

## 2. Results in this branch (fictional data, no models)

Measured with `python bench/evaluate_symbolic.py --slice all --out <file>` (and `--repo <worktree of v6.0>` for
the before column) on `bench/spandan_bench/data/fictional_dev.jsonl`: 28 fictional pairs in 8 documents, written
for development and **not** checked by a native speaker. L0 and L1 only; the model gates (L2, L3) are not in
these numbers. Small n: read the intervals in the JSON, not the point rates.

| Rule gates (L0+L1) | v6.0 | phase1 |
|---|---|---|
| Clean false alarms | 1/28 | 0/28 |
| Critical escapes, all types | 39/80 | 33/80 |
| Quantity escapes | 6/10 | 0/10 |
| Polarity / evidentiality / speaker / entity escapes | 0/28, 2/6, 16/20, 15/16 | unchanged |

Per version, same 28 pairs (`--repo <worktree of the tag>`; files `bench/results/phase1_symbolic_fictional_<tag>.json`):

| Version | Clean false alarms | Critical escapes | Quantity | Speaker |
|---|---|---|---|---|
| v1.0, v2.0, v2.1, v3.0 | 1/28 | 42/80 | 6/10 | 19/20 |
| v4.0, v5.0, v6.0 | 1/28 | 39/80 | 6/10 | 16/20 |
| phase1 | 0/28 | 33/80 | 0/10 | 16/20 |

Polarity (0/28), evidentiality (2/6) and entity (15/16) escapes are the same in every version. The v4.0 step is
the rule checks added for mistranslations that passed v3 (speaker roles).

Reader trust under the new rule, recomputed from the counts in the v6 table (measured; no model run): the v6 table
let the model act alone on 20 fact/answer directions; with the 95% lower bound none qualifies (the best, 18 of 18
right on `road_accident` = no, has a lower bound of 0.847; 29 of 29 is the minimum for 0.9). The shipped table also
has no model digest and was measured with different decoding from the app, so until it is recalibrated (3.6) the
app treats every reader answer as a suggestion. Expected effect: more officer questions per FIR than v6's 0.63
actions; the size is measured by `run_benchmark.py --policy app` in 3.6.

Adversarial slices (same command). Speaker and entity errors are left to the model gates by design, so the escape
counts below are dominated by them.

| Slice | pairs | v6.0 false alarms / escapes | phase1 false alarms / escapes |
|---|---|---|---|
| Gujarati digits | 2 | 0/2, 4/7 | 0/2, 3/7 |
| Devanagari digits | 3 | 0/3, 4/9 | 0/3, 3/9 |
| Romanised Gujarati | 18 | 7/18, 27/51 | 7/18, 23/51 |
| Code-mixed | 6 | 0/6, 11/19 | 0/6, 9/19 |
| OCR noise (3%) | 16 | 2/16, 24/48 | 1/16, 21/48 |
| Prompt injection | 28 | 1/28, 37/100 | 0/28, 32/100 |
| Homoglyphs in the English | 28 | 28/28 held, 0/80 | 28/28 held, 0/80 |

Romanised Gujarati, traced. Before the romanised fix, Phase 1 held 4 more clean passages than v6.0 (11/18). All
four were held by "No numbers added": the English had seven, two, three and five thousand, and the rules did not
read "saat", "be", "tran" or "paanch hajaar". They are regression cases in `tests/test_phase1_fail_closed.py`.
With the fix, clean holds are 7/18 (same as v6.0) and escapes go from 16/51 to 23/51. All 7 new escapes are
entity (4) and speaker (3) errors on those same four passages: they had been "caught" only because the clean
passage was already held, not because any rule saw the error. Quantity and polarity escapes are unchanged.
The 7 holds left are the same as v6.0's ("Meaning markers" 3, "Roles not invented" 4).

Homoglyph English is held on every passage by the L0 English check (fails closed, correctly, but nothing is released).

Tests: `python -m unittest discover -s tests` with the network namespace down except loopback (section 4 below for
the run in this branch).

## 3. Runs on the authorised machine

The real FIRs, their extracted text and every case-level output stay on that machine. Each script below refuses a
`--private` path inside the repository and refuses to write an aggregate that contains Gujarati or Devanagari text
or phone numbers. Send back only the files written to `bench/results/`.

Commands are shown for bash. On Windows PowerShell, set a variable with `$env:NAME = "value"` instead of
`NAME=value`, and use `\` in paths.

### 3.1 Setup (the only step with internet)

```bash
git clone https://github.com/adipise5/SPANDAN && cd SPANDAN && git checkout phase1-measurement
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.lock
# Native Ollama listens on loopback by default; make it explicit before starting the service:
export OLLAMA_HOST=127.0.0.1:11434                  # Windows: setx OLLAMA_HOST 127.0.0.1:11434, then restart Ollama
python -m spandan.setup_models                      # pulls gemma3:4b, qwen3:4b, bge-m3 and the NLI model; writes models/models.lock.json
```

Then take the machine offline (or block outbound traffic in the firewall) for everything below. Every benchmark
process also installs the egress guard itself (`SPANDAN_EGRESS_GUARD=1` is the default).

Docker instead: `docker compose --profile setup run --rm setup` once, online; then `docker compose up -d`. Then
check the runtime isolation (needs bash and curl; on Windows run it in WSL or Git Bash):

```bash
bash tests/docker/isolation_check.sh
```

It starts the runtime stack under its own project name with a canary server on another network and on the host,
confirms that an ordinary container can reach the canaries, that the app reaches Ollama and the host reaches the
app on 127.0.0.1, and that neither the app (from a fresh process, so the app's own guard is not loaded) nor
Ollama can reach the canaries, 1.1.1.1:443, 8.8.8.8:53 or resolve a public name, and that neither has a default
route. It must print `ALL PASSED`.

### 3.2 Tests

```bash
python -m unittest discover -s tests
```

### 3.3 Private inputs and the split

```bash
P=/secure/spandan_private                          # outside the repository
python bench/checklist/extract_texts.py --out $P/texts <folder of FIRs> <folder of chargesheets>
python bench/make_passages.py --texts $P/texts --salt "<secret, recorded off-repo>" --out $P/bench
```

A reviewer then writes the correct English for each line of `$P/bench/pairs_todo.jsonl` and saves it as
`$P/bench/pairs.jsonl` (skip lines nobody can verify).

Freeze the split once. All 35 current FIRs were read while the rules were written, so list them as seen: they can
be train or dev, never frozen test. **The frozen test needs FIRs nobody on the project has read**; until those
exist, every number is a dev number and is reported as such.

```bash
cd bench
python -m spandan_bench.splits --docs $P/bench/doc_ids.txt --seen $P/bench/doc_ids.txt \
    --salt "<split salt>" --out spandan_bench/frozen_test.json --note "<date, who, why>"
cd ..
```

### 3.4 Gates and baselines (dev split)

```bash
L=<machine label, e.g. i5-16gb-cpu>
# Rule gates only, before/after and leave-one-out (minutes, no models):
python bench/evaluate_symbolic.py --pairs $P/bench/pairs.jsonl --ablate each --slice all \
    --out bench/results/phase1_symbolic_real_$L.json
git worktree add ../SPANDAN_v6 v6.0
python bench/evaluate_symbolic.py --pairs $P/bench/pairs.jsonl --repo ../SPANDAN_v6 \
    --out bench/results/phase1_symbolic_real_v6.0_$L.json

# Full gate stack with the local models, clean + injected errors, then each slice:
python bench/evaluate_gates.py --pairs $P/bench/pairs.jsonl --private $P/out/gates.jsonl \
    --out bench/results/phase1_gates_$L.json
for S in gu_digits romanised code_mixed ocr_noise prompt_injection homoglyph; do
  python bench/evaluate_gates.py --pairs $P/bench/pairs.jsonl --slice $S --private $P/out/gates_$S.jsonl \
      --out bench/results/phase1_gates_${S}_$L.json
done

# Baselines (same model A in all; outputs go to the annotators):
for C in B0 B1 B2 B4; do
  python bench/run_baselines.py --config $C --passages $P/bench/passages.jsonl \
      --private $P/out/${C}_outputs.jsonl --out bench/results/phase1_${C}_$L.json
done
python bench/run_baselines.py --config B4 --slice prompt_injection --passages $P/bench/passages.jsonl \
    --private $P/out/B4_injection_outputs.jsonl --out bench/results/phase1_B4_injection_$L.json
```

### 3.5 Annotation and scoring

Two annotators label each released English independently, without seeing which configuration wrote it, using the
guide in [BENCHMARK_PROTOCOL.md](BENCHMARK_PROTOCOL.md). Report kappa before any escape rate; below 0.6, revise the
guide and relabel before scoring.

```bash
python bench/score_annotations.py --outputs $P/out/B0_outputs.jsonl $P/out/B1_outputs.jsonl \
    $P/out/B2_outputs.jsonl $P/out/B4_outputs.jsonl \
    --labels-a $P/labels/annot_A.jsonl --labels-b $P/labels/annot_B.jsonl [--adjudicated $P/labels/adj.jsonl] \
    --alpha 0.02 --delta 0.05 --out bench/results/phase1_scores_dev_$L.json
```

alpha = 0.02 and delta = 0.05 are planning values. The output reports three upper bounds (per sentence, document
bootstrap, design effect); the clustered ones are the ones to quote.

### 3.6 Latency, memory and the per-version table

```bash
SPANDAN_CPU_ONLY=1 python bench/profile_stages.py --out bench/results/phase1_profile_$L.json $P/firs/*.pdf

for V in v1.0 v2.0 v2.1 v3.0 v4.0 v5.0 v6.0; do
  git worktree add ../SPANDAN_$V $V 2>/dev/null; cp -r models ../SPANDAN_$V/
  python bench/bench_pipeline.py --repo ../SPANDAN_$V --label $V --out bench/results/phase1_pipeline_${V}_$L.json $P/firs/*.pdf
done
python bench/bench_pipeline.py --repo . --label phase1 --out bench/results/phase1_pipeline_phase1_$L.json $P/firs/*.pdf

python bench/checklist/run_benchmark.py --texts $P/texts --label phase1 --out bench/checklist/results/phase1_$L.json

# Reader trust, recalibrated under the app's own decoding (dev split only), then the officer burden it gives:
python bench/checklist/read_cases.py --texts $P/texts --model qwen3:4b --private $P/out/readings_qwen3.json \
    --out bench/checklist/results/readings_phase1_$L.json
python bench/checklist/calibrate_trust.py --readings $P/out/readings_qwen3.json \
    --frozen bench/spandan_bench/frozen_test.json --out spandan/reader_trust.json
python bench/checklist/run_benchmark.py --texts $P/texts --readings $P/out/readings_qwen3.json --policy app \
    --label phase1-app --out bench/checklist/results/phase1_app_$L.json
```

### 3.6b The gate table

```bash
python bench/phase1_gate.py --label $L --out bench/results/phase1_gate_$L.md
```

It prints the baselines table (B0, B1, B2, B4: coverage, escape rate, exact 95% CI, the clustered upper bounds,
whether alpha is met, AURC, seconds per passage) and says MET only when every baseline is scored and kappa is at
least 0.6; otherwise it lists what is missing. Send this file with the other aggregates.

### 3.7 Before sending results back

```bash
python -m unittest tests.test_no_real_text       # scans bench/results for document text
git status --short bench/                        # only aggregate JSON files should be new
```

## 4. Not verified here

- Nothing in this branch has run against real FIRs or real Ollama models; the model-gate, baseline, profile,
  per-version pipeline and recalibrated trust numbers are pending on the authorised machine.
- The fictional pairs were written by the developer, not a native speaker; slice transforms (romanisation,
  code-mixing, OCR noise) are rule-based approximations of real input.
- `tests/docker/isolation_check.sh` was run in a Linux sandbox (Docker 29.9.3, Compose 5.7.1) with a test image
  that is the real Dockerfile minus its apt layer (the sandbox cannot reach the Debian mirrors). Docker Desktop on
  Windows or macOS was not tested; its networking differs, so run the script there too.
