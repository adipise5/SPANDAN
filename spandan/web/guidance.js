'use strict';

// v3: show section lists and other structured FIR values as text an officer reads, not JSON.
function guidanceText(value) {
  if (typeof value === 'string') return safe(value);
  if (Array.isArray(value)) return value.map(item => guidanceText(item)).join('; ');
  if (value && value.provision) {
    const p = value.provision, s = value.schedule;
    return safe(p.act + ' ' + p.section + (p.subsection ? '(' + p.subsection + ')' : '') + ' · ' + p.title +
      (s ? ' (' + [s.cognizable ? 'cognizable' : 'non-cognizable', s.bailable ? 'bailable' : 'non-bailable',
        s.max_years ? 'up to ' + s.max_years + ' years' : null].filter(Boolean).join(', ') + ')' : '') +
      (value.basis === 'officer_added' ? ' · used by officer' : ''));
  }
  if (value && typeof value === 'object') return Object.entries(value).filter(([, v]) => v !== null && v !== '')
    .map(([k, v]) => safe(k.replace(/_/g, ' ')) + ': ' + guidanceText(v)).join(', ');
  return safe(String(value));
}
const guidanceList = (items) => '<ul>' + items.map(item => '<li>' + item + '</li>').join('') + '</ul>';
const citations = (row) => (row.sources || []).map(source =>
  safe(source.source_id + ' · ' + source.locator)).join(' / ');
const officerInput = '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>';

const outcomeLabels = {
  possible: ['pass', 'Supported'], possible_with_inference: ['pass', 'Supported, with inference'],
  question_to_resolve: ['clarify', 'Needs a question answered'], withheld: ['unresolved', 'Not suggested'],
};
const elementLabels = {reported: '✓ supported', inferred: '≈ inferred', missing: '? missing', contradicted: '✗ contradicted',
  verification_unavailable: '? not verified'};

// v3: the BNS sections the app can suggest before any search: those cited on the form, and the BNS counterparts of
// IPC sections cited for an offence after 1 July 2024.
function suggestedSections(brief) {
  const out = [];
  for (const s of brief?.sections || []) {
    if (s.act === 'BNS' && /^\d+[A-Za-z]?(?:\([0-9A-Za-z]+\))?$/.test(s.section)) {
      out.push({section: s.section, why: 'cited on the form'});
    }
    const mapped = /\bcorresponds to BNS (\d+[A-Za-z]?(?:\([0-9A-Za-z]+\))?)(?=\)*[.,;:]?(?:\s|$))/.exec(s.warning || '');
    if (s.act === 'IPC' && mapped) out.push({section: mapped[1], why: s.label + ' on the form; BNS applies after 1 July 2024'});
  }
  return out.filter((item, i) => out.findIndex(o => o.section === item.section) === i);
}

function citedOnForm(brief, finding) {
  return suggestedSections(brief).some(item => finding.provision.id === 'BNS:' + item.section ||
    finding.provision.section === item.section.split('(')[0] && finding.provision.id.endsWith(item.section));
}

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
  const suggested = suggestedSections(data.brief);
  const briefDate = ((data.brief?.fields?.occurred?.value?.dates) || [])[0] || '';
  const sectionChoices = suggested.length ? '<fieldset class="suggested-sections"><legend>Sections to check</legend>' +
    suggested.map(item => '<label class="section-choice"><input type="checkbox" name="suggested" value="' + safe(item.section) +
      '" checked><span><strong>BNS ' + safe(item.section) + '</strong> <small>' + safe(item.why) + '</small></span></label>').join('') +
    '</fieldset>' : '';
  const special = (data.brief?.sections || []).filter(s => !['BNS', 'IPC'].includes(s.act));
  const analysisIntro = suggested.length ?
    '<p>The app checks the sections ticked below and searches the legal knowledge base for others that fit the checked facts. You confirm each suggestion. Nothing is added to the FIR without you.</p>' :
    '<p>No section was read from the form. The app will suggest sections from the checked facts. You confirm each suggestion. Nothing is added to the FIR without you.</p>';
  // Say before the officer fills the form that an earlier step must finish first, with the tab that holds it.
  const blockedBy = {review_text: ['Some wording failed a check. Decide those sections first; the section check uses only checked text.', 'case', 'Open the Text tab'],
    review_claims: ['A few account details still need a decision. Decide them first; the section check uses only checked facts.', 'graph', 'Open the Accounts tab']}
    [data.pipeline?.waiting && data.pipeline?.stage];
  const blockedNote = blockedBy && !data.registration ? '<div class="notice"><p>' + safe(blockedBy[0]) + '</p>' +
    '<a class="button secondary" href="#' + blockedBy[1] + '/' + safe(id) + '">' + safe(blockedBy[2]) + '</a></div>' : '';
  const analysisForm = card(data.registration ? 'Review new evidence' : 'Check applicable sections',
    blockedNote + analysisIntro +
    guidanceForm(base, 'analyze', 'Check sections', sectionChoices +
      (special.length ? '<p class="hint">Special laws on the form (' + safe(special.map(s => s.label).join(', ')) +
        ') are listed in the case brief with their checklists; this check covers BNS sections.</p>' : '') +
      '<div class="field-grid">' +
      '<label class="field">Offence date<input type="date" name="offence_date" value="' +
      safe(run?.law_gate?.date_basis === 'officer_confirmed' ? run.law_gate.offence_date : briefDate) + '">' +
      (briefDate ? '<small>Read from the form. Change it if the form is wrong.</small>' : '<small>Leave blank to use the dates in the statements.</small>') + '</label>' +
      '<label class="field">Station jurisdiction<select name="jurisdiction"><option value="unknown">Unconfirmed</option>' +
      '<option value="inside">Inside</option><option value="outside">Outside</option></select></label></div>' +
      '<details class="fold"><summary>Add another BNS section</summary><label class="field">BNS sections, separated by commas' +
      '<input name="exact_sections" placeholder="for example 115(2), 309(4)"></label></details>' + incident));
  if (officer) output += freshRun || data.registration ?
    '<details class="fold"><summary>Run section checks again</summary>' + analysisForm + '</details>' : analysisForm;
  if (run) {
    const gate = run.law_gate;
    const relevance = f => f.relevance || (citedOnForm(data.brief, f) ? 'cited' :
      ['possible', 'possible_with_inference'].includes(f.outcome) ? 'supported' : 'weak_trace');
    const grouped = {cited: [], supported: [], weak_trace: []};
    run.findings.forEach(f => grouped[relevance(f)].push(f));
    // v6: questions that only a weak search hit raised are not asked: they belong to sections nobody suggested.
    const strongQuestions = new Set([...grouped.cited, ...grouped.supported].flatMap(f => f.questions || []));
    const weakQuestions = new Set(grouped.weak_trace.flatMap(f => f.questions || []));
    const notes = [...(run.questions || []).filter(q => strongQuestions.has(q) || !weakQuestions.has(q)), ...run.special_laws.map(item =>
      'Special law signal: ' + item.rule.law + ' · ' + citations(item.rule))];
    output += '<details class="fold"' + (gate.status !== 'in_scope' || notes.length ? ' open' : '') +
      '><summary>Questions and legal checks</summary>' + card('Applicability and questions',
      (!freshRun ? '<p class="notice">Case evidence has changed. Check sections again before reviewing.</p>' : '') +
      '<p>' + safe(gate.reason || gate.question || gate.offence_date) + ' · ' + safe(run.kb_version) + '</p>' +
      (run.incident ? '<p>Incident linkage recorded by ' + safe(run.incident.officer) + ' · ' + safe(run.incident.reason) + '</p>' : '') +
      (notes.length ? guidanceList(notes.map(safe)) : '') +
      guidanceList(run.routes.map(route => safe(route.type.replaceAll('_', ' ')) +
        (route.rules.length ? ' · ' + route.rules.map(citations).join(' / ') : ' · approved guidance unavailable')))) + '</details>';
    const renderFinding = f => {
      const schedule = f.schedule;
      const details = schedule ? [
        schedule.punishment, schedule.cognizable ? 'Cognizable' : 'Non-cognizable',
        schedule.bailable ? 'Bailable' : 'Non-bailable',
        'Compoundable: ' + schedule.compoundable, 'Court: ' + schedule.triable_by,
      ].map(safe).join(' · ') + ' · ' + citations(schedule) : '';
      const supported = f.elements.filter(e => ['reported', 'inferred'].includes(e.status)).length;
      const [cls, label] = outcomeLabels[f.outcome] || ['queued', f.outcome.replaceAll('_', ' ')];
      return '<details class="fold finding"><summary><strong>' + safe(f.provision.id.replace(':', ' ')) + '</strong> · ' +
        safe(f.provision.title) + ' <span class="status ' + cls + '">' + safe(label) + '</span> <small>' + supported + ' of ' +
        f.elements.length + ' elements supported by checked statements' + (citedOnForm(data.brief, f) ? ' · cited on the form' : '') +
        '</small></summary><p>' + safe(f.reason) + '</p>' +
        (f.questions?.length ? '<div class="notice"><strong>To settle before using this section</strong><ul>' +
          f.questions.slice(0, 4).map(q => '<li>' + safe(q) + '</li>').join('') + '</ul></div>' : '') + '<p>' + details + '</p><p>' +
        (f.tier === 'A' ? 'Expert-approved checklist' : 'Checklist not yet expert-reviewed') + '</p>' +
        guidanceList(f.elements.map(element => '<span class="element ' + safe(element.status) + '">' +
          safe(elementLabels[element.status] || element.status) + '</span> ' + safe(element.rule.element) +
          ' · ' + citations(element.rule) + guidanceList((element.evidence || []).map(ref =>
            '<a href="' + passageUrl(ref.document_id, ref.passage_id) + '">' +
            safe(ref.claim_id + ' · ' + ref.quote) + '</a>')))) +
        guidanceList(f.neighbours.map(row => safe(row.distinguishing_facts + ' ' + row.question_to_distinguish) +
          ' · ' + citations(row))) +
        guidanceList(f.exceptions.map(item => safe(item.rule.exception + ' · ' + item.assessment.status) +
          ' · ' + citations(item.rule))) + '</details>';
    };
    // Cited provisions and candidates the checked evidence supports are shown apart from a weak retrieval trace, so a
    // search hit is not read as legal relevance. Analyses saved before the grouping existed are grouped by outcome.
    const traceNote = f => {
      const row = (run.section_relevance?.weak_trace || []).find(item => item.provision === f.provision.id);
      return row ? '<p class="hint">Retrieval score ' + safe(row.retrieval_score) + (row.retrieval_rank ? ' · rank ' + safe(row.retrieval_rank) : '') +
        '. Surfaced by search only: no element is supported by a checked statement.</p>' : '';
    };
    output += card('Cited provisions', grouped.cited.length ?
      '<p class="hint">Cited on the form, by the officer or in a checked statement. Whether the evidence supports each is shown beside it.</p>' +
      grouped.cited.map(renderFinding).join('') : '<p>No provision was cited.</p>');
    output += card('Supported candidates', grouped.supported.length ?
      grouped.supported.map(renderFinding).join('') : '<p>No other section is supported by the checked statements.</p>');
    if (grouped.weak_trace.length) {
      output += '<details class="fold"><summary>Weak retrieval trace (' + grouped.weak_trace.length +
        ') · not suggestions</summary>' + grouped.weak_trace.map(f => traceNote(f) + renderFinding(f)).join('') + '</details>';
    }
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
      const decisions = '<div class="section-decisions"><p class="hint">Sections the checks support are pre-selected. ' +
        'To use a section the checks could not settle, choose Use and give your reason.</p>' + decisionRows([...grouped.cited, ...grouped.supported]) +
        (grouped.weak_trace.length ? '<details class="fold"><summary>Sections search surfaced (' + grouped.weak_trace.length +
          ') · not suggestions, left undecided</summary>' + decisionRows(grouped.weak_trace) + '</details>' : '') + '</div>';
      function decisionRows(findings) { return findings.map(f => {
        const key = safe(f.provision.id);
        const allowed = ['possible', 'possible_with_inference'].includes(f.outcome);
        // v3: show the saved review's choice and reason, so saving the FIR fields again keeps the section decisions.
        const review = data.review || {};
        const id = f.provision.id;
        const choice = selected.includes(id) || id in (review.added || {}) || (allowed && !data.review) ? 'use' :
          id in (review.rejected || {}) ? 'reject' : 'later';
        const reason = (review.added || {})[id] || (review.rejected || {})[id] || '';
        const [cls, label] = outcomeLabels[f.outcome] || ['queued', f.outcome];
        return '<div class="section-decision" data-allowed="' + allowed + '"><div><strong>' + safe(f.provision.id.replace(':', ' ')) +
          '</strong> ' + safe(f.provision.title) + ' <span class="status ' + cls + '">' + safe(label) + '</span></div>' +
          '<div class="decision-options">' + [['use', 'Use'], ['reject', 'Reject'], ['later', 'Decide later']].map(([value, text]) =>
            '<label><input type="radio" name="decision:' + key + '" value="' + value + '"' +
            (value === choice ? ' checked' : '') + '> ' + text + '</label>').join('') +
          '</div><input name="why:' + key + '" maxlength="1500" value="' + safe(reason) + '" placeholder="' +
          (allowed ? 'Reason (needed if you reject)' : 'Reason (needed to use or reject)') + '"></div>';
      }).join(''); }
      const imported = Boolean(data.imported_fir);
      // The information-received time comes from the form's police receipt field only. When the form has none, the
      // officer enters it from the station record and it is recorded as officer-entered.
      const receiptOnForm = Boolean(data.brief?.fields?.reported?.value?.dates?.length);
      const officerFields = imported ? [] : (run.fir_fields || []).filter(row =>
        !['approved_sections', 'offence_date', 'narrative'].includes(row.filled_from) &&
        (row.filled_from !== 'received_at' || !receiptOnForm));
      const templateNote = run.template_approved === false
        ? '<p class="subtle"><strong>Draft template.</strong> The FIR fields and drafting rules in this knowledge base ' +
          'have not been legally approved. Use the draft for review and practice only.</p>' : '';
      output += card(imported ? 'Officer section review' : 'Officer review and FIR fields', (imported ?
        '<p class="notice">This form already carries a registered FIR. Save your section review, then confirm the ' +
        'registration for the investigation below. A new FIR is not drafted.</p>' : '') + templateNote +
        guidanceForm(base, 'draft', imported ? 'Save section review' : 'Save review and prepare draft',
        '<input type="hidden" name="run_id" value="' + safe(run.id) + '">' + decisions +
        (pilot ? '' : (() => {
          // v3: a saved addition outside the findings comes back pre-filled, so saving the FIR fields keeps it.
          const extra = Object.entries(data.review?.added || {}).find(([key]) => !run.findings.some(f => f.provision.id === key));
          return '<details class="fold"' + (extra ? ' open' : '') + '><summary>Add a section the app did not suggest</summary><div class="field-grid">' +
            '<label class="field">KB section, for example BNS:115(2)<input name="added_section" value="' + safe(extra?.[0] || '') + '"></label>' +
            '<label class="field">Reason for addition<input name="added_reason" maxlength="1500" value="' + safe(extra?.[1] || '') + '"></label></div></details>';
        })()) +
        officerFields.map(row => {
          const saved = draft?.fields.find(f => f.rule.id === row.id)?.value;
          const hint = (data.fir_suggestions || {})[row.id];
          const value = saved || hint?.value || '';
          return '<label class="field">' + safe(row.field) + '<textarea name="field:' + safe(row.id) +
            '" maxlength="2000" rows="' + (value.length > 120 ? 3 : 1) + '">' + safe(value) + '</textarea>' +
            (!saved && hint ? '<small class="prefill">Suggested from ' + safe(hint.source) + '. Check and edit before saving.</small>' : '') +
            '</label>';
        }).join('')));
      const form = data.imported_fir;
      if (form && data.review?.run_id === run.id) {
        const sections = (form.sections || []).map(s => s.label).join(', ');
        output += card('Confirm the registered FIR on this form',
          '<p>The form shows an existing registration: <strong>' + safe(form.crime_number) + '</strong>' +
          (form.police_station ? ' · ' + safe(form.police_station) : '') + (sections ? ' · ' + safe(sections) : '') +
          '. Confirming links it to your saved section review so the investigation can start. It does not register a new FIR.</p>' +
          (form.police_receipt ? '<p>Information received · ' + safe(form.police_receipt.value) + ' (' + safe(form.police_receipt.source) + ')</p>' :
            '<p class="notice">The form does not state the date and time of the report. Enter the registration time from the station record.</p>') +
          guidanceForm(base, 'confirm-registration', 'Confirm registration',
            '<input type="hidden" name="review_id" value="' + safe(data.review.id) + '">' +
            '<label class="field">FIR number as printed on the form<input name="fir_number" maxlength="100" required value="' +
            safe(form.crime_number) + '"></label>' +
            '<label class="field">Registration time (local)' + (form.police_receipt?.date ? ', only if different from the form' : '') +
            '<input name="registered_at" type="datetime-local"' + (form.police_receipt?.date ? '' : ' required') + '></label>'));
      } else if (form) {
        output += '<p class="notice">Save your section review to confirm the registration printed on this form.</p>';
      }
    }
  }
  if (data.draft_legacy && !data.registration) {
    output += '<p class="notice">The saved draft was prepared by an earlier version and cannot be approved. Save the section ' +
      'review again to prepare a new draft.</p>';
  }
  if (draft && (currentDraft || data.registration)) {
    const narrative = guidanceList(draft.narrative.map(row => safe(row.text) +
      ' <small>' + safe(row.claim_ids.join(', ') + (row.order_known ? '' : ' · sequence unconfirmed')) + '</small>'));
    const sourceOf = s => s.source || ({checked_timeline: 'Checked timeline', case_brief: 'Case brief',
      officer_confirmed: 'Officer-confirmed date'}[s.basis] || s.basis);
    const untrusted = data.registration_untrusted || {};
    const values = guidanceList((draft.fields || []).filter(row => row.basis !== 'narrative').map(row =>
      safe(row.rule.field) + ' · ' + (row.value ? guidanceText(row.value) : 'Officer input needed') +
      (row.value && row.source ? ' <small>' + safe(sourceOf(row.source)) + '</small>' :
        row.value && row.basis === 'officer' ? ' <small>entered by the officer</small>' : '') +
      (untrusted[row.rule.id] ? ' <small class="notice">Not carried forward · ' + safe(untrusted[row.rule.id]) + '</small>' : '')));
    const occurrence = draft.occurrence ? '<p>Occurrence · ' + safe((draft.occurrence.start === draft.occurrence.end ?
      draft.occurrence.start : draft.occurrence.start + ' to ' + draft.occurrence.end) + ' (' + sourceOf(draft.occurrence) + ')') + '</p>' : '';
    const registrationNotes = data.registration ? (data.registration.source === 'imported_registered_fir' ?
      '<p class="notice">Imported registered FIR, confirmed by ' + safe(data.registration.officer) + ' against the saved section review. ' +
      'The registration was not made again in SPANDAN' + (data.registration.registered_time_basis === 'form_receipt_field' ?
        '; its time is the form’s date and time of report.' : '.') + '</p>' : '') +
      ((data.registration.discrepancies || []).length ? '<p class="notice">Differences from the form: ' + safe(
        data.registration.discrepancies.map(item => (item.section || item.detail || item.kind).replaceAll('_', ' ')).join('; ')) + '</p>' : '') : '';
    const version = '<input type="hidden" name="draft_id" value="' + safe(draft.id) + '">';
    let actions = '';
    if (officer && (data.registration || approved)) {
      actions += '<p><a class="button secondary" href="' + base + '/export" download="spandan-fir.json">Download approved record</a></p>';
    }
    const gaps = data.report_checklist_gaps || [];
    if (currentDraft && !data.registration && !draft.missing.length && !(data.mode === 'pilot' && gaps.length)) {
      if (approved && officer) actions += guidanceForm(base, 'register', 'Record registration',
        version + '<label class="field">FIR number<input name="fir_number" maxlength="100" required></label>' +
        '<label class="field">Registration time (local)<input name="registered_at" type="datetime-local" required></label>');
      if (!approved && approver) actions += guidanceForm(base, 'approve', 'Approve this draft', version);
    }
    // v3: say plainly where the draft stands, so the officer knows whether to wait for approval or record registration.
    const standing = data.registration ? '' : approved
      ? '<p class="notice"><strong>Approved</strong> by ' + safe(data.approval.approved_by || data.approval.officer || 'the approver') +
        '. Register the FIR in the station system, then record its number and time below.</p>'
      : currentDraft && !draft.missing.length ? '<p class="notice">Ready for approval. An approver checks the draft before registration.</p>'
      : '<p class="notice">Complete the items listed at the end of the draft, then save the review again.</p>';
    output += card(data.registration ? 'Registered FIR · ' + safe(data.registration.fir_number) : 'FIR working draft',
      standing + registrationNotes + occurrence + (gaps.length ? '<p class="notice">The saved analysis has no report checklist for ' +
        safe(gaps.join(', ')) + '. Review the section analysis before approval and registration.</p>' : '') +
      values + narrative + guidanceList(draft.missing.map(safe)) + actions);
  }
  if (data.registration) {
    // The registered FIR is frozen. Later discrepancies and sourced supplements are recorded beside it, never over it.
    const supplements = data.registration_supplements || [];
    const fieldChoices = [...new Map([...(draft?.fields || []).map(f => f.rule), ...(run?.fir_fields || [])]
      .map(rule => [rule.id, rule])).values()];
    output += card('Discrepancies and supplements', (supplements.length ? guidanceList(supplements.map(item =>
      safe(timestamp(item.created_at) + ' · ' + item.officer + ' · ' + item.kind + ' · ' + item.detail) +
      guidanceList(Object.entries(item.corrections || {}).map(([key, change]) =>
        safe(key + ' → ' + change.value + ' (source: ' + change.source + ')'))))) :
      '<p>None recorded. The registered FIR stays as it was filed.</p>') + (officer ? guidanceForm(base,
      'registration-supplement', 'Record', '<label class="field">Type<select name="kind">' +
      '<option value="discrepancy">Discrepancy (note only)</option><option value="supplement">Sourced supplement</option></select></label>' +
      '<label class="field">What differs, and why<textarea name="detail" maxlength="2000" required></textarea></label>' +
      (fieldChoices.length ? '<details class="fold"><summary>Supplement: field and value</summary>' +
        '<label class="field">Field<select name="field"><option value="">Choose a field</option>' + fieldChoices.map(rule =>
          '<option value="' + safe(rule.id) + '">' + safe(rule.field) + '</option>').join('') + '</select></label>' +
        '<label class="field">Corrected value<textarea name="value" maxlength="2000"></textarea></label>' +
        '<label class="field">Source of the correction<input name="source" maxlength="500"></label></details>' : '')) : ''));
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
    body.exact_sections = [...new Set([...data.getAll('suggested'),
      ...(data.get('exact_sections') || '').split(',').map(s => s.trim().replace(/^BNS[:\s]*/i, '')).filter(Boolean)])].slice(0, 20);
    if (data.has('anchor_event')) {
      body.anchor_event = data.get('anchor_event');
      body.incident_claims = data.getAll('incident_claims');
      body.incident_reason = data.get('incident_reason');
    }
    return runCaseCommand(form, body, current.data.graph_version);
  } else if (action === 'draft') {
    body.run_id = data.get('run_id');
    body.accepted = [];
    body.added = {};
    body.rejected = {};
    for (const [name, choice] of data) {
      if (!name.startsWith('decision:')) continue;
      const key = name.slice(9);
      const why = (data.get('why:' + key) || '').trim();
      const allowed = form.querySelector('[name="' + CSS.escape(name) + '"]').closest('.section-decision').dataset.allowed === 'true';
      if (choice === 'use' && allowed) body.accepted.push(key);
      else if (choice === 'use') body.added[key] = why;
      else if (choice === 'reject') body.rejected[key] = why;
    }
    const added = data.get('added_section')?.trim();
    if (added) body.added[added] = data.get('added_reason');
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
  } else if (action === 'registration-supplement') {
    body.kind = data.get('kind');
    body.detail = data.get('detail');
    body.corrections = {};
    if (body.kind === 'supplement') {
      body.corrections[data.get('field')] = {value: data.get('value'), source: data.get('source')};
    }
  } else if (action === 'confirm-registration') {
    body.review_id = data.get('review_id');
    body.fir_number = data.get('fir_number');
    body.registered_at = data.get('registered_at') ? new Date(data.get('registered_at')).toISOString() : null;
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
