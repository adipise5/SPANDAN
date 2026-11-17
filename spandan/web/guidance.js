'use strict';

const guidanceText = (value) => safe(typeof value === 'string' ? value : JSON.stringify(value));
const guidanceList = (items) => '<ul>' + items.map(item => '<li>' + item + '</li>').join('') + '</ul>';
const citations = (row) => (row.sources || []).map(source =>
  safe(source.source_id + ' · ' + source.locator)).join(' / ');
const officerInput = '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>';

function guidanceForm(base, action, title, fields) {
  const principal = current.data?.principal;
  return '<form data-form="guidance" data-action="' + action + '" data-url="' + base + '/' + action + '">' +
    (principal ? '<input type="hidden" name="officer" value="' + safe(principal.id) + '">' : officerInput) +
    fields + '<p class="form-error" role="alert" hidden></p>' +
    '<button class="button" type="submit">' + title + '</button></form>';
}

function guidanceView(data, id) {
  const base = '/api/cases/' + safe(id) + '/guidance';
  const run = data.analysis;
  const pilot = data.mode === 'pilot';
  const approver = !pilot || ['approver', 'legal'].includes(data.principal?.role);
  const officer = data.principal?.role !== 'legal';
  const draft = data.registration?.frozen_draft || data.draft;
  const freshRun = run?.graph_version === data.graph_version;
  const currentDraft = freshRun && draft?.run_id === run?.id && draft?.review_id === data.review?.id;
  const approved = currentDraft && data.approval?.draft_id === draft?.id;
  let output = '<div class="heading"><h1>Sections and FIR</h1><span class="status">' +
    (pilot ? 'Pilot · ' + safe(data.principal.id) : 'Demo') + '</span></div>';
  const card = (title, html) => '<section class="card"><div class="card-title"><h2>' + title +
    '</h2></div><div class="card-body">' + html + '</div></section>';
  if (!data.kb_configured) {
    return output + nextAction('Section checks are unavailable',
      'No legal knowledge base is loaded. Restart SPANDAN with SPANDAN_KB_DIR=kb (the default when started with python -m spandan).');
  }
  output += data.registration ? nextAction('Continue the investigation', 'The registered FIR is saved.',
    caseAction('investigation', id, 'Open investigation')) :
    currentDraft ? nextAction(draft.missing.length ? 'Complete the missing FIR details' :
      approved ? 'Record FIR registration' : 'Review the draft for approval',
      draft.missing.length ? draft.missing.length + ' items still need attention.' :
        approved ? 'Enter the official FIR number and registration time below.' : 'Check the draft against the case records below.') :
    nextAction(freshRun ? 'Review the suggested sections' : 'Check which sections may apply',
      freshRun ? 'Use the evidence beside each suggestion when making your decision.' : 'Confirm the incident details and run the check.');
  output += '<div class="graph-stack">';
  const incident = pilot ? '<label class="field">Anchor event<select name="anchor_event" required>' +
    '<option value="">Select a direct observation</option>' + data.incident_events.map(e =>
      '<option value="' + safe(e.id) + '">' + safe(e.description) + '</option>').join('') + '</select></label>' +
    '<fieldset><legend>Cleared claims for this incident (include the anchor claim)</legend>' +
    data.incident_claims.map(c => '<label><input type="checkbox" name="incident_claims" value="' + safe(c.id) +
      '"> ' + safe(c.quote) + '</label><br>').join('') + '</fieldset>' +
    '<label class="field">Why do these claims concern the same incident?' +
    '<textarea name="incident_reason" maxlength="2000" required></textarea></label>' : '';
  const analysisForm = card(data.registration ? 'Review new evidence' : 'Check applicable sections',
    guidanceForm(base, 'analyze', 'Check sections', '<div class="field-grid">' +
      '<label class="field">Confirmed offence date, if known<input type="date" name="offence_date" value="' +
      safe(run?.law_gate?.date_basis === 'officer_confirmed' ? run.law_gate.offence_date : '') + '"></label>' +
      '<label class="field">Station jurisdiction<select name="jurisdiction"><option value="unknown">Unconfirmed</option>' +
      '<option value="inside">Inside</option><option value="outside">Outside</option></select></label></div>' +
      '<details class="fold"><summary>Check specific sections</summary><label class="field">BNS sections, separated by commas' +
      '<input name="exact_sections"></label></details>' + incident));
  if (officer) output += freshRun || data.registration ?
    '<details class="fold"><summary>Run section checks again</summary>' + analysisForm + '</details>' : analysisForm;
  if (run) {
    const gate = run.law_gate;
    const notes = [...(run.questions || []), ...run.special_laws.map(item =>
      'Special law signal: ' + item.rule.law + ' · ' + citations(item.rule))];
    output += '<details class="fold"' + (gate.status !== 'in_scope' || notes.length ? ' open' : '') +
      '><summary>Questions and legal checks</summary>' + card('Applicability and questions',
      (!freshRun ? '<p class="notice">Case evidence has changed. Check sections again before reviewing.</p>' : '') +
      '<p>' + safe(gate.reason || gate.question || gate.offence_date) + ' · ' + safe(run.kb_version) + '</p>' +
      (run.incident ? '<p>Incident linkage recorded by ' + safe(run.incident.officer) + ' · ' + safe(run.incident.reason) + '</p>' : '') +
      (notes.length ? guidanceList(notes.map(safe)) : '') +
      guidanceList(run.routes.map(route => safe(route.type.replaceAll('_', ' ')) +
        (route.rules.length ? ' · ' + route.rules.map(citations).join(' / ') : ' · approved guidance unavailable')))) + '</details>';
    const findings = run.findings.map(f => {
      const schedule = f.schedule;
      const details = schedule ? [
        schedule.punishment, schedule.cognizable ? 'Cognizable' : 'Non-cognizable',
        schedule.bailable ? 'Bailable' : 'Non-bailable',
        'Compoundable: ' + schedule.compoundable, 'Court: ' + schedule.triable_by,
      ].map(safe).join(' · ') + ' · ' + citations(schedule) : '';
      return '<details class="fold"><summary>' + safe(f.provision.id + ' · ' + f.provision.title + ' · ' +
        f.outcome.replaceAll('_', ' ')) + '</summary><p>' + safe(f.reason) + '</p><p>' + details + '</p><p>' +
        (f.tier === 'A' ? 'Expert-approved checklist' : 'Checklist not yet expert-reviewed') + '</p>' +
        guidanceList(f.elements.map(element => safe(element.status + ' · ' + element.rule.element) +
          ' · ' + citations(element.rule) + guidanceList((element.evidence || []).map(ref =>
            '<a href="' + passageUrl(ref.document_id, ref.passage_id) + '">' +
            safe(ref.claim_id + ' · ' + ref.quote) + '</a>')))) +
        guidanceList(f.neighbours.map(row => safe(row.distinguishing_facts + ' ' + row.question_to_distinguish) +
          ' · ' + citations(row))) +
        guidanceList(f.exceptions.map(item => safe(item.rule.exception + ' · ' + item.assessment.status) +
          ' · ' + citations(item.rule))) + '</details>';
    }).join('');
    output += card('Section findings', findings || '<p>No candidate findings.</p>');
    const legalNotes = data.legal_reviews || [];
    if (!officer || legalNotes.length) {
      output += card('Legal review notes', legalNotes.map(row => '<p>' +
        safe(row.reviewer + ' · ' + row.kind.replaceAll('_', ' ') + ' · ' + row.detail) +
        '</p>').join('') + (officer ? '' : guidanceForm(base, 'expert-audit', 'Record legal issue',
        '<input type="hidden" name="run_id" value="' + safe(run.id) + '">' +
        '<label class="field">Issue<select name="kind"><option value="wrong_section">Wrong section</option>' +
        '<option value="missed_section">Missed section</option><option value="wrong_element">Wrong element</option>' +
        '<option value="wrong_classification">Wrong classification</option></select></label>' +
        '<label class="field">Review note<textarea name="detail" maxlength="2000" required></textarea></label>')));
    }
    if (run.similar_cases.length) {
      output += '<details class="fold"><summary>Similar past cases</summary>' + run.similar_cases.map(row => '<details class="fold"><summary>' +
        safe(row.case_id + ' · ' + row.outcome) + '</summary><p>Past practice, not a legal ruling.</p><p>' +
        safe(row.summary) + '</p><p>' + safe([...row.old_sections, ...row.mapped_sections].join(', ')) + '</p>' +
        (pilot ? '' : row.documents.map((_, i) => '<a href="' + base + '/examples/' + encodeURIComponent(row.case_id) +
          '/' + i + '">Download example ' + (i + 1) + '</a> ').join('')) + '</details>').join('') + '</details>';
    }
    if (officer && freshRun && gate.status === 'in_scope' && !data.registration) {
      const selected = data.review?.accepted || [];
      const decisions = run.findings.map(f => {
        const key = safe(f.provision.id);
        const allowed = ['possible', 'possible_with_inference'].includes(f.outcome);
        return '<div class="field-grid"><label class="field">' + key +
          (allowed ? '<input type="checkbox" name="accepted" value="' + key + '"' +
            (selected.includes(f.provision.id) ? ' checked' : '') + '>' : '') +
          '</label><label class="field">Rejection reason, if rejected<input name="reject:' + key +
          '" maxlength="1500"></label></div>';
      }).join('');
      const officerFields = (run.fir_fields || []).filter(row =>
        !['approved_sections', 'offence_date', 'received_at', 'narrative'].includes(row.filled_from));
      const templateNote = run.template_approved === false
        ? '<p class="subtle"><strong>Draft template.</strong> The FIR fields and drafting rules in this knowledge base ' +
          'have not been legally approved. Use the draft for review and practice only.</p>' : '';
      output += card('Officer review and FIR fields', templateNote + guidanceForm(base, 'draft', 'Save review and prepare draft',
        '<input type="hidden" name="run_id" value="' + safe(run.id) + '">' + decisions +
        (pilot ? '' : '<div class="field-grid"><label class="field">Add a KB section<input name="added_section"></label>' +
        '<label class="field">Reason for addition<input name="added_reason" maxlength="1500"></label></div>') +
        officerFields.map(row => '<label class="field">' + safe(row.field) +
          '<input name="field:' + safe(row.id) + '" maxlength="2000" value="' +
          safe(draft?.fields.find(f => f.rule.id === row.id)?.value || '') + '"></label>').join('')));
    }
  }
  if (draft && (currentDraft || data.registration)) {
    const narrative = guidanceList(draft.narrative.map(row => safe(row.text) +
      ' <small>' + safe(row.claim_ids.join(', ') + (row.order_known ? '' : ' · sequence unconfirmed')) + '</small>'));
    const values = guidanceList(draft.fields.filter(row => row.basis !== 'narrative').map(row =>
      safe(row.rule.field) + ' · ' + (row.value ? guidanceText(row.value) : 'Officer input needed')));
    const version = '<input type="hidden" name="draft_id" value="' + safe(draft.id) + '">';
    let actions = '';
    if (officer && (data.registration || approved)) {
      actions += '<p><a class="button secondary" href="' + base + '/export" download="spandan-fir.json">Download approved record</a></p>';
    }
    if (currentDraft && !data.registration && !draft.missing.length) {
      if (approved && officer) actions += guidanceForm(base, 'register', 'Record registration',
        version + '<label class="field">FIR number<input name="fir_number" maxlength="100" required></label>' +
        '<label class="field">Registration time (local)<input name="registered_at" type="datetime-local" required></label>');
      if (!approved && approver) actions += guidanceForm(base, 'approve', 'Approve this draft', version);
    }
    output += card(data.registration ? 'Registered FIR · ' + safe(data.registration.fir_number) : 'FIR working draft',
      values + narrative + guidanceList(draft.missing.map(safe)) + actions);
  }
  if (data.registration && officer) {
    output += card('Registration feedback', guidanceForm(base, 'registration-feedback', 'Save note',
      '<label class="field">Type<select name="kind"><option value="read_back_confirmed">Read-back confirmed</option>' +
      '<option value="read_back_objection">Read-back objection</option><option value="discrepancy">Discrepancy</option>' +
      '<option value="section_alteration_note">Section alteration note</option></select></label>' +
      '<label class="field">Note<textarea name="detail" maxlength="2000" required></textarea></label>'));
  }
  return output + '</div>';
}

async function submitGuidance(form, data) {
  const action = form.dataset.action;
  const body = {officer: data.get('officer')};
  if (action === 'analyze') {
    body.offence_date = data.get('offence_date') || null;
    body.jurisdiction = data.get('jurisdiction');
    body.exact_sections = data.get('exact_sections').split(',').map(s => s.trim()).filter(Boolean);
    if (data.has('anchor_event')) {
      body.anchor_event = data.get('anchor_event');
      body.incident_claims = data.getAll('incident_claims');
      body.incident_reason = data.get('incident_reason');
    }
  } else if (action === 'draft') {
    body.run_id = data.get('run_id');
    body.accepted = data.getAll('accepted');
    const added = data.get('added_section')?.trim();
    body.added = added ? {[added]: data.get('added_reason')} : {};
    body.rejected = Object.fromEntries([...data].filter(([key, value]) => key.startsWith('reject:') && value.trim())
      .map(([key, value]) => [key.slice(7), value]));
    body.fields = Object.fromEntries([...data].filter(([key]) => key.startsWith('field:'))
      .map(([key, value]) => [key.slice(6), value]));
  } else if (action === 'expert-audit') {
    body.reviewer = body.officer;
    delete body.officer;
    body.run_id = data.get('run_id');
    body.kind = data.get('kind');
    body.detail = data.get('detail');
  } else if (action === 'registration-feedback') {
    body.kind = data.get('kind');
    body.detail = data.get('detail');
  } else {
    body.draft_id = data.get('draft_id');
    if (action === 'register') {
      body.fir_number = data.get('fir_number');
      body.registered_at = new Date(data.get('registered_at')).toISOString();
    }
  }
  return request(form.dataset.url,
    {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
}
