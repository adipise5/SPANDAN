'use strict';

// The case brief: what the form says, kept apart as allegation, occurrence window, location and citations, each with
// its own source lines. Rules read it; nothing on this page is called "checked" unless the models checked that English.
// v4: placeholders and conflicting identifiers stay visible until an officer decides them, and the whole brief can be
// read again with a preview of what would change.

const intakeStatuses = {complaint: 'Complaint', draft_fir: 'Draft FIR', registered_fir: 'Registered FIR',
  uncertain: 'Not sure'};
const briefEvidenceKinds = {crime_number: 'crime_number', chargesheet_number: 'chargesheet_number',
  police_station: 'police_station', vehicles: 'vehicle', chassis: 'chassis', engine: 'engine', mobiles: 'mobile'};
const partStates = {
  read: ['form', 'Read from the form'], incomplete: ['clarify', 'Incomplete · check the original'],
  needs_review: ['clarify', 'Check the original'], missing: ['queued', 'Not found on the form'],
};
const valueActions = ['historical_conflict', 'placeholder', 'document_conflict'];

function personLine(person) {
  if (!person) return '';
  const job = person.occupation_english || person.occupation;
  const extra = [person.rank || '', person.age ? person.age + ' yrs' : '', person.badge ? 'badge ' + person.badge : '',
    person.mobile ? 'mob. ' + person.mobile : '', job, person.caste || '', person.wanted ? 'absconding' : ''].filter(Boolean).join(' · ');
  const relation = person.relation ? '<small>' + safe(person.relation) +
    (person.relation_of ? ' <span dir="auto" lang="gu">' + safe(person.relation_of) + '</span>' : '') + '</small>' : '';
  const address = person.address ? '<small dir="auto" lang="gu">' + safe(person.address) + '</small>' +
    (person.address_english ? '<small>' + safe(person.address_english) + '</small>' : '') : '';
  return '<span class="person"><strong dir="auto" lang="gu">' + safe(person.name) + '</strong>' +
    (person.name_latin ? ' <small>' + safe(person.name_latin) + '</small>' : '') +
    (relation ? relation : '') + (extra ? '<small>' + safe(extra) + '</small>' : '') + address + '</span>';
}

function bilingual(english, gujarati) {
  const lines = [english ? '<span>' + safe(english) + '</span>' : '',
    gujarati ? '<span dir="auto" lang="gu">' + safe(gujarati) + '</span>' : ''].filter(Boolean);
  return lines.join('<br>');
}

let briefFactsParts = [];
let briefSourceLink = () => '';

function briefRow(label, value, field, key) {
  if (!value) return '';
  return '<div class="brief-row"><dt>' + safe(label) + '</dt><dd' +
    (field && field.quote ? ' title="Source: ' + safe(field.quote) + '"' : '') + '>' + value + briefSourceLink(key) + '</dd></div>';
}

const sourceLink = (id, passage, label = 'View original line') => passage ?
  ' <a class="source-link" href="' + passageUrl(id, passage) + '">' + safe(label) + '</a>' : '';
const quoteLine = quote => quote ? '<blockquote class="source-quote" dir="auto">' + safe(excerpt(quote, 240)) + '</blockquote>' : '';
const normalizeId = value => String(value ?? '').replace(/[\s-]/g, '').toUpperCase();
const evidenceKind = kind => String(kind || '').toLowerCase().replace(/[\s-]+/g, '_');

function briefPart(title, state, body, links = '') {
  const [cls, label] = partStates[state] || partStates.missing;
  return '<div class="brief-part"><div class="brief-part-head"><h3>' + safe(title) + '</h3><span class="status ' + cls + '">' +
    safe(label) + '</span></div>' + body + (links ? '<p class="part-sources">' + links + '</p>' : '') + '</div>';
}

// ---------------------------------------------------------------- the source-backed brief

// A letter or plain-text complaint has no form fields: one line says so, instead of four empty boxes.
function notOnForm(source) {
  return source.allegation?.status === 'missing' && source.occurrence_window?.status === 'missing' &&
    source.location?.status === 'missing' && !(source.citations || []).length;
}

function allegationPart(source, id) {
  const a = source.allegation;
  if (a.status === 'missing') {
    return briefPart('Allegation', 'missing', '<p class="subtle">No brief facts (ટુંકી વિગત) were found. Read the complaint text for the allegation.</p>');
  }
  const problems = [a.unterminated ? 'The brief facts have no closing words, so only their first paragraph was read.' : '',
    !a.contiguous ? 'The lines that hold the brief facts are not next to each other.' : '',
    !a.complete ? 'Part of the brief facts is not covered by any line.' : ''].filter(Boolean);
  const part = briefFactsParts.find(item => (a.passages || []).includes(item.passage)) || briefFactsParts[0];
  const draft = part && !part.english && part.draft;
  const english = part && (part.english || part.draft);
  return briefPart('Allegation', a.status, '<p dir="auto" lang="gu">' + safe(a.text) + '</p>' +
    (english ? '<p><span class="status ' + (part.english ? 'pass' : 'clarify') + '">' +
      (part.english ? 'Checked English' : 'Draft English · not verified') + '</span></p><p dir="auto">' + safe(english) + '</p>' +
      (draft ? '<p class="hint">Not used until it passes the checks. Shown so you can see what the model wrote.</p>' : '') : '') +
    (problems.length ? '<p class="warn">' + safe(problems.join(' ')) + ' Read the lines yourself.</p>' : ''),
    (a.passages || []).map(pid => sourceLink(id, pid, 'Line ' + pid)).join(' '));
}

function windowPart(source, id) {
  const w = source.occurrence_window;
  const from = [w.start_date, w.start_time].filter(Boolean).join(' ');
  const through = [w.end_date, w.end_time].filter(Boolean).join(' ');
  const range = [from, through].filter(Boolean).join(' to ');
  const r = w.reported || {};
  const reported = [(r.dates || []).join(' to '), (r.times || []).join('–')].filter(Boolean).join(' ');
  if (w.status === 'missing') {
    return briefPart('When it occurred', 'missing', '<p class="subtle">The form gives no offence date or time.</p>' +
      (reported ? '<p>Received by police ' + safe(reported) + sourceLink(id, r.passage) + '</p>' : ''));
  }
  return briefPart('When it occurred', w.status, '<p><strong>' + safe(w.when_english || range) + '</strong></p>' +
    (w.source === 'brief_facts' ? '<p class="warn">The form header gives no date. This was read from the brief facts.</p>' : '') +
    (w.issues || []).map(item => '<p class="warn">' + safe(item) + '</p>').join('') +
    (reported ? '<p>Received by police ' + safe(reported) + sourceLink(id, r.passage) + '</p>' : '') + quoteLine(w.quote),
    sourceLink(id, w.passage));
}

function locationPart(source, id) {
  const l = source.location;
  if (l.status === 'missing') return briefPart('Where', 'missing', '<p class="subtle">The form names no place of offence or police station.</p>');
  const place = [l.place_english, l.distance_km ? l.distance_km + ' km from the station' : '', l.beat_english || ''].filter(Boolean).join(' · ');
  const gujarati = [l.place, l.beat ? l.beat + ' beat' : ''].filter(Boolean).join(' · ');
  return briefPart('Where', 'read', (place || gujarati ? '<p>' + bilingual(place, gujarati) + '</p>' : '') +
    (l.police_station ? '<p>' + safe(l.police_station_latin || '') + ' <span dir="auto" lang="gu">' + safe(l.police_station) + '</span> police station' +
      sourceLink(id, l.station_passage) + '</p>' : ''), sourceLink(id, l.passage));
}

function citationsPart(source, id) {
  const items = source.citations || [];
  if (!items.length) return briefPart('Sections cited', 'missing', '<p class="subtle">No sections of law were read from the form.</p>');
  return briefPart('Sections cited', 'read', '<ul class="citation-list">' + items.map(c => '<li><strong>' + safe(c.label) + '</strong>' +
    (c.offence ? ' · ' + safe(c.offence) : '') + (c.from_filename ? ' <small>from the file name</small>' : sourceLink(id, c.passage)) +
    (c.warning ? '<small class="warn">' + safe(c.warning) + '</small>' : '') + '</li>').join('') + '</ul>');
}

function allegationComparison(brief, id) {
  const source = brief.source_brief;
  const a = source && source.allegation;
  if (!a || a.status === 'missing') return '';
  const parts = brief.brief_facts_parts || [];
  const english = new Map(parts.map(part => [part.passage, part]));
  const rows = (a.parts || []).map(part => {
    const state = english.get(part.passage) || {};
    const body = state.english ? '<span class="status pass">Checked English</span><p dir="auto">' + safe(state.english) + '</p>' +
        (state.exact === false ? '<p class="hint">This line holds more than the brief facts, so this English covers it all.</p>' : '') :
      (state.draft ? '<span class="status clarify">Draft English · not verified</span><p dir="auto">' + safe(state.draft) +
        '</p><p class="hint">Not used until it passes the checks.</p>' :
      '<span class="status ' + (state.status === 'clarify' || state.status === 'unresolved' ? 'clarify' : 'queued') + '">' +
        safe(state.status === 'clarify' ? 'Needs review' : state.status === 'unresolved' ? 'Left open' :
          state.status === 'needs_recheck' ? 'Needs re-checking' : 'Not checked yet') +
        '</span><p class="subtle">No English for this part yet.</p>');
    return '<div class="facts-row"><div class="text-panel"><h3>Original · line ' + safe(part.passage) + sourceLink(id, part.passage, 'open') +
      '</h3><p dir="auto" lang="gu">' + safe(part.text) + '</p></div><div class="text-panel' + (state.english ? ' checked' : '') +
      '"><h3>English</h3>' + body + '</div></div>';
  }).join('');
  return '<h3 class="brief-heading">Brief facts · original and English</h3>' + (rows ||
    '<div class="comparison">' + panel('Brief facts (original)', a.text) + '</div>') +
    (brief.brief_facts_english && parts.length > 1 ? '<p class="hint">All ' + parts.length +
      ' lines have passed the checks. They are shown in order, with nothing left out between them.</p>' : '');
}

// ---------------------------------------------------------------- review items: placeholders and conflicts

function reasonSources(reason, id) {
  if (reason.code === 'historical_conflict') {
    const entry = e => '<p><strong>' + safe(e.value) + '</strong>' + sourceLink(id, e.passage) + '</p>' + quoteLine(e.quote);
    return '<div class="conflict-grid"><div><small>Earlier reading</small>' + reason.before.map(entry).join('') + '</div><div><small>Current reading</small>' +
      (reason.after.length ? reason.after.map(entry).join('') : '<p class="subtle">Not found in the current reading.</p>') + '</div></div>';
  }
  if (reason.code === 'document_conflict') {
    return '<div class="conflict-grid">' + reason.values.map(v => '<div><p><strong>' + safe(v.value) + '</strong></p>' +
      v.sources.map(s => quoteLine(s.quote) + sourceLink(id, s.passage)).join('') + '</div>').join('') + '</div>';
  }
  return quoteLine(reason.quote) + sourceLink(id, reason.passage);
}

function reasonForm(reason, id, evidence, officer) {
  const resolved = reason.resolution;
  const canValue = valueActions.includes(reason.code) && reason.field;
  const kind = briefEvidenceKinds[reason.field] || '';
  const before = reason.before || [];
  const after = reason.after || [];
  const candidates = [...new Set([...after, ...before].map(e => e.value))];
  const first = (before[0] || after[0] || {});
  return '<details class="fold"><summary>' + (resolved ? 'Change the decision' : 'Record what you decided') + '</summary>' +
    '<form data-form="brief-review" data-case="' + safe(id) + '" data-key="' + safe(reason.key) + '" data-kind="' + safe(kind) +
    '" data-previous="' + safe(before[0]?.value || '') + '" data-passage="' + safe(first.passage || reason.passage || '') + '">' +
    (resolved ? hiddenInput('previous_id', resolved.id) : '') +
    '<div class="field-grid">' + (officer ? hiddenInput('officer', officer) :
      '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>') +
    '<label class="field">What do you want to do?<select name="action"><option value="acknowledged">I checked the original and keep the reading as it is</option>' +
    (canValue ? '<option value="working_value">Use a working value (saved as a correction in the evidence record)</option>' : '') + '</select></label></div>' +
    (canValue ? '<div class="field-grid" data-value-fields><label class="field">Value to use' + (candidates.length ?
      '<select name="choice">' + candidates.map(v => '<option value="' + safe(v) + '">' + safe(v) + '</option>').join('') + '</select>' : '') +
      '</label><label class="field">Or type the value as written in the original<input name="value" maxlength="300" dir="auto"></label></div>' +
      '<p class="hint">A working value is saved as a correction in the evidence record. The original text and the reading above stay as they are, ' +
      'side by side with it.' + (evidence ? '' : ' The evidence record could not be loaded, so saving a working value may fail.') + '</p>' : '') +
    '<label class="field">Why?<textarea name="reason" maxlength="1000" rows="2" required></textarea></label>' +
    '<p class="form-error" role="alert" hidden></p><button class="button" type="submit">Save decision</button></form></details>';
}

function reasonView(reason, id, evidence, officer) {
  const r = reason.resolution;
  const resolution = r ? '<p class="resolution"><span class="status form">' + (r.action === 'working_value' ? 'Working value set' : 'Kept as read') +
    '</span> ' + safe(r.officer + ': ' + (r.value ? '“' + r.value + '” · ' : '') + r.reason) + ' <small>' + safe(timestamp(r.created_at)) + '</small></p>' : '';
  return '<li class="review-item' + (r ? ' decided' : '') + '"><strong>' + safe(reason.label) + '</strong><p>' + safe(reason.detail || '') + '</p>' +
    reasonSources(reason, id) + resolution + (reason.code === 'outdated_brief' ? '' : reasonForm(reason, id, evidence, officer)) + '</li>';
}

function reviewPanel(brief, id, evidence, compact) {
  const review = brief.review;
  if (!review || !review.reasons.length) return '';
  const open = review.reasons.filter(r => !r.resolution);
  if (compact) {
    return open.length ? '<div class="notice"><strong>' + open.length + (open.length === 1 ? ' item in this brief needs your review' : ' items in this brief need your review') + '</strong>' +
      '<ul>' + open.slice(0, 4).map(r => '<li>' + safe(r.label) + '</li>').join('') + '</ul>' +
      '<p><a href="#brief/' + safe(id) + '">Open the brief to review them →</a></p></div>' : '';
  }
  const officer = workspaceSession?.principal?.id;
  const done = review.reasons.filter(r => r.resolution);
  return (open.length ? '<div class="notice review-panel" role="region" aria-label="Brief review"><strong>' + open.length +
    (open.length === 1 ? ' item needs your review before this brief is relied on' : ' items need your review before this brief is relied on') + '</strong><ul class="review-list">' +
    open.map(r => reasonView(r, id, evidence, officer)).join('') + '</ul></div>' : '') +
    (done.length ? '<details class="fold"><summary>Reviewed items (' + done.length + ')</summary><ul class="review-list">' +
      done.map(r => reasonView(r, id, evidence, officer)).join('') + '</ul></details>' : '');
}

// ---------------------------------------------------------------- the evidence record against the brief

function briefIdentifiers(brief, field) {
  const f = brief.fields || {};
  if (['crime_number', 'chargesheet_number', 'police_station'].includes(field)) return f[field] && f[field].value ? [f[field].value] : [];
  return (f[field] || []).map(item => typeof item === 'string' ? item : item.value);
}

function evidenceMismatches(brief, evidence, id) {
  if (!evidence || !Array.isArray(evidence.facts)) return [];
  const out = [];
  for (const [field, kind] of Object.entries(briefEvidenceKinds)) {
    const mine = briefIdentifiers(brief, field);
    if (!mine.length) continue;
    const known = new Set(mine.map(normalizeId));
    for (const fact of evidence.facts) {
      if (evidenceKind(fact.kind) !== kind || known.has(normalizeId(fact.value))) continue;
      if (fact.document_id && fact.document_id !== id) continue;  // only what was read from this complaint
      if (!['verified', 'confirmed', 'corrected'].includes(fact.status)) continue;
      out.push({field, kind, fact, mine});
    }
  }
  return out;
}

function mismatchView(item, id, officer) {
  const {fact, mine, kind} = item;
  return '<li class="review-item"><strong>The evidence record disagrees with the brief</strong>' +
    '<p>The evidence record holds <strong>' + safe(fact.value) + '</strong> (' + safe(String(fact.status || 'unknown').replace(/_/g, ' ')) +
    ') as the ' + safe(kind.replace(/_/g, ' ')) + '; the brief reads <strong>' + safe(mine.join(', ')) + '</strong>.' +
    sourceLink(fact.document_id || id, fact.passage_id, 'View the line it came from') + '</p>' +
    quoteLine(fact.source) +
    '<details class="fold"><summary>Correct the evidence record</summary><form data-form="brief-review" data-case="' + safe(id) + '" data-kind="' +
    safe(kind) + '" data-fact="' + safe(fact.id) + '" data-previous="' + safe(fact.value) + '" data-passage="' + safe(fact.passage_id || '') + '">' +
    hiddenInput('action', 'working_value') + '<div class="field-grid">' + (officer ? hiddenInput('officer', officer) :
      '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>') +
    '<label class="field">Value to use<select name="choice">' + mine.map(v => '<option value="' + safe(v) + '">' + safe(v) + '</option>').join('') +
    '<option value="' + safe(fact.value) + '">' + safe(fact.value) + ' (keep the evidence record)</option></select></label></div>' +
    '<label class="field">Or type the value as written in the original<input name="value" maxlength="300" dir="auto"></label>' +
    '<label class="field">Why?<textarea name="reason" maxlength="1000" rows="2" required></textarea></label>' +
    '<p class="form-error" role="alert" hidden></p><button class="button" type="submit">Save working correction</button></form></details></li>';
}

function evidencePanel(brief, evidence, id) {
  if (!evidence || !Array.isArray(evidence.facts)) return '';
  const officer = workspaceSession?.principal?.id;
  const mismatches = evidenceMismatches(brief, evidence, id);
  const failed = (evidence.issues || []).filter(issue => issue.code === 'extraction_failed');
  const extraction = failed.length ? '<div class="notice" role="status"><p>' +
    safe(failed[0].detail) + '</p><form data-form="evidence-retry" data-url="/api/cases/' + safe(id) +
    '/evidence/retry"><button type="submit" class="button">Retry evidence extraction</button></form></div>' :
    evidence.status === 'pending' ? '<p role="status">Reading and checking evidence…</p>' : '';
  const facts = evidence.facts.length ? '<details class="fold"><summary>Evidence record (' + evidence.facts.length + ' facts · revision ' +
    safe(evidence.revision) + ')</summary><div class="table-wrap"><table><thead><tr><th>Kind</th><th>Value</th><th>Source</th><th>Status</th></tr></thead><tbody>' +
    evidence.facts.map(f => '<tr><td>' + safe(String(f.kind).replace(/_/g, ' ')) + '</td><td dir="auto">' + safe(f.value) + '</td><td>' +
      (f.passage_id ? sourceLink(f.document_id || id, f.passage_id, 'Line ' + f.passage_id) : safe(f.source || '—')) +
      '</td><td><span class="status form">' + safe(String(f.status || 'unknown').replace(/_/g, ' ')) + '</span></td></tr>').join('') +
    '</tbody></table></div></details>' : '';
  return extraction + factsReviewPanel(evidence, id) + (mismatches.length ? '<div class="notice review-panel" role="region" aria-label="Evidence differences"><strong>' + mismatches.length +
    ' evidence ' + (mismatches.length === 1 ? 'fact differs' : 'facts differ') + ' from the brief</strong><ul class="review-list">' +
    mismatches.map(item => mismatchView(item, id, officer)).join('') + '</ul></div>' : '') + facts;
}

const factStatusLabels = {needs_review: 'Excluded until reviewed', verified: 'Checked by the app', conflict: 'Conflicting readings'};

async function postFactDecision(id, held, change) {
  const base = '/api/cases/' + id + '/evidence';
  const current = await request(base);
  const fact = (current.facts || []).find(f => String(f.id) === String(held.id));
  if (!fact) throw new Error('The fact is no longer on the record.');
  if (change.revision != null && current.revision !== change.revision) {
    throw new Error('The evidence record changed. Reload and try again.');
  }
  if (change.version != null && fact.version !== change.version) {
    throw new Error('This fact was updated. Reload and try again.');
  }
  const payload = {revision: current.revision, version: fact.version, officer: change.officer,
    action: change.action, reason: change.reason};
  if (change.action === 'correct') payload.value = change.value;
  let result;
  try {
    result = await request(base + '/facts/' + encodeURIComponent(fact.id) + '/corrections',
      {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
  } catch (error) {
    if (['Not Found', 'Method Not Allowed'].includes(error.message)) {
      throw new Error('The evidence record does not accept officer decisions yet. Nothing was changed.');
    }
    throw error;
  }
  return {fact_id: String(result.id ?? fact.id).slice(0, 100), revision: result.revision ?? current.revision};
}

async function writeEvidenceCorrection(id, change) {
  const base = '/api/cases/' + id + '/evidence';
  const current = await request(base);
  const held = (current.facts || []).find(f => (change.fact && String(f.id) === change.fact) ||
    (evidenceKind(f.kind) === change.kind && normalizeId(f.value) === normalizeId(change.previous)));
  if (!held?.id) throw new Error('The evidence record has no matching fact to correct.');
  return postFactDecision(id, held, {revision: current.revision, version: held.version, officer: change.officer,
    action: 'correct', reason: change.reason, value: change.value});
}

function factReviewForm(fact, id, revision, officer) {
  const status = factStatusLabels[fact.status] || String(fact.status || '').replace(/_/g, ' ');
  const conflicts = fact.conflict?.reasons?.length ? '<p class="warn">Conflict · ' +
    safe(fact.conflict.reasons.join(', ')) + '</p>' : '';
  return '<li id="fact-' + safe(fact.id) + '" class="review-item fact-review"><strong>' + safe(String(fact.kind).replace(/_/g, ' ')) +
    '</strong> <span class="status ' + (fact.status === 'verified' ? 'pass' : 'clarify') + '">' + safe(status) + '</span>' +
    (fact.version ? ' <small>version ' + safe(fact.version) + '</small>' : '') +
    '<p dir="auto">' + safe(fact.value) + '</p>' + quoteLine(fact.source) +
    sourceLink(fact.document_id || id, fact.passage_id, 'View source line') + conflicts +
    '<details class="fold"><summary>Record a decision</summary>' +
    '<form data-form="brief-review" data-case="' + safe(id) + '" data-fact="' + safe(fact.id) +
    '" data-version="' + safe(fact.version) + '" data-revision="' + safe(revision) + '">' +
    '<div class="field-grid">' + (officer ? hiddenInput('officer', officer) :
      '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>') +
    '<label class="field">Decision<select name="fact_action" data-fact-action>' +
    '<option value="confirm">Confirm as checked</option><option value="reject">Reject this reading</option>' +
    '<option value="correct">Correct the value</option></select></label></div>' +
    '<label class="field" data-fact-value hidden>Value to record<input name="value" maxlength="300" dir="auto"></label>' +
    '<label class="field">Why?<textarea name="reason" maxlength="1500" rows="2" required></textarea></label>' +
    '<p class="hint">Saved against evidence revision ' + safe(revision) + '. ' +
    '<a href="/api/cases/' + safe(id) + '/evidence/facts/' + encodeURIComponent(fact.id) + '/history" target="_blank" rel="noopener">Version history</a></p>' +
    '<p class="form-error" role="alert" hidden></p><button class="button" type="submit">Save decision</button></form></details></li>';
}

function factsReviewPanel(evidence, id) {
  if (!evidence?.facts?.length) return '';
  const officer = workspaceSession?.principal?.id;
  const conflicts = evidence.facts.filter(fact => fact.status === 'conflict');
  const checked = evidence.facts.filter(fact => fact.status === 'verified');
  const unconfirmed = evidence.facts.filter(fact => fact.status === 'needs_review');
  const list = facts => '<ul class="review-list">' +
    facts.map(fact => factReviewForm(fact, id, evidence.revision, officer)).join('') + '</ul>';
  return (conflicts.length ? '<section class="notice review-panel" aria-label="Conflicting evidence">' +
    '<strong>Resolve conflicting evidence</strong>' + list(conflicts) + '</section>' : '') +
    (checked.length || unconfirmed.length ? '<details class="fold"><summary>Inspect extracted facts · ' +
      checked.length + ' checked by the app · ' + unconfirmed.length + ' unconfirmed</summary>' +
      '<p class="hint">Unconfirmed suggestions stay out of drafts.</p>' +
      list([...checked, ...unconfirmed]) + '</details>' : '');
}

document.addEventListener('change', event => {
  const select = event.target.closest('[data-fact-action]');
  if (!select) return;
  const field = select.form?.querySelector('[data-fact-value]');
  if (field) field.hidden = select.value !== 'correct';
});

// The officer decides a review item. A working value is written to the evidence record first; the brief is told only
// after that succeeded, so a failed correction never looks like a resolved item.
async function submitBriefReview(form, data) {
  const id = form.dataset.case;
  const factAction = data.get('fact_action');
  const reason = String(data.get('reason') || '').trim();
  const officer = data.get('officer');
  if (form.dataset.fact && factAction) {
    const value = factAction === 'correct' ? String(data.get('value') || '').trim() : null;
    if (factAction === 'correct' && !value) throw new Error('Enter the corrected value.');
    const evidence = await postFactDecision(id, {id: form.dataset.fact}, {
      revision: Number(form.dataset.revision), version: Number(form.dataset.version), officer, action: factAction, reason, value,
    });
    return {evidence};
  }
  const action = data.get('action');
  let value = null;
  let evidence = null;
  if (action === 'working_value') {
    value = String(data.get('value') || '').trim() || String(data.get('choice') || '').trim();
    if (!value) throw new Error('Choose or type the value to use.');
    evidence = await writeEvidenceCorrection(id, {kind: form.dataset.kind, fact: form.dataset.fact, previous: form.dataset.previous,
      passage: form.dataset.passage, value, reason, officer});
  }
  if (!form.dataset.key) return {evidence};  // a correction to the evidence record only
  return request('/api/cases/' + id + '/brief/review', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({key: form.dataset.key, action, reason, officer, value, evidence, previous_id: data.get('previous_id') || null})});
}

// ---------------------------------------------------------------- the whole brief

function intakeRow(brief, id) {
  const intake = brief.intake || {};
  const officer = workspaceSession?.principal?.id;
  const kind = {fir: 'an FIR', chargesheet: 'a chargesheet', complaint: 'a complaint', statement: 'a statement'}[brief.kind] || brief.kind;
  return '<div class="brief-row"><dt>Intake status</dt><dd>' + safe(intakeStatuses[intake.declared] || 'Not stated') +
    ' <small>The document reads as ' + safe(kind) + '</small>' +
    '<details class="fold"><summary>Change</summary><form data-form="intake-status" data-url="/api/cases/' + safe(id) + '/intake-status">' +
    (intake.record_id ? hiddenInput('previous_id', intake.record_id) : '') +
    '<div class="field-grid">' + (officer ? hiddenInput('officer', officer) :
      '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>') +
    '<label class="field">What is this file?<select name="status">' + Object.entries(intakeStatuses).map(([value, label]) =>
      '<option value="' + value + '"' + (value === (intake.declared || 'uncertain') ? ' selected' : '') + '>' + safe(label) + '</option>').join('') +
    '</select></label></div><p class="form-error" role="alert" hidden></p><button class="button secondary" type="submit">Save status</button></form></details></dd></div>';
}

function briefView(brief, id, compact = false, evidence = null) {
  if (!brief) return '';
  const f = brief.fields;
  const located = brief.passages || {};
  briefSourceLink = key => key && located[key] ? ' <a class="source-link" href="' + passageUrl(id, located[key]) +
    '" title="Open the line this was read from">source</a>' : '';
  briefFactsParts = brief.brief_facts_parts || [];
  const val = key => f[key] ? f[key].value : undefined;
  const occurred = val('occurred') || {};
  const reported = val('reported') || {};
  const when = o => [(o.dates || []).join(' to '), (o.times || []).join('–')].filter(Boolean).join(' ');
  const accused = val('accused');
  const people = Array.isArray(accused) ? accused : (accused && accused.people) || [];
  const accusedHtml = accused && !Array.isArray(accused) && accused.unknown && !people.length ? '<strong>Unknown</strong>' :
    people.map(personLine).join('');
  const list = key => (Array.isArray(val(key)) ? val(key) : val(key) ? [val(key)] : []).map(personLine).join('');
  const kind = {fir: 'FIR', chargesheet: 'Chargesheet', complaint: 'Complaint', statement: 'Statement'}[brief.kind] || brief.kind;
  const placeholderFields = new Set((brief.placeholders || []).map(p => p.field));
  const sections = brief.sections.map(s => '<tr><td><strong>' + safe(s.label) + '</strong>' +
    (s.from_filename ? '<small>from the file name</small>' : '') + '</td><td>' + safe(s.offence || s.act_name) +
    (s.warning ? '<small class="warn">' + safe(s.warning) + '</small>' : '') + '</td><td' + (s.punishment && s.punishment.length > 160 ? ' title="' + safe(s.punishment) + '"' : '') + '>' +
    safe(s.punishment ? (s.punishment.length > 160 ? s.punishment.slice(0, 157) + '…' : s.punishment) : '—') +
    '</td><td>' + (s.cognizable === undefined ? '—' : (s.cognizable ? 'Cognizable' : 'Non-cognizable') + ' · ' +
      (s.bailable ? 'Bailable' : 'Non-bailable')) + '</td><td>' + safe(s.triable_by || '—') + '</td></tr>').join('');
  const vehicleLinks = (f.vehicles || []).map(v => safe('Vehicle ' + v.value) + (v.passage ? ' <a class="source-link" href="' +
    passageUrl(id, v.passage) + '">source</a>' : '')).join(' · ');
  const property = [...(f.chassis || []).map(v => 'Chassis ' + v),
    ...(f.engine || []).map(v => 'Engine ' + v),
    ...(f.amounts || []).slice(0, 4).map(a => '₹' + Number(a.rupees).toLocaleString('en-IN')),
    ...(f.property || []).map(v => 'Muddamal ' + v)];
  const progress = brief.progress || {};
  const remaining = progress.remaining ? progress.remaining + ' narrative sections still being checked' +
    (progress.eta_seconds ? ' · about ' + Math.max(1, Math.round(progress.eta_seconds / 60)) + ' min left' : '') : '';
  const source = brief.source_brief;
  const skipped = Object.keys(brief.skip || {}).length;
  const crime = placeholderFields.has('crime_number') ? '' : safe(val('crime_number'));
  return '<section class="card brief" aria-label="Case brief"><div class="card-title"><h2>Case brief <span class="status form">' +
    safe(kind) + '</span></h2><p>Read from the form by rules before any model runs. This is what the form says, not a finding. ' +
    'Each part links to the line it came from.' + (remaining ? ' <strong>' + safe(remaining) + '.</strong>' : '') +
    (compact ? ' <a href="#brief/' + safe(id) + '">Read the whole case in English →</a>' : '') + '</p></div>' +
    '<div class="card-body">' + reviewPanel(brief, id, evidence, compact) +
    (source && notOnForm(source) ? '<p class="hint">This document is not on the FIR form, so the rules read no ' +
      'allegation, date, place or sections from it. The checklist below is read from its text, and the English ' +
      'appears line by line as the models check it.</p>' :
      source ? '<div class="brief-parts">' + allegationPart(source, id) + windowPart(source, id) + locationPart(source, id) +
      citationsPart(source, id) + '</div>' : '') +
    '<dl class="brief-grid">' +
    briefRow('Crime no.', crime || (placeholderFields.has('crime_number') ? '<span class="warn">A placeholder, not a number</span>' : ''), f.crime_number, 'crime_number') +
    briefRow('Chargesheet no.', safe(val('chargesheet_number')), f.chargesheet_number) +
    briefRow('Police station', f.police_station ? '<span dir="auto" lang="gu">' + safe(val('police_station')) + '</span>' +
      (f.police_station.latin ? ' <small>' + safe(f.police_station.latin) + '</small>' : '') : '', f.police_station, 'police_station') +
    briefRow('What happened', safe(brief.reading && brief.reading.what), f.brief_facts, 'brief_facts') +
    briefRow('When', safe(occurred.when_english || when(occurred)), f.occurred, 'occurred') +
    briefRow('Where', bilingual([occurred.place_english, occurred.distance_km ? occurred.distance_km + ' km from the station' : '',
      occurred.beat_english || ''].filter(Boolean).join(' · '), [occurred.place, occurred.beat ? occurred.beat + ' beat' : ''].filter(Boolean).join(' · ')),
      f.occurred, 'occurred') +
    briefRow('Reported', safe(when(reported)), f.reported, 'reported') +
    briefRow('Complainant', list('complainant'), f.complainant, 'complainant') +
    briefRow('Accused', accusedHtml, f.accused, 'accused') +
    briefRow('Witnesses', list('witnesses'), f.witnesses) +
    briefRow('Panch', list('panch'), f.panch) +
    briefRow('Registered by', list('registered_by'), f.registered_by, 'registered_by') +
    briefRow('Investigating officer', list('investigated_by'), f.investigated_by, 'investigated_by') +
    briefRow('Property and identifiers', [vehicleLinks, safe(property.join(' · '))].filter(Boolean).join(' · '), null) +
    (compact ? '' : intakeRow(brief, id)) +
    '</dl>' + (compact ? '' : allegationComparison(brief, id)) +
    (!source && f.brief_facts ? '<div class="comparison">' + panel('Brief facts (original)', val('brief_facts')) +
      (brief.brief_facts_english ? panel('Brief facts (checked English)', brief.brief_facts_english, true) :
        '<div class="text-panel"><h3>Brief facts in English</h3><p>Not checked yet.</p></div>') + '</div>' : '') +
    (sections ? '<h3 class="brief-heading">Section reference</h3><div class="table-wrap"><table class="brief-sections"><thead><tr>' +
      '<th>Section</th><th>Offence</th><th>Punishment</th><th>Classification</th><th>Triable by</th></tr></thead><tbody>' +
      sections + '</tbody></table></div><p class="hint">From the draft KB (pending legal review). Section analysis on the ' +
      'FIR tab checks each element against the evidence.</p>' : '') +
    (brief.consistency && brief.consistency.length ? '<div class="notice"><strong>Check these on the form</strong><ul>' +
      brief.consistency.map(item => '<li>' + safe(item) + '</li>').join('') + '</ul></div>' : '') +
    (brief.missing && brief.missing.length ? '<div class="notice"><strong>Not found on this ' + safe(kind) + '</strong><ul>' +
      brief.missing.map(item => '<li>' + safe(item) + '</li>').join('') +
      '</ul><p>Check the original; the reader may have missed an unusual layout.</p></div>' : '') +
    (compact ? '' : evidencePanel(brief, evidence, id)) +
    (brief.investigation ? checklistPanel(brief.investigation, id, compact) :
      brief.checklist && brief.checklist.length ? '<details class="fold" open><summary>Investigation checklist (' +
      brief.checklist.length + ')</summary><ul class="checklist">' +
      brief.checklist.map(step => '<li>' + safe(step) + '</li>').join('') + '</ul></details>' : '') +
    linkedCasesView(brief, id) +
    (skipped ? '<p class="hint">' + skipped + ' form lines were read into the fields above and skip the models. ' +
      '<a href="#brief/' + safe(id) + '">See which field each line went to</a>, or open the text to send any of them for translation.</p>' : '') +
    (compact ? '' : '<details class="fold"' + (brief.can_rebuild || (brief.review && brief.review.outdated) ? ' open' : '') +
      '><summary>Read this case again' + (brief.can_rebuild ? ' · a newer reader is available' : '') + '</summary>' +
      '<p class="hint">Reads the original document again and shows what would change before anything is saved.</p>' +
      '<button type="button" class="button secondary" data-brief-preview="' + safe(id) + '">Preview changes</button>' +
      '<div role="status" data-brief-preview-result></div></details>') +
    '</div></section>';
}

// ---------------------------------------------------------------- v5: the investigation checklist

const stepLevel = {law: ['Law', 'Required by a statute or a binding court direction'],
  proof: ['Proof', 'Needed to prove the offence; standard evidence practice'],
  lead: ['Lead', 'A line of enquiry the officer decides on']};
const stepUrgency = {immediate: 'Do now: evidence can be lost', early: 'In the first days', before_report: 'Before the police report'};

function officerField() {
  const officer = workspaceSession?.principal?.id;
  return officer ? hiddenInput('officer', officer) :
    '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>';
}

function whyList(why) {
  if (!why || !why.length) return '';
  return '<ul class="step-why">' + why.map(w => '<li>' + safe(w.text) + (w.detail && w.detail !== w.text ? ' <small>' + safe(w.detail) + '</small>' : '') +
    (w.quote ? ' <q dir="auto" lang="gu">' + safe(w.quote) + '</q>' : '') + '</li>').join('') + '</ul>';
}

function stepView(step, id) {
  const [level, levelHelp] = stepLevel[step.level] || [step.level, ''];
  const base = '/api/cases/' + safe(id) + '/checklist/item';
  const done = step.done_in_record;
  const decision = step.decision;
  const state = {open: '', possible: 'May apply', done: 'Done in the record', officer_done: 'Done (officer)',
    officer_not_applicable: 'Not applicable (officer)'}[step.status] || '';
  return '<li class="step step-' + safe(step.status) + '"><details><summary><span class="step-level level-' + safe(step.level) +
    '" title="' + safe(levelHelp) + '">' + safe(level) + '</span> ' + safe(step.title) +
    (state ? ' <span class="step-state">' + safe(state) + (step.required === false ? ' · not required here' : '') + '</span>' : '') +
    '</summary><div class="step-body">' +
    (step.status === 'possible' && step.depends_on.length ? '<p class="hint">Depends on: ' +
      safe(step.depends_on.map(f => f.replace(/_/g, ' ')).join(', ')) + '. Answer the question above to settle it.</p>' : '') +
    whyList(step.why) +
    (done ? '<p class="step-done">Found in ' + safe(done.doc_name || done.kind || 'a case document') + ': <q dir="auto" lang="gu">' +
      safe(done.quote) + '</q></p>' : '') +
    (decision ? '<p class="step-done">' + safe(decision.officer) + ': ' + safe(decision.note) + '</p>' : '') +
    '<p class="step-basis">' + step.basis.map(b => safe(b.cite)).join(' · ') + '</p>' +
    '<form data-form="checklist" data-url="' + base + '">' + hiddenInput('item_id', step.id) +
    '<div class="field-grid">' + officerField() +
    '<label class="field">Record<select name="status">' +
    (decision ? '<option value="open">Open it again</option>' : '') +
    '<option value="done">Done</option><option value="not_applicable">Does not apply</option></select></label>' +
    '<label class="field">What was done, or why not<input name="note" maxlength="2000"></label></div>' +
    '<p class="form-error" role="alert" hidden></p><button class="button secondary" type="submit">Save</button></form>' +
    '</div></details></li>';
}

function questionView(q, id) {
  return '<li class="step-question"><strong>' + safe(q.question) + '</strong>' +
    (q.suggested != null ? ' <small>The model reads this as <strong>' + (q.suggested ? 'yes' : 'no') + '</strong> from:</small>' +
      (q.quote ? ' <q dir="auto" lang="gu">' + safe(q.quote) + '</q>' : '') : '') +
    (q.if_yes_adds.length ? ' <small>If yes, adds: ' + safe(q.if_yes_adds.slice(0, 3).join('; ')) +
      (q.if_yes_adds.length > 3 ? '…' : '') + '</small>' : '') +
    '<form data-form="checklist" data-url="/api/cases/' + safe(id) + '/checklist/answer">' + hiddenInput('feature', q.feature) +
    // The disabled first button stops Enter in a text field from answering "yes" by accident.
    '<button type="submit" disabled hidden aria-hidden="true"></button>' +
    '<div class="field-grid">' + officerField() +
    '<label class="field">Note (optional)<input name="note" maxlength="2000"></label></div>' +
    '<p class="form-error" role="alert" hidden></p>' +
    // One click answers. Neither is highlighted from an untrusted model suggestion: a default would be clicked through.
    '<div class="actions answer-buttons"><button class="button secondary" type="submit" name="value" value="yes">Yes</button>' +
    '<button class="button secondary" type="submit" name="value" value="no">No</button></div></form></li>';
}

const sourceLabel = {form: 'from the form', section: 'from the cited section', text: 'from the wording of the documents',
  model: 'read by the model', model_suggests: 'the model suggests it', evidence: 'accepted evidence', officer: 'your answer',
  unknown: 'not settled'};

function readingLine(r) {
  if (!r) return '';
  if (r.status === 'pending') return ' <strong>The model is still reading the case file; the list may change.</strong>';
  if (r.status === 'error') return ' <strong>The model could not read the case file (is Ollama running?); this list is from rules only.</strong>';
  if (r.status === 'current') return ' Facts read by rules and ' + safe(r.model) + (r.trusted ? '' : ' (its readings are shown as questions)') + '.';
  return '';
}

function situationView(situation) {
  const rows = Object.entries(situation).filter(([, f]) => f.value !== false);
  return '<details class="fold"><summary>What the checklist is based on (' + rows.length + ' facts)</summary><dl class="brief-grid">' +
    rows.map(([name, f]) => '<div class="brief-row"><dt>' + safe(name.replace(/_/g, ' ')) + '</dt><dd>' +
      (f.value === null ? '<span class="warn">Not known</span> ' : 'Yes ') + '<small>' + safe(f.why) + ' · ' + safe(sourceLabel[f.source] || f.source) + '</small>' +
      (f.quote ? ' <q dir="auto" lang="gu">' + safe(f.quote) + '</q>' : '') + '</dd></div>').join('') + '</dl></details>';
}

function checklistPanel(inv, id, compact) {
  const items = inv.items || [];
  const open = items.filter(i => i.status === 'open');
  const possible = items.filter(i => i.status === 'possible');
  const done = items.filter(i => ['done', 'officer_done'].includes(i.status));
  const dropped = items.filter(i => i.status === 'officer_not_applicable');
  const s = inv.summary || {};
  const groups = Object.entries(stepUrgency).map(([key, label]) => {
    const rows = open.filter(i => i.urgency === key);
    return rows.length ? '<h4>' + safe(label) + ' (' + rows.length + ')</h4><ol class="steps">' + rows.map(i => stepView(i, id)).join('') + '</ol>' : '';
  }).join('');
  const offence = inv.offence || {};
  return '<section class="checklist-v5"><h3 class="brief-heading">Investigation checklist</h3>' +
    '<p class="hint">' + safe(s.open || 0) + ' open (' + safe(s.immediate_open || 0) + ' to do now, ' + safe(s.law_open || 0) +
    ' required by law) · ' + safe(s.done || 0) + ' done · ' + safe(s.possible || 0) + ' may apply. ' +
    'Recomputed from every document of the case and your answers. Rules ' + safe(inv.rules_version) + ' are a draft pending legal review.' +
    readingLine(inv.reading) +
    (offence.max_years != null ? ' Highest punishment read from the KB: ' + safe(offence.max_years >= 99 ? 'life or death' : offence.max_years + ' years') +
      ' (' + safe(offence.max_years_section) + ').' : '') +
    (offence.sections_from === 'document' ? ' <strong>Sections were found later in the document, not on the form header.</strong>' : '') + '</p>' +
    (inv.questions && inv.questions.length ? '<div class="notice info"><strong>Questions that change the checklist</strong>' +
      '<ul class="step-questions">' + inv.questions.map(q => questionView(q, id)).join('') + '</ul></div>' : '') +
    groups +
    (possible.length ? '<h4>May apply (' + possible.length + ')</h4><ol class="steps">' + possible.map(i => stepView(i, id)).join('') + '</ol>' : '') +
    (done.length ? '<details class="fold"><summary>Done (' + done.length + ')</summary><ol class="steps">' + done.map(i => stepView(i, id)).join('') + '</ol></details>' : '') +
    (dropped.length ? '<details class="fold"><summary>Marked not applicable (' + dropped.length + ')</summary><ol class="steps">' +
      dropped.map(i => stepView(i, id)).join('') + '</ol></details>' : '') +
    (compact ? '' : situationView(inv.situation || {})) + '</section>';
}

// ---------------------------------------------------------------- linked cases (unchanged)

function linkedCasesView(brief, id) {
  if (!brief.linked || !brief.linked.length) return '';
  const officer = workspaceSession?.principal?.id;
  const labels = {follow_up: 'Follow up', not_relevant: 'Not relevant', undecided: 'Not decided yet'};
  return '<section class="linked"><h3 class="brief-heading">Linked cases</h3>' + brief.linked.map(link => {
    const shared = link.shared.map(s => '<li><strong>' + safe(s.kind.replace('_', ' ') + ' ' + s.value) + '</strong> · ' + safe(s.match) +
      (s.kind === 'vehicle' ? '<div class="link-sources">' +
        '<div><small>In this case</small><p dir="auto">' + safe(s.quote_here || '') + '</p>' +
        (s.here ? '<a class="button secondary" href="' + passageUrl(id, s.here) + '">View original line</a>' : '') + '</div>' +
        '<div><small>In ' + safe(link.title) + '</small><p dir="auto">' + safe(s.quote_there || '') + '</p>' +
        (s.there ? '<a class="button secondary" href="' + passageUrl(link.case_id, s.there) + '">View original line</a>' : '') + '</div></div>' : '') +
      '</li>').join('');
    const d = link.decision;
    return '<div class="notice info link-card"><p><a href="#overview/' + safe(link.case_id) + '"><strong>' + safe(link.title) + '</strong></a> · ' +
      safe(link.sections.join(', ')) + '</p><ul>' + shared + '</ul>' +
      '<p class="hint">A shared registration or phone number shows the identifier matches. It does not show who was using it.</p>' +
      (d ? '<p><span class="status ' + (d.relevance === 'follow_up' ? 'clarify' : 'pass') + '">' + safe(labels[d.relevance]) + '</span> ' +
        safe(d.officer + ': ' + d.reason) + ' <small>' + safe(timestamp(d.created_at)) + '</small></p>' : '') +
      '<details class="fold"><summary>' + (d ? 'Change the decision' : 'Record whether this link matters') + '</summary>' +
      '<form data-form="link" data-url="/api/cases/' + safe(id) + '/links" data-other="' + safe(link.case_id) + '">' +
      (d ? hiddenInput('previous_id', d.id) : '') +
      '<div class="field-grid">' + (officer ? hiddenInput('officer', officer) :
        '<label class="field">Officer name or ID<input name="officer" maxlength="100" required></label>') +
      '<label class="field">Does it warrant follow-up?<select name="relevance"><option value="follow_up">Yes, follow up</option>' +
      '<option value="not_relevant">No, not relevant</option><option value="undecided">Not decided yet</option></select></label></div>' +
      '<label class="field">Why?<textarea name="reason" maxlength="1000" rows="2" required></textarea></label>' +
      '<p class="form-error" role="alert" hidden></p><button class="button" type="submit">Save decision</button></form></details></div>';
  }).join('') + '</section>';
}

// ---------------------------------------------------------------- case-level re-review preview

function previewView(result, base, id) {
  const brief = result.brief;
  const changes = result.changes || [];
  const reasons = (result.review && result.review.reasons) || [];
  const moved = (result.reopen_detail || []);
  const held = (result.form_detail || []);
  const changed = changes.length || moved.length || held.length || result.previous_id === null ||
    (result.previous_version && result.previous_version !== brief.version);
  const kinds = {placeholder: 'Placeholders', historical_conflict: 'Identifiers that conflict with the earlier reading',
    document_conflict: 'Identifiers that differ inside the document', facts_coverage: 'Brief facts that may be incomplete',
    intake_status: 'Intake status that does not match'};
  const grouped = Object.entries(kinds).map(([code, label]) => [label, reasons.filter(r => r.code === code)]).filter(([, rows]) => rows.length);
  return '<div class="preview"><p><strong>' + safe(brief.field_count) + ' fields</strong> would be read' +
    (result.previous_version ? ' (the saved brief was read by ' + safe(result.previous_version) + ', this reader is ' + safe(brief.version) + ')' : '') + '.</p>' +
    (changes.length ? '<h4>Identifiers that differ from the saved brief</h4><div class="table-wrap"><table><thead><tr><th>Identifier</th><th>Saved brief</th><th>Re-read</th></tr></thead><tbody>' +
      changes.map(c => '<tr><td>' + safe(c.label) + '</td><td dir="auto">' + safe(c.before.join(', ') || '—') + '</td><td dir="auto">' +
        safe(c.after.join(', ') || '—') + '</td></tr>').join('') + '</tbody></table></div>' :
      '<p class="subtle">No identifier differs from the saved brief.</p>') +
    grouped.map(([label, rows]) => '<h4>' + safe(label) + ' (' + rows.length + ')</h4><ul class="review-list">' + rows.map(r =>
      '<li><strong>' + safe(r.label) + '</strong><p>' + safe(r.detail || '') + '</p>' + reasonSources(r, id) + '</li>').join('') + '</ul>').join('') +
    (moved.length ? '<h4>Lines that go back to the models (' + moved.length + ')</h4><p class="hint">The reader now sees words on these form lines that no field accounts for.</p><ul>' +
      moved.map(m => '<li>' + sourceLink(id, m.id, 'Line ' + m.id) + ' <span dir="auto" lang="gu">' + safe(m.excerpt) + '</span></li>').join('') + '</ul>' : '') +
    (held.length ? '<h4>Lines that would be read into fields (' + held.length + ')</h4><ul>' +
      held.map(m => '<li>' + sourceLink(id, m.id, 'Line ' + m.id) + ' ' + safe(m.reason) + '</li>').join('') + '</ul>' : '') +
    (changed ? '<form data-form="brief-rebuild" data-url="' + safe(base) + '/rebuild">' + hiddenInput('previous_id', result.previous_id) +
      '<p class="form-error" role="alert" hidden></p><div class="actions"><button class="button secondary" type="submit">Apply updated brief</button>' +
      '<button class="button secondary" type="button" data-brief-preview-close>Close without saving</button></div></form>' :
      '<p class="subtle">Nothing would change.</p><button class="button secondary" type="button" data-brief-preview-close>Close</button>') + '</div>';
}

document.addEventListener('click', async event => {
  const close = event.target.closest('[data-brief-preview-close]');
  if (close) {
    close.closest('[data-brief-preview-result]').innerHTML = '';
    current.draft = false;
    return;
  }
  const button = event.target.closest('[data-brief-preview]');
  if (!button) return;
  const id = button.dataset.briefPreview;
  const base = '/api/cases/' + id + '/brief';
  const output = button.parentElement.querySelector('[data-brief-preview-result]');
  button.disabled = true;
  output.textContent = 'Reading the document again…';
  try {
    output.innerHTML = previewView(await request(base + '/preview'), base, id);
    current.draft = true;  // keep the page from redrawing over the preview while it is read
  } catch (error) {
    output.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
