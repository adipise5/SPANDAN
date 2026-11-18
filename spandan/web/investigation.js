'use strict';

const evidenceKinds = ['document', 'photo', 'video', 'audio', 'other'];
const investigationLabels = {
  in_progress: 'In progress', blocked: 'Blocked', submitted: 'Awaiting approval',
  complete: 'Complete', reopened: 'Reopened', needs_confirmation: 'Confirm applicability',
  does_not_apply: 'Does not apply',
};

function investigationForm(url, action, button, fields) {
  return '<form data-form="investigation" data-url="' + safe(url) + '" data-action="' + action + '">' +
    fields + '<p class="form-error" role="alert" hidden></p>' +
    '<div class="actions"><button class="button" type="submit">' + button + '</button></div></form>';
}

function investigationField(field, value) {
  const key = safe('value:' + field.id);
  const input = field.kind === 'confirmation'
    ? '<select name="' + key + '">' + ['', 'yes', 'no'].map(v =>
      '<option value="' + v + '"' + (v === value ? ' selected' : '') + '>' + (v || 'Select') + '</option>').join('') + '</select>'
    : '<input name="' + key + '" type="' + ({date: 'date', integer: 'number'}[field.kind] || 'text') +
      '" maxlength="4000" value="' + safe(value || '') + '">';
  return '<label class="field">' + safe(field.label + (field.required ? ' (required to submit)' : '')) + input + '</label>';
}

function statementForm(base, planId = '', stepId = '', evidence = []) {
  return '<details class="fold"><summary>Add statement</summary>' +
    investigationForm(base + '/statements', 'statement', 'Send for intake checks',
      '<input type="hidden" name="plan_id" value="' + safe(planId) + '">' +
      '<input type="hidden" name="step_id" value="' + safe(stepId) + '">' +
      '<label class="field">Reporter name or reference<input name="reporter" maxlength="100" required></label>' +
      '<label class="field">Statement document or photo<input type="file" name="file" accept="' + complaintFileTypes + '" required></label>' +
      sourceLanguageControl() + statementDateControl() +
      (evidence.length ? '<label class="field">Related exhibit<select name="evidence_id"><option value="">No exhibit</option>' +
        evidence.map(item => '<option value="' + safe(item.id) + '">' + safe(item.filename) + '</option>').join('') +
        '</select></label>' : '') +
      '<label class="field">What prompted the update?<textarea name="note" maxlength="2000" required></textarea></label>') +
    '</details>';
}

function updateCard(update, base, caseId, evidence = []) {
  const impact = update.impact;
  const status = {pending_verification: 'Checking the statement', needs_claim_review: 'Needs officer review',
    cleared: 'Statement checked', attachment_only: 'Attachment'}[update.source_status] || update.source_status;
  const ready = ['cleared', 'attachment_only'].includes(update.source_status);
  const stale = impact && update.kind === 'statement' && impact.graph_version !== update.current_graph_version;
  const relationship = update.kind === 'statement'
    ? '<label class="field">Relationship to this incident<select name="relationship"><option value="same_incident">Same incident</option>' +
      '<option value="different_incident">Different incident</option></select></label>'
    : '<input type="hidden" name="relationship" value="attachment_only">';
  const form = ready ? investigationForm(base + '/updates/' + update.id + '/impact', 'impact', 'Check what changed',
    relationship + '<label class="field">Review reason<textarea name="reason" maxlength="2000" required></textarea></label>') : '';
  // v3: name the file and task an attachment belongs to, not just "Evidence attachment".
  const file = evidence.find(item => item.id === update.evidence_id);
  const label = update.reporter ? 'Statement of ' + update.reporter : file ? file.filename + ' (' + file.kind + ')' : 'Evidence attachment';
  return '<details class="fold" id="update-' + safe(update.id) + '"><summary>' + safe(label + ' · ' + status) +
    '</summary><p>' + safe(timestamp(update.created_at) + ' · ' + update.officer) + '</p>' +
    (update.note ? '<p>' + safe(update.note) + '</p>' : '') +
    (update.document_id ? '<p><a href="#case/' + safe(update.document_id) + '">Review statement</a> · ' +
      '<a href="#graph/' + safe(caseId) + '">Review claims and conflicts</a></p>' : '') +
    (impact ? '<p><strong>' + safe({no_legal_change: 'No change to legal findings', separate_incident: 'Different incident',
      verification_pending: 'Checks incomplete', material_change: 'Legal findings changed',
      evidence_changed: 'New evidence to consider'}[impact.status] || impact.status) + '</strong>' +
      (stale ? ' · Evidence changed since this review' : '') + '</p>' +
      (impact.scope ? '<p class="notice">Checked ' + impact.scope.checked + ' of ' + impact.scope.total +
        ' details: every detail of this statement and the most direct earlier events. ' + impact.scope.left_out.length +
        ' less direct earlier details were not rechecked. This result is advice only: it does not change the FIR ' +
        'findings or the plan. Record how you handled it in the police report.</p>' : '') +
      guidanceList(impact.section_changes.map(change => safe(change.section + ' · ' + (change.before || 'not assessed') +
        ' → ' + (change.after || 'not assessed')) + guidanceList([
        ...change.elements.map(element => safe(element.id + ' · ' + (element.before || 'not assessed') +
          ' → ' + (element.after || 'not assessed'))),
        ...(change.schedule_changes || []).map(item => safe(item.field.replaceAll('_', ' ') +
          ' · ' + (item.before ?? 'unavailable') + ' → ' + (item.after ?? 'unavailable'))),
        ...(change.exception_changes || []).map(item => safe('Exception ' + item.id +
          ' · ' + (item.before || 'not raised') + ' → ' + (item.after || 'not raised')))
      ]))) +
      guidanceList([...impact.affected_steps, ...impact.suggested_steps].map(step => safe(step.label + ' · ' + step.reason))) +
      (impact.action === 'revise_fir_draft' ? '<p><a href="#guidance/' + safe(caseId) + '">Review findings and prepare a revised draft</a></p>' : '') : '') +
    form + '</details>';
}

function evidenceCard(item, base) {
  const latest = item.custody.at(-1);
  return '<details class="fold"><summary>' + safe(item.filename + ' · ' + item.kind) + '</summary>' +
    '<p>Acquired ' + safe(timestamp(item.acquired_at)) + ' · ' + safe(item.source) + '</p>' +
    '<p class="evidence-hash">SHA-256 ' + safe(item.sha256) + '</p>' +
    '<p><a href="' + base + '/evidence/' + safe(item.id) + '">Download original</a></p>' +
    '<h4>Custody history</h4>' + guidanceList(item.custody.map(event => safe(
      timestamp(event.created_at) + ' · ' + event.action + ' · ' + event.actor + ' → ' + event.holder + ' · ' + event.note))) +
    investigationForm(base + '/evidence/' + item.id + '/custody', 'custody', 'Record transfer',
      '<input type="hidden" name="expected_custody_id" value="' + latest.id + '">' +
      '<label class="field">New holder ID<input name="holder" maxlength="120" required></label>' +
      '<label class="field">Transfer note<textarea name="note" maxlength="2000" required></textarea></label>') +
    '</details>';
}

const taskOrigins = {kb_task: 'KB procedure task', element_gap: 'Evidence gap from the section checklist',
  lead: 'Discretionary lead'};
const taskDraftStatus = {approved: 'Approved rule', draft: 'Draft rule, not legally approved',
  ready_for_review: 'Rule awaiting legal review', discretionary: 'Discretionary, no legal source'};

// Why a task is on the plan: where it came from, what triggered it, who stands behind it and whether that source is
// approved. Plans saved before these fields existed are filled in from the step's rule by the server.
function taskProvenance(step) {
  const trigger = step.trigger || {}, authority = step.source_authority || {}, from = step.provenance || {};
  const origin = from.fact ? '<a href="' + passageUrl(from.document_id, from.passage_id) + '">' +
    safe(from.fact.source) + '</a>' : from.section ? safe(from.section + ' · element ' + from.element) :
    from.rule_id ? safe('KB rule ' + from.rule_id) : '';
  return guidanceList([
    safe('Origin · ' + (taskOrigins[step.origin] || step.origin || 'unknown')) + (origin ? ' · ' + origin : ''),
    safe('Trigger · ' + (trigger.description || trigger.type || 'not recorded') +
      (trigger.conditional_on ? ' · conditional: applies only if an arrest or arrest ground is recorded' : '')),
    safe('Authority · ' + (authority.sources?.length ? authority.sources.join(' / ') : 'no legal source') +
      (authority.tier ? ' (tier ' + authority.tier + ')' : '')),
    safe('Status · ' + (taskDraftStatus[step.draft_status] || step.draft_status || 'unknown')),
  ]);
}

function investigationStep(step, data, base) {
  const rule = step.rule;
  const spec = rule.investigation;
  const updates = data.history[step.id] || [];
  const latest = updates.at(-1);
  const state = latest?.status;
  const path = base + '/plans/' + data.plan.id + '/steps/' + step.id;
  const waiting = step.dependencies.filter(id => data.history[id]?.at(-1)?.status !== 'complete');
  const applicable = step.applicability === 'applies';
  const status = !applicable ? investigationLabels[step.applicability] :
    state === 'complete' ? 'Complete' : state === 'submitted' ? 'Awaiting approval' :
      waiting.length ? 'Waiting on prerequisite' : (investigationLabels[state] || 'Ready');
  const overdue = applicable && step.due && state !== 'complete' && Date.parse(step.due) < Date.now();
  const files = data.evidence.filter(item => item.step_id === step.id);
  const actions = state === 'complete' ? (data.can_complete ? ['reopened'] : []) :
    ['in_progress', 'blocked', 'submitted', ...(data.can_complete ? ['complete'] : [])];
  const form = applicable && actions.length ? investigationForm(path, 'step', 'Save step',
    '<input type="hidden" name="revision" value="' + safe(latest?.id || '') + '">' +
    spec.fields.map(field => investigationField(field, latest?.values[field.id])).join('') +
    (data.access.length ? '<label class="field">Assigned officer<select name="assignee">' +
      '<option value="">Keep current assignment</option>' + data.access.map(entry =>
        '<option value="' + safe(entry.principal) + '"' + (entry.principal === latest?.assignee ? ' selected' : '') +
        '>' + safe(entry.principal) + '</option>').join('') + '</select></label>' : '') +
    '<label class="field">Status<select name="status">' + actions.map(action =>
      '<option value="' + action + '">' + investigationLabels[action] + '</option>').join('') + '</select></label>' +
    '<label class="field">Officer notes<textarea name="note" maxlength="2000"></textarea></label>' +
    '<label><input type="checkbox" name="proof_confirmed"> I checked the completion criteria</label>') : '';
  const upload = applicable && !['complete', 'submitted'].includes(state) ? investigationForm(path + '/evidence', 'upload', 'Attach evidence',
    '<label class="field">Original file (up to 10 MB)<input type="file" name="file" required></label>' +
    '<label class="field">Evidence type<select name="kind">' + evidenceKinds.map(kind =>
      '<option value="' + kind + '">' + kind + '</option>').join('') + '</select></label>' +
    '<label class="field">Acquired at (local time)<input type="datetime-local" name="acquired_at" required></label>' +
    '<label class="field">Acquisition source<input name="source" maxlength="1000" required></label>') : '';
  const confirm = !applicable && step.applicability === 'needs_confirmation' && data.can_complete ?
    investigationForm(path + '/applicability', 'applicability', 'Record applicability',
      '<label class="field">Decision<select name="applies"><option value="no">Does not apply</option>' +
      (step.dependency_error ? '' : '<option value="yes">Applies</option>') + '</select></label>' +
      '<label class="field">Reason and supporting reference<textarea name="note" maxlength="2000" required></textarea></label>') : '';
  return '<details class="fold investigation-step" data-step="' + safe(step.id) + '"' +
    (current.openInvestigationStep === step.id ? ' open' : '') + '><summary><strong>' + safe(rule.step) + '</strong> ' +
    '<span class="status">' + safe(status + (overdue ? ' · Overdue' : '')) + '</span><small>' +
    safe((taskOrigins[step.origin] || step.category) + (step.draft_status === 'draft' ? ' · draft rule' : '') +
      (step.due ? ' · Due ' + timestamp(step.due) : '')) + '</small></summary>' +
    '<div class="card-body graph-stack"><div><p>' + safe(spec.instructions) + '</p><p>' + safe(step.reason) +
    '</p><h4>Why this task</h4>' + taskProvenance(step) +
    '<p>' + citations(rule) + (rule.responsible_rank ? ' · ' + safe(rule.responsible_rank) : '') + '</p>' +
    (rule.deadline ? '<p>Deadline guidance · ' + safe(rule.deadline) + '</p>' : '') +
    (latest?.assignee ? '<p>Assigned to ' + safe(latest.assignee) + '</p>' : '') +
    (waiting.length ? '<p>Waiting on ' + safe(waiting.map(id =>
      data.plan.steps.find(item => item.id === id)?.rule.step || 'unavailable prerequisite').join(', ')) + '</p>' : '') +
    '<h4>Completion criteria</h4>' + guidanceList(rule.proof_of_completion.map(safe)) +
    (spec.attachment_kinds.length ? '<p>Required attachments · ' + safe(spec.attachment_kinds.join(', ')) + '</p>' : '') +
    '</div>' + confirm + (form ? '<details class="fold"><summary>Record work</summary>' + form + '</details>' : '') +
    '<details class="fold"><summary>Evidence (' + files.length + ')</summary>' +
    (files.length ? files.map(item => evidenceCard(item, base)).join('') : '<p>No evidence attached.</p>') +
    upload + '</details>' + statementForm(base, data.plan.id, step.id, files) +
    (updates.length ? '<details class="fold"><summary>Step history</summary>' +
    guidanceList(updates.map(update => safe(timestamp(update.created_at) + ' · ' + update.officer +
      ' · ' + investigationLabels[update.status] + (update.note ? ' · ' + update.note : '')))) + '</details>' : '') +
    '</div></details>';
}

function investigationView(data, id) {
  const base = '/api/cases/' + safe(id) + '/investigation';
  const share = data.can_share ? '<details class="fold"><summary>Case access</summary>' +
    guidanceList(data.access.map(entry => safe(entry.principal + ' · ' + entry.role))) +
    investigationForm(base + '/access', 'access', 'Save access change',
      '<label class="field">Pilot account ID<input name="principal" maxlength="100" required></label>' +
      '<label class="field">Action<select name="change"><option value="grant">Grant access</option>' +
      '<option value="revoke">Revoke access</option></select></label>') + '</details>' : '';
  const finished = step => data.history[step.id]?.at(-1)?.status === 'complete' ||
    step.applicability === 'does_not_apply';
  const overdue = step => step.applicability === 'applies' && step.due && Date.parse(step.due) < Date.now();
  const notLead = step => step.origin !== 'lead' && !step.discretionary;
  const unfinished = (data.plan?.steps || []).filter(step => !finished(step)).sort((a, b) => Number(Boolean(overdue(b))) - Number(Boolean(overdue(a))));
  const open = unfinished.filter(notLead);
  const leads = unfinished.filter(step => !notLead(step));
  const closed = (data.plan?.steps || []).filter(finished);
  const required = open.some(step => step.rule.mandatory);
  const list = steps => '<ol class="investigation-timeline">' +
    steps.map(step => '<li>' + investigationStep(step, data, base) + '</li>').join('') + '</ol>';
  const planNotes = (data.legacy_plan ? '<p class="notice">This plan was saved by an earlier version. Its tasks are shown ' +
    'with the origin, trigger and authority read from their rules, and arrest tasks nobody has worked on now wait for ' +
    'confirmation that they apply.</p>' : '') +
    (data.registration_source === 'imported_registered_fir' ? '<p class="notice">The FIR was imported already registered and ' +
      'confirmed against the section review; it was not registered again here.' +
      (data.registration_discrepancies?.length ? ' Differences from the form: ' + safe(data.registration_discrepancies.map(item =>
        (item.section || item.detail || item.kind).toString().replaceAll('_', ' ')).join('; ')) : '') + '</p>' : '');
  const timeline = data.plan ? planNotes + '<section aria-label="Open investigation tasks"><h2>Open tasks (' + open.length + ')</h2>' +
    (open.length ? list(open) : '<p>No open tasks in this plan.</p>') + '</section>' +
    (leads.length ? '<details class="fold"><summary>Discretionary leads (' + leads.length + ')</summary>' +
      '<p class="hint">Suggested from accepted evidence. The law does not require them; confirm the ones you will pursue.</p>' +
      list(leads) + '</details>' : '') +
    (closed.length ? '<details class="fold"><summary>Completed or not applicable (' + closed.length + ')</summary>' +
      list(closed) + '</details>' : '') :
    data.registration ? investigationForm(base + '/plan', 'plan', 'Create investigation plan',
      '<label class="field">Jurisdiction code, if confirmed<input name="jurisdiction" maxlength="120"></label>') :
      '<p class="notice">Record FIR registration before starting the investigation plan.</p>';
  const updates = data.updates || [];
  const pendingUpdates = updates.filter(item => !item.impact || item.impact.status === 'verification_pending' ||
    (item.kind === 'statement' && item.impact.graph_version !== item.current_graph_version));
  const reviewed = updates.filter(item => !pendingUpdates.includes(item));
  return '<div class="heading">' +
    '<div><h1>Investigation</h1>' + (data.registration ? '<p>FIR ' + safe(data.registration) +
    (data.plan ? ' · KB ' + safe(data.plan.kb_version) : '') + '</p>' : '') + '</div>' +
    '</div>' + nextAction(!data.registration ? 'Record the FIR first' : !data.plan ? 'Start the investigation plan' :
      required ? 'Work through the open tasks' : pendingUpdates.length ? 'Review new statements and evidence' :
        'Check readiness for the final report',
    data.plan ? open.length + ' open tasks · ' + pendingUpdates.length + ' updates to review' : '',
    !data.registration ? caseAction('guidance', id, 'Open FIR') :
      data.plan && !required && !pendingUpdates.length ? caseAction('chargesheet', id, 'Open final report') : '') +
    timeline + '<section class="card"><div class="card-title"><h2>New statements and evidence</h2></div><div class="card-body">' +
    statementForm(base) + (pendingUpdates.length ? pendingUpdates.map(update => updateCard(update, base, id, data.evidence || [])).join('') :
      '<p>No updates awaiting review.</p>') +
    (reviewed.length ? '<details class="fold"><summary>Reviewed updates (' + reviewed.length + ')</summary>' +
      reviewed.map(update => updateCard(update, base, id, data.evidence || [])).join('') + '</details>' : '') +
    '</div></section>' + share;
}

async function submitInvestigation(form, data) {
  current.openInvestigationStep = form.closest('[data-step]')?.dataset.step;
  const action = form.dataset.action;
  let body;
  if (action === 'upload' || action === 'statement') {
    if (action === 'upload') data.set('acquired_at', new Date(data.get('acquired_at')).toISOString());
    return request(form.dataset.url, {method: 'POST', body: data});
  }
  if (action === 'impact') {
    body = {relationship: data.get('relationship'), reason: data.get('reason')};
    const update = current.data.updates?.find(item => form.dataset.url.endsWith('/' + item.id + '/impact'));
    return runCaseCommand(form, body, update?.current_graph_version);
  } else if (action === 'step') {
    body = {revision: data.get('revision') || null, status: data.get('status'), note: data.get('note'),
      assignee: data.get('assignee') || null,
      proof_confirmed: data.has('proof_confirmed'), values: Object.fromEntries([...data]
        .filter(([key]) => key.startsWith('value:')).map(([key, value]) => [key.slice(6), value]))};
  } else if (action === 'custody') {
    body = {holder: data.get('holder'), note: data.get('note'), expected_custody_id: Number(data.get('expected_custody_id'))};
  } else if (action === 'access') {
    body = {principal: data.get('principal'), action: data.get('change')};
  } else if (action === 'applicability') {
    body = {applies: data.get('applies') === 'yes', note: data.get('note')};
  } else {
    body = {jurisdiction: data.get('jurisdiction').trim() || null};
  }
  return request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
}
