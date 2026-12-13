# Setup and configuration

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `SPANDAN_PORT` | `8765` | Port on 127.0.0.1 |
| `SPANDAN_DATA_DIR` | `data` | Case database, uploads and pipeline checkpoints. One app process per folder |
| `SPANDAN_MODEL_A` / `SPANDAN_MODEL_B` | `gemma3:4b` / `qwen3:4b` | Writer and checker; use different model families. Set B equal to A for single-model mode. With a GPU, `gemma3:12b` / `qwen3:8b` translate better |
| `SPANDAN_CPU_ONLY` | unset | `1` forces CPU inference, to reproduce the target workstation |
| `SPANDAN_NLI_DIR` | `models/nli` | MiniLM NLI model (downloaded by `spandan.setup_models`) |
| `SPANDAN_KB_DIR` | `kb` in demo mode | Legal KB folder. Required for sections, FIR, plan and report. `none` turns it off; pilot mode needs it set explicitly |
| `SPANDAN_EMBED_MODEL` | `bge-m3` | Embedding model for section retrieval; `none` turns dense retrieval off |
| `SPANDAN_CACHE_DIR` | `models/retrieval-cache` | KB embeddings, computed once per machine on the first section analysis (a few minutes on a CPU) |
| `SPANDAN_MODE` | `demo` | `pilot` turns on accounts and a signed KB |
| `SPANDAN_OLLAMA_URL` | `http://127.0.0.1:11434` | Model server. Must be loopback, or a host named in `SPANDAN_ALLOWED_MODEL_HOSTS`; anything else is refused at start |
| `SPANDAN_ALLOWED_MODEL_HOSTS` | empty (Docker image: `ollama`) | Comma-separated non-loopback host names the app may reach for models (the compose service on the internal network) |
| `SPANDAN_EGRESS_GUARD` | `1` | The app refuses every outbound socket that is not loopback or an allowed model host (`spandan/netguard.py`). `0` turns it off for debugging only |
| `SPANDAN_MODEL_LOCK` | `models/models.lock.json` | Model digests written by `spandan.setup_models`; models whose digest differs are refused at runtime |

## Legal knowledge base

Build and validate a KB with `python -m spandan.kb` (see
[KB_PIPELINE.md](KB_PIPELINE.md)). Later stages read these optional objects
from approved rows:

- **FIR template.** `fir/fir_fields.jsonl` and `fir/drafting_rules.jsonl`.
  The `filled_from` keys `approved_sections`, `offence_date`, `received_at`,
  `narrative` and `occurrence_place` fill automatically. Other fields need
  officer input.
- **Investigation steps.** Add `investigation` to a row in
  `procedure/procedure_rules.jsonl` with `instructions`, `prerequisites`,
  `fields` (`id`, `label`, `kind`, `required`), `attachment_kinds`,
  `due_days_after_registration` and `requires_confirmation`. An empty
  `applies_to` list makes the step general.
- **Police report.** Add one approved procedure row with a `report_template`
  object (`fields`). Evidence requirements can declare `annexure_kind` and
  `applies_to_elements`.

## Pilot mode

Pilot mode adds sign-in, four roles and a signed KB. Use a new data folder.

| Variable | Value |
|---|---|
| `SPANDAN_MODE` | `pilot` |
| `SPANDAN_PILOT_ACCOUNTS` | JSON file with a bootstrap admin: `{"admin": {"role": "admin", "password_hash": "…"}}`. Create the hash with `spandan.pilot.password_hash` |
| `SPANDAN_KB_REVIEW_KEY` | Public key (PEM) that verifies `RELEASE.sig` |
| `SPANDAN_KB_REVIEW_DIR` | Draft KB for the legal review workspace |

| Role | Can do |
|---|---|
| Investigating officer | Opens complaints, works assigned cases in their station, records registration, grants case access |
| Legal authority | Reviews KB rows, approves FIR drafts and reports, supervises |
| Translation reviewer | Compares source and machine translation on assigned cases |
| Administrator | Manages accounts only, with no access to case content |

To sign a reviewed release, set `status` to `approved` and `reviewed_by` in
`RELEASE.json`, then sign it away from the workstation:

```sh
openssl dgst -sha256 -sign review-private.pem -out RELEASE.sig RELEASE.json
```

Use fictional data until the models, the KB and the workstation have been
evaluated and approved.
