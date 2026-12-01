# v6: a generic reader for the checklist, and what 4B models can and cannot do

Question: v5 reads the 24 case facts with phrase lists written from one police station's FIRs. Can small local
models (CPU class, 4B) read them instead, so the checklist works on documents worded differently?
Same data, gold labels, dev/test split and metrics as v5 ([../v5/BENCHMARK.md](../v5/BENCHMARK.md)).

## What was built

`spandan/reader.py` and a LangGraph node `read_case` (after `brief`, before translation):

1. **Retrieve.** Split the case file into sentences (abbreviations such as મો.સા. do not split). For each fact,
   bge-m3 (multilingual embeddings, local) picks the 5 most relevant sentences. Fallback: character trigrams.
2. **Ask one narrow question.** The model gets the fact's definition (the annotation guideline, not keywords), the
   numbered sentences, and answers yes / no / not stated with the sentence number. The quote is that sentence, so
   it is in the document by construction. A failure or a yes without a sentence is an abstention.
3. **Trust per fact, measured.** `bench/checklist/calibrate_trust.py` measures on the dev split how often each fact's
   yes and no are right; an answer direction is trusted only at precision ≥ 0.9 over ≥ 3 answers
   (`spandan/reader_trust.json`). A model the table was not measured on is never trusted.
4. **Fuse with the rules.** Form fields, cited sections, accepted evidence and officer answers always win. Default
   mode *fill*: the model settles only facts the rules left unknown; a trusted answer is used, an untrusted one is
   shown on the officer's question as a suggestion with its sentence (nothing pre-selected).

Privacy: documents go only to Ollama on 127.0.0.1 (scripts refuse other hosts and cloud models); quotes stay in a
file outside the repository; `tests/test_no_real_text.py` fails if text, phone numbers or file names reach the
committed results.

## Choosing the prompt (dev split only, 18 FIRs, 431 labels; the model reading all 24 facts alone)

| Reader | Precision | Recall |
|---|---|---|
| Rules (v5 phrase lists) | 0.980 | 1.000 |
| gemma3:4b, yes/no question | 0.525 | 0.969 |
| gemma3:4b, forced choice A/B/not stated | 0.384 | 0.908 |
| qwen3:4b, yes/no question (**chosen**) | 0.735 | 0.878 |
| qwen3:4b, forced choice | 0.716 | 0.745 |
| qwen3:4b on English renderings (gemma3:4b translation) | 0.706 | 0.786 |
| MiniLM NLI on English renderings, best threshold | 0.750 | 0.122 |

Small models over-answer "yes" (gemma most). Retrieval was not the problem: the right sentences were found; the
models misjudge them. Translating first did not help.

## Results (all 35 FIRs and 5 chargesheets; qwen3:4b; trust calibrated on dev; test = 17 held-out FIRs)

| Policy | Facts F1 (test) | Checklist F1 (test) | IO steps proposed, incl. "may apply" (T3) | Officer actions per FIR |
|---|---|---|---|---|
| Rules only (v5) | 0.965 | 0.972 | 0.750 | 0.63 |
| **App default: fill + trust** | 0.965 | 0.972 | 0.750 | 0.63 (suggestions shown on 0.17 questions) |
| Fill without trust | 0.971 | 0.972 | 0.708 | 0.57 |
| Calibrated: model also reads what the lists read; disagreement → question | 0.927 | **0.975** | **0.792** | 1.80 |
| Override: model replaces the lists | 0.830 | 0.885 | 0.750 | 3.80 |
| Model "done" readings added (fill) | 0.971 | 0.946 | 0.708 | 2.06 |
| *Phrase lists off (unseen wording), no model* | 0.759 | 0.886 | 0.708 | 3.03 |
| *Phrase lists off, model reads* | 0.821 | 0.888 | 0.708 | 3.94 |
| *Phrase lists off, calibrated* | 0.740 | 0.886 | 0.792 | 5.03 |

Steps done: the model's "this step was carried out" was right 23% of the time on dev (22 answers), so the
calibration switches it off; completion stays with the phrase lists (FIRs P 0.88 R 1.00).

## What this shows

- **The law is general, the reading is not.** With the phrase lists off, the checklist still scores 0.886 on the
  test FIRs (v4: 0.649), because the form, the cited sections and the legal conditions carry most of it.
- **A 4B model recovers recall but not precision.** On unseen wording (lists off) it lifts fact recall from 0.61 to
  0.94, but at precision 0.73 every extra fact it reads costs a correction: officer actions rise, they do not fall.
- **Best accuracy and best automation pull apart.** Letting the model question the phrase lists gives the most
  accurate checklist and the most steps proposed (0.975, 0.792) but triples officer actions. The app keeps the
  automation-first default; the calibrated mode is one setting (`SPANDAN_READER_MODE=calibrated`).
- **Silent errors are avoided by design.** Live on a fictional case, qwen3:4b read a class 8 girl as "not a minor";
  untrusted, it stayed a suggestion and the missing-child steps stayed "may apply" with a question.
- **Cost.** About 40 model calls (≈ 70 s, laptop GPU) to read all 24 facts; in the app's fill mode only unknown
  facts are asked: 8 in 35 FIRs here, so most cases need no model call at all.

## Limits and next steps

- One station's FIRs; "lists off" stands in for unseen wording, it is not a second station. Labelled FIRs from
  another district are the real test.
- The trust table rests on few answers per fact (0 to 18); it is re-run with `calibrate_trust.py` for any new model.
- Next: run the same benchmark with a larger local model (qwen3:8b, gemma3:12b are installed) and switch to the
  calibrated mode only if officer actions fall; grow the phrase lists from officer answers, using the model's
  quoted sentence as the candidate wording, each addition checked on the benchmark.

## Reproduce

```powershell
.\.venv\Scripts\python.exe bench\checklist\read_cases.py --texts $env:TEMP\spandan-texts --model qwen3:4b --private $env:TEMP\spandan-private\readings_qwen3-4b.json --out bench\checklist\results\readings_qwen3-4b.json
```

```powershell
.\.venv\Scripts\python.exe bench\checklist\calibrate_trust.py --readings $env:TEMP\spandan-private\readings_qwen3-4b.json --out spandan\reader_trust.json
```

```powershell
.\.venv\Scripts\python.exe bench\checklist\run_benchmark.py --texts $env:TEMP\spandan-texts --readings $env:TEMP\spandan-private\readings_qwen3-4b.json --policy app --out bench\checklist\results\v6_app.json
```
