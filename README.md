# SPANDAN

A local workspace that helps an investigating officer turn a typed complaint
into a reviewed FIR and police report. Local models translate, extract and
check the evidence. A LangGraph pipeline moves each case through its stages
and stops wherever an officer has to decide.

**v4** adds source-backed evidence review (an `extract_evidence` node whose facts keep their source quote and
every officer decision as a new version) and a bilingual case brief whose header English comes from rules, with
rule checks for model mistranslations the v3 checks let through. See [version history](docs/VERSIONS.md) for what
changed in each version and what was measured, and [v3 workflow repairs](docs/V3_WORKFLOW_REPAIRS.md) for v3.

The fast brief introduced in v2 is still the first step:
the moment an FIR or chargesheet arrives, a rules-only `brief` node reads its form header (crime number, sections
with KB punishment and classification, complainant, accused, time and place, officers, vehicles), with the source
quote for every field, an investigation checklist, consistency checks and links to other cases. The models then work
only on the narrative. Upload many files at once; each gets its brief in under a second.
It accepts typed PDF, Word (`.docx`, `.doc`) and UTF-8 text, and scans or photos (JPG, PNG) through OCR.

```
upload ─► route ─(no brief yet)─► brief   rules only: form fields, KB sections, checklist, form lines skip models
            │
upload ─► route ─(text waiting)─► translate ─► check_translation ─► extract_claims ─► extract_evidence ─┐
            ▲  │                  model A        model B + NLI       A, B + NLI         A, B, NLI + rules│
            │  └─(otherwise)─► earliest open officer gate ─┬─ review_text                               │
            │                                              ├─ review_claims                             │
            │                                              ├─ review_fir ─► analyze_sections            │
            │                                              ├─ start_plan                                │
            │                                              ├─ investigate ─► assess_impact              │
            │                                              ├─ police_report                             │
            │                                              ├─ supervisory_review                        │
            │                                              └─ court_follow_up                           │
            └──────────── every gate, action and the evidence step return to route ─────────────────────┘
```

Read **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for how the pipeline,
the checks and the data fit together.

## Run it

v3 and v4 run in Docker only. [Docker](https://docs.docker.com/get-docker/) runs the app and Ollama as two containers;
you don't need to install Python or Ollama. You need 16 GB of RAM (give Docker at least 10 GB); no GPU is needed.
The first command needs the internet once to download two 4B models, an embedding model and a small NLI model
(about 7 GB). After that the app works fully offline.

```bash
docker compose --profile setup run --rm setup
```

```bash
docker compose up -d --build
```

Open <http://127.0.0.1:8765/>, choose **New complaint** and upload `output/pdf/spandan-demo-complaint.pdf`.
The brief and its English are on the case overview within seconds; the case stops at the first officer gate in
about a minute on a laptop CPU. For a full case with witnesses, a Gujarati statement, a scan, evidence and a
reference FIR and police report, follow [demo/README.md](demo/README.md).
**How it works** in the side bar draws the LangGraph pipeline from the compiled graph;
a case's **Pipeline** tab shows where that case is and replays the nodes it ran.

The port is published on the host's loopback only, so other machines on the network cannot reach the app.
Case data, the models and the response cache are kept in Docker volumes (`spandan-v3-data`, `spandan-models`,
`ollama`) and survive restarts. v3 cases live in their own volume, apart from v2's `spandan-data`.
Right after the container starts, the legal KB loads once, which takes up to about 2 minutes on CPU.
For an NVIDIA GPU, add `-f docker-compose.yml -f docker-compose.gpu.yml` to both commands. On Windows this needs
Docker Desktop with WSL2. `docker compose build --build-arg WITH_OFFICE=0` builds a smaller image without
LibreOffice. That image cannot import `.doc` files. `docker compose logs -f spandan` shows the app's log.

Section analysis, the FIR and later stages use the included draft KB in `kb/` (BNS, BNSS, BSA, the Gujarat
Prohibition Act and the Motor Vehicles Act). Demo mode loads it automatically; `SPANDAN_KB_DIR` points
elsewhere and `SPANDAN_KB_DIR=none` turns it off. Its rows are drafts pending legal review (see
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#the-legal-knowledge-base) and [docs/KB_PIPELINE.md](docs/KB_PIPELINE.md)). Other settings and pilot mode
are covered in [docs/SETUP.md](docs/SETUP.md).

For scans and photos, select the document language. Set `SPANDAN_OCR_MODEL` to the name of an installed, image-capable local Ollama model such as `qwen3.5:4b` to draft a transcription from the image. A Tesseract fallback uses the selected language pack and checks word confidence and script. PDF scans require Poppler's `pdftoppm`. The first scanned page receives automatic processing when a vision model is configured. The Tesseract-only path can process up to three pages. Other pages and pages without usable output open for manual transcription. Compare the full text with the original before releasing an OCR-based passage to translation.

## Test it

The tests are for development and run outside Docker, with scripted models (no Ollama needed):

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests
```


The tests use scripted models, so they run without Ollama in about 15 seconds.
To measure the real models, run `python -m spandan.evaluate held-out.json`
(translation gate) or `python -m spandan.evaluate_claims` (claims, on the 50
fictional cases in `fixtures/component2_cases.jsonl`).

## Code map

| Path | Role |
|---|---|
| `spandan/pipeline.py` | LangGraph case pipeline: nodes, router, gates, runner |
| `spandan/brief.py`, `brief_api.py` | v2 case brief: form reader, KB lookup, checklist, triage, cross-case links |
| `bench/bench_pipeline.py` | Runs any version on the same real files and records time, calls and results |
| `spandan/app.py` | FastAPI app, intake and claim-review endpoints, access middleware |
| `spandan/intake.py`, `validation.py`, `rules.py` | File extraction, passages, translation checks L0–L3 |
| `spandan/claims.py`, `claim_graph.py`, `claim_time.py` | Claim extraction and verification, entities, timeline, conflicts |
| `spandan/component3.py`, `component3_api.py` | Section retrieval and element checks, FIR draft, approval, registration |
| `spandan/investigation.py`, `impact.py` | Investigation plan, evidence custody, new-statement impact |
| `spandan/chargesheet.py`, `supervision.py` | Police report, supervisory review, court follow-up |
| `spandan/accounts.py`, `pilot.py` | Pilot sign-in, roles, signed KB verification |
| `spandan/quality.py` | Case checks and evidence-backed answers |
| `spandan/kb/` | Knowledge-base build and validation CLI |
| `spandan/web/` | Browser workspace (no build step) |
