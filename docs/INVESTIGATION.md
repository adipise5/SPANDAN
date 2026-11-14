# Investigation workspace

Open **Sections and FIR → Investigation workspace**. Record FIR registration
and load the same validated KB release used for registration. Select **Create
investigation plan**. The workspace sorts dated steps by deadline and shows
undated steps below them. Expand a step to see its citations, dependencies,
completion criteria, assigned officer, forms, evidence and history.

## Configure steps

Add an optional `investigation` object to a reviewed row in
`procedure/procedure_rules.jsonl`. Existing guidance rows without this object
keep their existing behavior. The object supports these keys.

| Key | Meaning |
|---|---|
| `instructions` | Reviewed officer guidance |
| `jurisdiction` | Optional exact jurisdiction code |
| `prerequisites` | Investigation rule IDs that must be completed first |
| `fields` | Field definitions with `id`, `label`, `kind` and `required` |
| `attachment_kinds` | Required document, photo, video, audio or other attachment types |
| `due_days_after_registration` | Optional calendar-day offset from recorded registration time in IST |
| `requires_confirmation` | Require an explicit applicability decision with a reason |

Supported field types are text, date, integer and yes/no confirmation. A rule
with an empty `applies_to` list is general. A rule with matching registered
sections is case-specific. The planner understands `always: true` and
`max_punishment_years_gte` triggers. Other triggers stay pending applicability
review. Configure explicit confirmation when a notification, authorization or
other external condition needs checking. The existing free-text deadline
stays visible as guidance. Use the numeric due-date field only where the
reviewed rule actually measures from registration.

## Evidence and completion

Attach original files up to 10 MB with acquisition time and source. The
workspace preserves their bytes, records SHA-256, checks integrity on download,
and records custody transfers separately. Attachment type is entered by the
officer. Pilot completion requires approver review of the submitted field
values, required attachments, completion criteria and prerequisites.

Pilot case owners grant access to individual configured accounts. Witness
records inherit the parent case's access. The pilot still needs managed
workstation storage, backups, retention and a client-approved evidence handling
process. The evidence register does not perform media analysis or replace a
forensic acquisition system.

## Officer updates and impact review

Use **Add statement** inside a step or under **Officer updates and impact
review**. A statement can reference an exhibit already attached to the step.
It enters the complaint intake and claim-review workflow as a new source.
Raw attachments appear separately and do not supply claims.

After the statement clears review, open its update card and select its
relationship to the baseline incident. Record the reason and choose **Check
impact**. The review uses the pinned KB and re-runs retrieval and element
checks for the linked incident. It compares findings and shows the affected
steps and proposed changes. Evidence-only attachments are reviewed without
rerunning legal analysis.

Before registration, an applicable statement update can publish refreshed
guidance for the officer to review and use to prepare a revised draft. Draft
approval still requires a current evidence snapshot. After registration, a
material change creates a section-alteration review item and preserves the
registered FIR, existing plan and completed work. Proposed step additions and
removals are shown for review. This stage does not apply them to the plan.

Rechecks require the baseline KB version and support up to 24 selected
claims per incident. Unresolved claim conflicts require officer review.
Charge-sheet preparation remains a separate stage.
