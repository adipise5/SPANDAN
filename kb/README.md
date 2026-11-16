# SPANDAN knowledge base

Version: `kb_2026_11_draft` (draft)

This folder is the versioned input to SPANDAN's legal knowledge pipeline. It
contains structured JSON Lines rule tables and a citation-ready retrieval
corpus. Empty files are intentional until sourced rows are added.

## Trust rules

- Every legal rule must cite a registered source and exact locator.
- Statutory text is copied exactly; explanations are separately authored.
- Historical cases are examples only and must be de-identified before import.
- Conflicting sources remain separate and are marked `conflict`.
- Build tooling never marks content `approved`; only a legal expert may do so.
- Stable IDs are never reused. Superseded rows are deprecated, not deleted.

Run `python -m spandan.kb validate .` before packaging a release.
