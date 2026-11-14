# SPANDAN pilot workspace

The pilot is a loopback-only workspace for an authorized team on a managed
workstation. The officer who creates a case is its owner and grants access to
other pilot accounts from **Investigation → Case access**. Approvers also need
case membership. Existing pilot cases created before membership was introduced
need a client-approved ownership migration. Until then they remain inaccessible.
Use a separate data folder for each authorized cohort. For shared or networked
deployment, integrate the client's identity provider and access policy before
using real records.

## Configure access

Set these environment variables before running `python -m spandan`.

| Setting | Value |
|---|---|
| `SPANDAN_MODE` | `pilot` |
| `SPANDAN_DATA_DIR` | New, access-controlled pilot data directory |
| `SPANDAN_KB_DIR` | Validated legal KB directory with a detached review signature |
| `SPANDAN_KB_REVIEW_KEY` | Path to the trusted review public key in PEM format |
| `SPANDAN_PILOT_ACCOUNTS` | Path to the pilot accounts JSON file |

The accounts file maps individual IDs to objects with `role` and `sha256`.
The roles are `officer` and `approver`. Generate a separate high-entropy random
secret for each person and store the lowercase SHA-256 digest of the exact
UTF-8 secret. Browser sign-in uses HTTP Basic on the loopback interface. The
approver role can approve and record registration. Review and approval
records take the officer identity from the authenticated request.

## Prepare a reviewed KB

1. Build and validate the release. Have the legal reviewer verify each
   provision, locator, checklist, schedule, template and drafting rule for
   the intended pilot scope. Rule rows used by the pilot must carry approved
   status, reviewer identity and approval timestamp.
2. The authorized reviewer sets `status` to `approved` and `reviewed_by` to
   their identity in `RELEASE.json`. Sign its exact bytes with the review
   private key using OpenSSL. Keep the private key off the workstation.

   ```sh
   openssl dgst -sha256 -sign review-private.pem -out RELEASE.sig RELEASE.json
   ```

3. Deploy the manifest, signature and checked KB together. Editing or
   rebuilding the release requires review and a new signature.

## Review an incident

In **Sections and FIR**, select a direct anchor event and the cleared claims
that concern the same incident. Include the anchor claim and record why the
other claims belong to it. The pilot checks the selected claims for support
and contradiction. It accepts reported element support. Inference and manual
section additions remain outside the pilot approval path. Analysis accepts up
to 24 explicitly selected claims. Escalated or unresolved records block
approval, and changes to the graph or reviewed KB require fresh analysis.

An approver reviews the incident links, section evidence and required fields
before authorizing the specific draft. The saved approval binds the draft ID
and digest. Registration stores the frozen draft with its incident, section
review and source evidence.

Use fictional data until the client completes live-model evaluation, legal
review of the pilot KB, and workstation and data-governance approval.
