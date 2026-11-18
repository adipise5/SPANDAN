# Source-backed case review

The source-review build is deployed on port 8775 using the existing Compose project, GPU override, and data volume. Run only one SPANDAN instance at a time. The pre-rollout copy of the three SQLite databases is at C:\Users\prish\AppData\Local\SPANDAN\backups\pre-source-review-rollout-20261119005014. All three passed integrity checks. The previous application image is tagged spandan:pre-evidence-review.

## Implementation and verification

- Cursor CLI ran two implementation passes using the explicit argument --model 'composer-2.5[fast=false]'. Session IDs are c5d17100-3b72-40d8-8266-1f96e6bef1eb and e93ef782-8a76-4ec7-bd5d-e6793050a668. Cursor worked from a source-only copy.
- Evidence extraction and verification run through the local case worker. The workspace shows source passages, conflicting readings, and versioned officer decisions. Drafts use accepted evidence and pin the evidence revision. Historical exports continue to use saved records.
- The full suite passed 194 tests. The targeted rerun after guarding legacy-translation exports passed 25 tests. The browser scripts also parsed together in HTML load order.
- The historical case copy preserved the occurrence interval, police receipt time, and saved record digests. The model recheck held H07 on the changed registration and inserted placeholder. On the deployed case, H07 displays Needs recheck and is absent from the checked-text export. The deployed case files and historical FIR and report records matched the pre-rollout backup.
- Live fictional inputs produced an English fact with an immutable officer decision and sent the Gujarati and mixed-language inputs to officer review. One run under queue load took approximately 78 seconds for the short English input, 112 seconds for the mixed-language input, and 145 seconds for the Gujarati draft.
- The original case still needs officer comparison for the Gujarati narrative. Use Brief and English, then Preview changes to inspect the updated brief before applying it. Open first section takes the officer to H07 for an individual recheck. The investigation plan preserves the earlier decision that the arrest action did not apply.

## Rollback

Stop the deployed app before starting a rollback. Use the preserved image and the pre-rollout database copy from the same backup point. Keep the original project, port and model service. Verify the document and historical record digests after restoring.
