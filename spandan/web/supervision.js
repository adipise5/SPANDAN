'use strict';

const reviewStates = {submitted: 'Awaiting review', returned: 'Returned for correction', recommended: 'Recommended for approval'};
const courtLabels = {
  filing_recorded: 'External filing recorded', court_observation: 'Court observation',
  deficiency_notice: 'Deficiency notice', further_investigation: 'Further investigation',
};

function supervisionForm(path, action, button, fields) {
  return investigationForm(path, action, button, fields).replace('data-form="investigation"', 'data-form="supervision"');
}

function supervisionPreview(draft, caseId) {
  const preview = draft.preview;
  const sources = new Map(draft.sources.map(c => [c.id, c]));
  const claim = id => {
    const source = sources.get(id);
    return source ? '<a href="#case/' + safe(source.document_id) + '/' + safe(source.passage_id) + '">' +
      safe(source.quote) + '</a>' : safe(id);
  };
  return '<details class="fold"><summary>Read submitted content</summary><p>' +
    safe(preview.disposition.replaceAll('_', ' ') + ' · ' + preview.conclusion) + '</p>' +
    guidanceList(draft.template_fields.map(field => safe(field.label + ' · ' + (preview.fields[field.id] || '—')))) +
    preview.elements.map(item => '<details class="fold"><summary>' +
      safe(item.subject + ' · ' + item.section + ' · ' + item.element + ' · ' + item.status) + '</summary>' +
      '<p>' + safe(item.note) + '</p><p>Supporting material</p>' + guidanceList(item.supporting.map(claim)) +
      '<p>Contrary material</p>' + guidanceList(item.contrary.map(claim)) +
      '<p>' + safe('Exhibits · ' + item.exhibits.join(', ')) + '</p></details>').join('') +
    '<h3>Changed dependencies since registration</h3>' + changedDependencyList(draft.changed_dependencies) +
    '<h3>Annexures</h3>' + guidanceList(draft.annexures.map(item => '<a href="/api/cases/' +
      safe(caseId) + '/investigation/evidence/' + safe(item.id) + '">' + safe(item.filename) + '</a> · ' +
      safe(item.sha256))) + '</details>';
}

function supervisionView(data, id) {
  const base = '/api/cases/' + id + '/supervision';
  const draft = data.draft, review = data.review;
  const report = '#chargesheet/' + safe(id);
  const heading = '<div class="heading"><h1>Review and court</h1></div>';
  const card = (title, body) => '<section class="card"><div class="card-title"><h2>' + title +
    '</h2></div><div class="card-body">' + body + '</div></section>';
  const isApproved = data.approvals.some(item => item.draft_id === draft?.id);
  const canSubmit = !isApproved && draft?.current && draft.ready && !review &&
    (data.mode === 'demo' || data.principal === draft.officer);
  const reviewers = data.reviewers.filter(account => account !== draft?.officer);
  const hidden = (name, value) => '<input type="hidden" name="' + name + '" value="' + safe(value) + '">';
  const notes = (label, limit = 2000) => '<label class="field">' + label +
    '<textarea name="note" maxlength="' + limit + '" required></textarea></label>';
  // v3: say why a saved report cannot be sent for review yet, and where to fix it.
  let reviewBody = draft ? '<p>' + safe('Saved report by ' + draft.officer + ' · version ' + draft.id.slice(0, 8)) + '</p>' +
    (!draft.current ? '<p class="notice">The case has changed since this version was saved. Save the report again in ' +
      '<a href="' + report + '">Chargesheet</a>.</p>' : '') +
    (draft.current && !draft.ready && !isApproved ? '<p class="notice">Not ready for review yet. Resolve the readiness checks in ' +
      '<a href="' + report + '">Chargesheet</a>, save a new version, then request review here.</p>' : '') +
    supervisionPreview(draft, id) : '<p>Save a report draft to start review.</p>';
  if (review) reviewBody += '<p><strong>' + safe(reviewStates[review.state]) + '</strong> · ' +
    safe(review.reviewer) + '</p><p>' + safe(review.note) + '</p>';
  if (canSubmit) {
    reviewBody += data.mode === 'pilot' && !reviewers.length ?
      '<p class="notice">The case owner can grant a second approver access in Investigation.</p>' :
      supervisionForm(base + '/submit', 'submit', 'Request review', hidden('draft_id', draft.id) +
        (data.mode === 'pilot' ? '<label class="field">Reviewer<select name="reviewer" required>' +
          reportOptions(reviewers.map(account => [account, account]), []) + '</select></label>' : '') +
        notes('Review request'));
  }
  if (draft?.current && review?.state === 'submitted' && data.can_review &&
      (data.mode === 'demo' || data.principal === review.reviewer)) {
    reviewBody += supervisionForm(base + '/decision', 'decision', 'Record decision', hidden('draft_id', draft.id) +
      hidden('review_id', review.id) + '<label class="field">Decision<select name="outcome">' +
      '<option value="return_for_correction">Return for correction</option>' +
      '<option value="recommend_approval">Recommend approval</option></select></label>' + notes('Observations'));
  }
  if (review?.state === 'recommended' && !isApproved) {
    reviewBody += '<p><a href="' + report + '">Open report approval</a></p>';
  }
  if (data.review_history.length) reviewBody += '<details class="fold"><summary>Review history</summary>' +
    guidanceList(data.review_history.map(item => safe(reviewStates[item.state] + ' · ' + item.officer +
      ' · ' + timestamp(item.created_at) + ' · ' + item.note))) + '</details>';
  const approvals = data.approvals.map(item => [item.id, item.kind + ' · ' + timestamp(item.created_at)]);
  const filings = data.court_events.filter(e => e.kind === 'filing_recorded');
  const available = approvals.filter(([key]) => !filings.some(e => e.approval_id === key));
  const eventFields = '<label class="field">Event time (local)<input type="datetime-local" name="occurred_at" required></label>' +
    '<label class="field">Official reference<input name="reference" maxlength="180" required></label>' +
    notes('Notes from the official record', 4000);
  let courtBody = approvals.length ? guidanceList(approvals.map(([approval, title]) =>
    '<a href="/api/cases/' + safe(id) + '/chargesheet/export/' + safe(approval) + '">' +
    safe(title + ' · approved snapshot') + '</a>')) : '<p>Approve a report before recording a filing.</p>';
  if (data.can_review && available.length) {
    courtBody += '<details class="fold"><summary>Record a filing made through the official process</summary>' +
      supervisionForm(base + '/court-events', 'filing', 'Record filing',
        '<label class="field">Approved report<select name="approval_id">' + reportOptions(available, []) +
        '</select></label>' + eventFields) + '</details>';
  }
  if (data.can_review && filings.length) {
    courtBody += '<details class="fold"><summary>Record court follow-up</summary>' +
      supervisionForm(base + '/court-events', 'follow_up', 'Record follow-up',
        '<label class="field">Filing<select name="filing_id">' +
        reportOptions(filings.map(e => [e.id, e.reference]), []) + '</select></label>' +
        '<label class="field">Event<select name="kind">' + reportOptions(Object.entries(courtLabels).slice(1), []) +
        '</select></label><label class="field">Authority reference for further investigation<input name="authority_reference" maxlength="180"></label>' +
        eventFields) + '</details>';
  }
  if (data.court_events.length) {
    courtBody += '<h3>Court history</h3>' + guidanceList(data.court_events.map(item =>
      '<strong>' + safe(courtLabels[item.kind] + ' · ' + item.reference) + '</strong><p>' +
      safe(timestamp(item.occurred_at) + ' · ' + item.officer + ' · ' + item.note) + '</p>' +
      (item.authority_reference ? '<p>Authority · ' + safe(item.authority_reference) + '</p>' : '')));
  }
  return heading + '<div class="graph-stack">' + card('Report review', reviewBody) +
    card('Approved reports and court follow-up', courtBody) + '</div>';
}

function submitSupervision(form, data) {
  const action = form.dataset.action;
  const body = Object.fromEntries(data);
  if (action === 'filing' || action === 'follow_up') {
    body.occurred_at = new Date(body.occurred_at).toISOString();
    if (action === 'filing') body.kind = 'filing_recorded';
    else body.approval_id = current.data.court_events.find(item => item.id === body.filing_id).approval_id;
  }
  return request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)});
}
