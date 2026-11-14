# SPANDAN investigation lifecycle

The table maps the Gujarat investigation-assistant design brief to the
current SPANDAN workflow. “Partial” means the existing feature covers a
local workflow and still needs the listed extensions.

| Module | Current coverage | Remaining work |
| --- | --- | --- |
| 01. Intake and digitization | Typed complaint intake with original bytes and page or passage references | Gujarati and English OCR, handwriting evaluation, duplicate review |
| 02. Fact and claim extraction | Local extraction, source quotes, contradictions, timeline | Held-out validation and reviewer checks by language |
| 03. Clarification and triage | Intake clarification and evidence-gap questions | Reviewed urgent safety, protection and preservation workflows |
| 04. Legal classification | Section search, elements and cited review | Client-approved coverage of applicable State rules, special laws and transitional cases |
| 05. FIR, NCR and enquiry | Routing guidance and local FIR registration record | Authorized NCR and enquiry records, transfers and official identifiers |
| 06. FIR review | Source-linked drafts, version approval and frozen registration | Client form verification and authorized registration integration |
| 07. Investigation plan | Cited tasks, dependencies, forms and completion review | More approved playbooks and event-specific deadline triggers |
| 08. Evidence register | Original digital files, hashes, case permissions and custody events | Physical exhibit, seal and storage records, approved evidence-system links |
| 09. Persons and statements | Source-linked statements and officer updates | Restricted person records and reviewed witness or victim safeguards |
| 10. Case diary | Incident timeline and activity history | Dedicated officer-authored diary and authorized format |
| 11. Quality and gaps | Claim conflicts, impact checks, report readiness | Continuous review of leads, alternatives and unresolved evidence across the case |
| 12. Legal research | Cited KB search inside section analysis | Standalone research workspace with authority and validity filters |
| 13. Completion assessment | Separate investigation, package and assessment checks | Additional client-approved completeness criteria |
| 14. Final report | Charge-sheet or insufficient-evidence working report and supplementary snapshots | Client-approved report forms and authorized submission |
| 15. Report quality | Element and annexure checks, stale-draft blocking | Held-out deficiency evaluation and local procedural checks |
| 16. Supervisory review | Versioned review assignment, recommendation and return for correction | Prosecutor identity and institutional access policy |
| 17. Court follow-up | Manual filing, court observations, deficiencies and further-investigation records | Authorized court connection, rule-based deadlines and filing acknowledgements |
| 18. Learning | Case audit records and officer feedback | Approved analytics, de-identification and controlled evaluation releases |

## Supervisory review and court follow-up

Open **Charge-sheet preparation → Supervision and court**. Save a current
report with all readiness checks resolved. In pilot mode, the draft author
assigns a different configured approver with case access. The reviewer reads
the submitted fields, claim sources and annexures, then recommends approval
or returns the draft with correction notes. Save a new version after
corrections. A recommendation applies to the reviewed draft digest and
becomes part of the final approval record. Demo mode retains its direct
approval flow when a review has not been requested.

After official filing outside SPANDAN, an approver can record its reference
and time against the approved snapshot. Later entries link to that same
filing. A further-investigation entry records the authority reference supplied
by the officer. Follow-up records can inform a supplementary draft and do
not rewrite a prior approved export. The official system remains the source
of filing status. This workspace does not verify court authorization or
calculate statutory deadlines.

## Next implementation priorities

1. Add an officer-authored case diary, with occurrence times distinct from
   entry times and links to existing tasks, statements and exhibits.
2. Extend the signed KB with reviewed event triggers and versioned deadline
   rules. Obtain the applicable Gujarat notifications, forms and procedures
   from the client before enabling operational timers.
3. Add a non-blocking authorized registration record so verification gaps do
   not prevent an officer from recording a lawful external registration or
   referral. Evaluate OCR and expand special-law and transitional coverage
   against independently reviewed cases.
4. Add approved official-system interfaces only after confirming the
   identifiers, access model, data exchange terms and testing environment.
