'use strict';

function reportChecks(draft, stale) {
  if (!draft) return '<p>Save a draft to check readiness.</p>';
  return (stale ? '<p class="notice">Case records changed. Review and save a new version.</p>' : '') +
    Object.entries(draft.readiness).map(([key, items]) =>
      '<details class="fold"' + (items.length ? ' open' : '') + '><summary>' +
      safe({investigation: 'Investigation', package: 'Report package', assessment: 'Evidence assessment'}[key] +
        ' · ' + (items.length ? items.length + ' to resolve' : 'Checks complete')) + '</summary>' +
      (items.length ? guidanceList(items.map(safe)) : '') + '</details>').join('');
}

// What the report depends on that changed after registration: section findings, touched tasks, task prerequisites
// that no longer hold, and supplements to the registered FIR. Shared with the supervision view.
function changedDependencyList(changes) {
  if (!changes?.length) return '<p>No changed dependencies recorded.</p>';
  return guidanceList(changes.map(change => {
    if (change.kind === 'section') {
      return safe('After ' + change.update + ' · ' + change.section + ' · ' + (change.before || 'not assessed') +
        ' → ' + (change.after || 'not assessed')) +
        guidanceList([...change.elements, ...change.schedule, ...change.exceptions].map(safe));
    }
    if (change.kind === 'tasks') return safe('After ' + change.update + ' · tasks touched') + guidanceList(change.steps.map(safe));
    if (change.kind === 'step_dependency') return safe(change.step + ' · ' + change.detail);
    return safe('Supplement to the registered FIR · ' + change.detail) + guidanceList(change.fields.map(safe));
  }));
}

function reportBlockerList(blockers, id) {
  if (!blockers.length) return '';
  return '<div id="report-evidence"><h3>Actions for this report</h3><ul>' + blockers.map(blocker => {
    const target = blocker.view === 'graph' ? blocker.code.split('_')[0] + '-' + blocker.target : blocker.target;
    const label = {system: 'View check', legal: 'Open checklist review'}[blocker.role] || 'Open item';
    return '<li>' + safe(blocker.message) + ' <a data-report-blocker href="#' + safe(blocker.view) + '/' +
      safe(blocker.document_id || id) + (target ? '/' + safe(target) : '') + '">' + label + '</a></li>';
  }).join('') + '</ul></div>';
}

function reportOptions(items, selected) {
  return items.map(([id, label]) => '<option value="' + safe(id) + '"' +
    (selected.includes(id) ? ' selected' : '') + '>' + safe(label) + '</option>').join('');
}

function reportSelect(label, name, items, selected = []) {
  return '<details class="fold report-choices"><summary>' + safe(label) +
    ' <span class="status" data-choice-count>' + items.filter(([id]) => selected.includes(id)).length + ' selected</span></summary>' +
    (items.length ? '<div class="choice-list">' + items.map(([id, title]) =>
      '<label><input type="checkbox" name="' + safe(name) + '" value="' + safe(id) + '"' +
      (selected.includes(id) ? ' checked' : '') + '><span>' + safe(title) + '</span></label>').join('') +
      '</div>' : '<p>No items available.</p>') + '</details>';
}

function reportField(label, name, value, max = 2000) {
  return '<label class="field">' + safe(label) + '<textarea name="' + safe(name) +
    '" maxlength="' + max + '">' + safe(value || '') + '</textarea></label>';
}

function reportFieldNotes(entry = {}) {
  return (entry.sources?.length ? '<p>Sources</p>' + guidanceList(entry.sources.map(safe)) : '') +
    (entry.gaps?.length ? '<p>Officer to complete</p>' + guidanceList(entry.gaps.map(safe)) : '');
}

function reportDetail(field, value, entry) {
  const label = field.id === 'nature_of_information' ? 'Brief facts and nature of the information' : field.label;
  const control = field.kind === 'text' ? reportField(label + (field.required ? ' (required for approval)' : ''),
    'value:' + field.id, value, 4000) :
    investigationField(field, value);
  return '<div data-report-detail data-field-id="' + safe(field.id) + '">' + control +
    '<div class="chargesheet-source" data-report-field-notes>' + reportFieldNotes(entry) + '</div></div>';
}

function subjectRow(data, subject = {}, reviews = []) {
  const options = Object.keys(data.rules.matrix);
  const section = options.includes(subject.section) ? subject.section : options[0];
  const claims = data.claims.map(c => [c.id, c.reporter + ' · ' + c.quote]);
  const exhibits = data.evidence.map(e => [e.id, e.filename + ' · ' + e.id]);
  return '<fieldset class="fold" data-report-subject><legend>Person and incident</legend>' +
    '<label class="field">Person reference<input name="reference" maxlength="120" required value="' +
    safe(subject.reference || '') + '"></label><label class="field">Registered section<select name="section" data-report-section>' +
    reportOptions(options.map(id => [id, id]), [section]) + '</select></label>' +
    reportSelect('Cleared claims for this incident', 'incident', claims.filter(([id]) =>
      data.claims.find(c => c.id === id).handoff), subject.incident_claims || []) +
    reportField('Why the person and evidence belong to this incident', 'linkage', subject.linkage, 1500) +
    '<div data-report-elements>' + reportElements(data, section, reviews, claims, exhibits) + '</div>' +
    '<button type="button" class="button secondary" data-report-remove>Remove this person and section</button></fieldset>';
}

function reportElements(data, section, reviews = [], claims, exhibits) {
  claims ||= data.claims.map(c => [c.id, c.reporter + ' · ' + c.quote]);
  exhibits ||= data.evidence.map(e => [e.id, e.filename + ' · ' + e.id]);
  return (data.rules.matrix[section] || []).map(rule => {
    const row = reviews.find(item => item.element === rule.id) || {};
    return '<details class="fold" data-field-id="element-' + safe(rule.id) +
      '" data-report-element="' + safe(rule.id) + '"><summary>' +
      safe(rule.element) + '</summary><p>' + citations(rule) + '</p>' +
      '<label class="field">Assessment<select name="assessment">' + reportOptions([
        ['unresolved', 'Unresolved'], ['supported', 'Supported'], ['contradicted', 'Contradicted'],
      ], [row.status || 'unresolved']) + '</select></label>' +
      reportSelect('Supporting claims', 'supporting', claims.filter(([id]) => data.claims.find(c => c.id === id).handoff), row.supporting) +
      reportSelect('Contrary or exculpatory claims', 'contrary', claims, row.contrary) +
      reportSelect('Exhibits considered', 'exhibits', exhibits, row.exhibits) +
      reportField('Officer assessment and remaining gaps', 'element_note', row.note) + '</details>';
  }).join('');
}

function chargesheetView(data, id) {
  const base = '/api/cases/' + id + '/chargesheet';
  const draft = data.draft;
  const approved = Boolean(draft && data.approval?.draft_id === draft.id);
  let page = '<div class="heading"><div><h1>Chargesheet (police report under BNSS 193)</h1>' +
    '<p>Use case records to draft the chargesheet, check it for approval, and print a saved version.</p></div></div>';
  const printLink = (version, label) => '<a class="button secondary" target="_blank" rel="noopener" href="' +
    base + '?print_version=' + safe(version) + '">' + label + '</a>';
  if (draft || data.approval) {
    page += '<div class="actions">' + (draft && !approved ? printLink(draft.id, 'Print this draft version') : '') +
      (data.approval ? printLink(data.approval.id, 'Printable approved report') : '') +
      (data.approval && workspaceSession.principal?.role !== 'legal' ?
        '<a class="button secondary" href="' + base + '/export/' + safe(data.approval.id) +
        '">Download approved report (JSON)</a>' : '') + '</div>';
  }
  if (!data.rules) {
    return page + '<p class="notice">' + safe(data.blocked || 'Record FIR registration before preparing a police report.') + '</p>';
  }
  const input = draft?.input || {};
  const stale = draft && draft.context_version !== data.context_version;
  const review = data.review;
  const reviewAllowsApproval = review?.state === 'recommended' || (!data.pilot && !review);
  const evidence = data.evidence.map(e => [e.id, e.filename + ' · ' + e.kind + ' · ' + e.id]);
  const readiness = data.current_readiness || draft?.readiness;
  const hasBlockers = !draft || Boolean(data.blocked) || Object.values(readiness).some(items => items.length);
  page += approved && !stale ? nextAction('The report is approved', '', caseAction('supervision', id, 'Open review and court')) :
    nextAction(stale ? 'Review the updated case' : !draft ? 'Prepare the report' :
      hasBlockers ? 'Resolve the items listed below' : reviewAllowsApproval ? 'Review the report for approval' :
        'Send the report for review', '',
    draft && !stale && !hasBlockers && !reviewAllowsApproval ? caseAction('supervision', id, 'Open report review') : '');
  page += '<section class="card"><div class="card-title"><h2>Readiness checks</h2></div><div class="card-body">' +
    reportBlockerList(data.blockers || [], id) +
    (Object.values(data.rules.matrix).some(rows => !rows.length) ?
      '<div id="report-checklist"><h3>Registered section checklists</h3>' +
      (Object.keys(data.recoverable_checklists || {}).length ?
        '<p>The saved FIR analysis contains checklists for ' + safe(Object.keys(data.recoverable_checklists).join(', ')) + '.</p>' +
        (data.can_approve ? investigationForm(base + '/checklist', 'checklist', 'Save checklist from original analysis',
          '<input type="hidden" name="context_version" value="' + safe(data.context_version) + '">')
          .replace('data-form="investigation"', 'data-form="chargesheet"') : '<p>A legal reviewer can record the recovered checklist.</p>') :
        '<p>The original analysis has no recoverable checklist. This draft requires legal review before approval.</p>') +
      (data.checklist_review ? '<p>Legal review requested for ' + safe(data.checklist_review.sections.join(', ')) + '.</p>' :
        investigationForm(base + '/checklist', 'checklist', 'Request checklist review',
          '<input type="hidden" name="checklist_action" value="request_review">' +
          '<input type="hidden" name="context_version" value="' + safe(data.context_version) + '">')
          .replace('data-form="investigation"', 'data-form="chargesheet"')) +
      '</div>' : '') +
    reportChecks(draft && {...draft, readiness}, stale) + (data.blocked ? '<p class="notice">' + safe(data.blocked) + '</p>' : '') +
    (review ? '<p>Supervisory review · ' + safe(review.state + ' · ' + review.note) + '</p>' :
      data.pilot && draft ? '<p>Request a supervisory review before approval.</p>' : '') +
    (draft && !stale && !approved && data.can_approve && reviewAllowsApproval &&
      !hasBlockers ?
      investigationForm(base + '/approve', 'approve', 'Approve this exact report',
        '<input type="hidden" name="draft_id" value="' + safe(draft.id) + '">').replace('data-form="investigation"', 'data-form="chargesheet"') : '') +
    '</div></section>';
  page += '<section class="card"><div class="card-title"><h2>Changed since registration</h2></div><div class="card-body">' +
    changedDependencyList(data.changed_dependencies) + '</div></section>';
  if (approved && !stale) return page;
  page += '<section class="card"><div class="card-title"><h2>' + (data.approval ? 'Supplementary report' : 'Working report') +
    '</h2></div><div class="card-body"><form data-form="chargesheet" data-action="draft" data-url="' + base + '/draft">' +
    '<button type="button" class="button secondary" data-report-fill="' + base + '/suggest">Fill the draft from the case</button>' +
    '<p class="notice" role="status" data-report-fill-status hidden></p>' +
    '<details class="fold" data-report-details><summary>Report details</summary><p>' + citations(data.rules.template) + '</p>' +
    data.rules.template.report_template.fields.map(field =>
      reportDetail(field, input.fields?.[field.id], draft?.field_sources?.[field.id])).join('') + '</details>' +
    '<label class="field">Officer disposition<select name="disposition">' + reportOptions([
      ['charge_sheet', 'Charge-sheet preparation'], ['insufficient_evidence', 'Insufficient evidence report'],
    ], [input.disposition || 'charge_sheet']) + '</select></label>' +
    '<div data-report-subjects>' + (input.subjects || [{}]).map(subject => subjectRow(data, subject,
      (input.elements || []).filter(row => row.subject === subject.reference && row.section === subject.section))).join('') +
    '</div><button class="button secondary" type="button" data-report-add>Add person and section</button>' +
    '<details class="fold"><summary>Attachments and requirements</summary>' +
    reportSelect('Include evidence in the index', 'annexures', evidence, input.annexures) +
    data.rules.requirements.map(rule => '<p>' + safe(rule.requirement) + ' · ' + citations(rule) + '</p>' +
      reportSelect('Exhibits for this requirement', 'req:' + rule.id, evidence, input.requirement_exhibits?.[rule.id]) +
      reportField('Reason if this requirement does not apply', 'exception:' + rule.id,
        input.requirement_exceptions?.[rule.id])).join('') +
    '</details>' + (data.updates.length ? '<details class="fold"><summary>Decisions on new statements and evidence</summary>' +
    data.updates.map(update => reportField(
      update.kind + ' · ' + update.action + ' · ' + update.id, 'impact:' + update.id, input.impact_dispositions?.[update.id])).join('') + '</details>' : '') +
    reportField('Officer conclusion', 'conclusion', input.conclusion, 4000) +
    '<p class="chargesheet-source" data-report-conclusion-gap hidden>Officer to complete</p>' +
    '<p class="form-error" role="alert" hidden></p><button class="button" type="submit">Save report version</button>' +
    '</form></div></section>';
  return page;
}

async function fillReport(button) {
  const state = current;
  const form = button.form;
  const output = form.querySelector('[data-report-fill-status]');
  button.disabled = true;
  output.hidden = true;
  try {
    const suggestion = await request(button.dataset.reportFill);
    if (!form.isConnected || current !== state || route().view !== 'chargesheet' || route().key !== state.key) return;
    if (suggestion.draft_id !== (current.data.draft?.id || null) ||
        suggestion.context_version !== current.data.context_version) {
      throw new Error('The report or case changed. Reload before filling the draft.');
    }
    if (form.querySelector('button[type="submit"]').disabled) return;
    let filled = 0;
    for (const group of form.querySelectorAll('[data-report-detail]')) {
      const control = group.querySelector('[name]');
      const entry = suggestion.fields[control.name.slice('value:'.length)];
      if (entry.saved || control.value.trim()) continue;
      if (entry.value) {
        control.value = entry.value;
        filled++;
      }
      group.querySelector('[data-report-field-notes]').innerHTML = reportFieldNotes(entry);
    }
    form.querySelector('[data-report-details]').open = true;
    form.querySelector('[data-report-conclusion-gap]').hidden = Boolean(form.elements.conclusion.value.trim());
    if (filled) current.draft = true;
    output.textContent = filled ? 'Filled ' + filled + (filled === 1 ? ' field. ' : ' fields. ') +
      'Review the sources and save the report when ready.' :
      'No blank fields could be filled from the case. Review the gaps in Report details.';
  } catch (error) {
    output.textContent = error.message;
  } finally {
    button.disabled = false;
    output.hidden = false;
  }
}

content.addEventListener('click', event => {
  if (current.view !== 'chargesheet') return;
  const fill = event.target.closest('[data-report-fill]');
  if (fill) {
    fillReport(fill);
  } else if (event.target.closest('[data-report-add]')) {
    const list = content.querySelector('[data-report-subjects]');
    if (list.children.length >= 30) return;
    list.insertAdjacentHTML('beforeend', subjectRow(current.data));
    current.draft = true;
  } else if (event.target.closest('[data-report-remove]')) {
    event.target.closest('[data-report-subject]').remove();
    current.draft = true;
  }
});
content.addEventListener('input', event => {
  const detail = event.target.closest('[data-report-detail]');
  if (detail) detail.querySelector('[data-report-field-notes]').replaceChildren();
  if (event.target.name === 'conclusion' && current.view === 'chargesheet') {
    const gap = event.target.form.querySelector('[data-report-conclusion-gap]');
    if (gap) gap.hidden = true;
  }
});
content.addEventListener('change', event => {
  const choices = event.target.closest('.report-choices');
  if (choices) choices.querySelector('[data-choice-count]').textContent =
    choices.querySelectorAll('input:checked').length + ' selected';
  if (current.view === 'chargesheet' && event.target.matches('[data-report-section]')) {
    event.target.closest('[data-report-subject]').querySelector('[data-report-elements]').innerHTML =
      reportElements(current.data, event.target.value);
  }
});

function submitChargesheet(form, data) {
  let body;
  if (form.dataset.action === 'approve') {
    body = {draft_id: data.get('draft_id')};
  } else if (form.dataset.action === 'checklist') {
    body = {context_version: data.get('context_version'), action: data.get('checklist_action') || 'recover'};
  } else {
    const fields = (prefix, multiple = false) => Object.fromEntries([...new Set(data.keys())]
      .filter(key => key.startsWith(prefix) && data.get(key)?.trim())
      .map(key => [key.slice(prefix.length), multiple ? data.getAll(key) : data.get(key)]));
    const value = (node, name) => node.querySelector('[name="' + name + '"]').value.trim();
    const selected = (node, name) => Array.from(node.querySelectorAll('input[name="' + name + '"]:checked'), item => item.value);
    const subjects = [], elements = [];
    for (const group of form.querySelectorAll('[data-report-subject]')) {
      const reference = value(group, 'reference'), section = value(group, 'section');
      subjects.push({reference, section, linkage: value(group, 'linkage'), incident_claims: selected(group, 'incident')});
      for (const row of group.querySelectorAll('[data-report-element]')) {
        const note = value(row, 'element_note');
        if (!note) continue;
        elements.push({subject: reference, section, element: row.dataset.reportElement, status: value(row, 'assessment'),
          supporting: selected(row, 'supporting'), contrary: selected(row, 'contrary'), exhibits: selected(row, 'exhibits'), note});
      }
    }
    const active = new Set(subjects.flatMap(subject => current.data.rules.matrix[subject.section].map(row => row.id)));
    const requirements = new Set(current.data.rules.requirements.filter(rule =>
      rule.applies_to_elements.some(id => active.has(id))).map(rule => rule.id));
    body = {previous_id: current.data.draft?.id || null, context_version: current.data.context_version,
      disposition: data.get('disposition'), subjects, elements, annexures: data.getAll('annexures'),
      requirement_exhibits: Object.fromEntries(Object.entries(fields('req:', true)).filter(([id]) => requirements.has(id))),
      requirement_exceptions: Object.fromEntries(Object.entries(fields('exception:')).filter(([id]) => requirements.has(id))),
      fields: fields('value:'), conclusion: data.get('conclusion'), impact_dispositions: fields('impact:')};
  }
  return request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
}
