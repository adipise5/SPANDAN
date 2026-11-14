# Charge-sheet preparation

Open **Investigation → Charge-sheet preparation** after registering the FIR.
The guide uses the pinned KB release and the registered sections. An officer
links each person and section to the cleared claims for the incident and
records supporting and contrary material for each element. Exhibits come
from the case evidence register. A section-alteration finding is visible in
the update review. Adding altered sections to the report requires a separate
approved section-baseline workflow.

## Configure the report in the KB

Add one approved procedure row with a `report_template` object to
`procedure/procedure_rules.jsonl`. Use a cited, client-approved template with
`fields` containing `id`, `label`, `kind` and `required`. Supported kinds
are text, date, integer and confirmation. Set `jurisdiction` to the
investigation jurisdiction code for a local template, or omit it for an
approved general template. A matching local template takes precedence.

Approved evidence requirements can declare `annexure_kind` and link to
elements with `applies_to_elements`. The officer indexes exhibits, maps them
to each applicable requirement, or records the reason a requirement does
not apply. Define jurisdiction-specific certificate, custody, witness and
reporting requirements in the reviewed KB. Attachment type and officer
assessment are review inputs. They do not establish admissibility.

## Save and approve

1. Record the officer's disposition and element assessments. Add references
   for the material reviewed and explain the conclusion.
2. Save a version. The workspace shows separate checks for outstanding
   investigation and updates, package completeness, and element assessment.
3. An authorized approver approves the current version. A case, claim,
   evidence, custody, or investigation update can make an unapproved
   draft stale. Approval binds the draft ID and content digest.
4. Download the approved JSON snapshot with its FIR reference, fields,
   evidence matrix, citations, annexure index and custody history. Annexure
   originals remain available from the investigation evidence register.
5. After further investigation, prepare a supplementary version linked to
   the previous approval. Earlier approved exports remain available by
   approval ID and preserve their recorded contents.

The workflow supports local report preparation and review. Court filing,
State-specific official export formats and a client-reviewed report KB
require separate configuration or integration.
