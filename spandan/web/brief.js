'use strict';

// v2: the case brief, read by rules from the form header the moment the file arrives.

function personLine(person) {
  if (!person) return '';
  const extra = [person.rank || '', person.age ? person.age + ' yrs' : '', person.badge ? 'badge ' + person.badge : '',
    person.mobile ? 'mob. ' + person.mobile : '', person.occupation, person.wanted ? 'absconding' : ''].filter(Boolean).join(' · ');
  return '<span class="person"><strong>' + safe(person.name_latin || person.name) + '</strong> <span dir="auto" lang="gu">' +
    safe(person.name) + '</span>' + (extra ? '<small>' + safe(extra) + '</small>' : '') +
    (person.address ? '<small dir="auto">' + safe(person.address) + '</small>' : '') + '</span>';
}

let briefSourceLink = () => '';

function briefRow(label, value, field, key) {
  if (!value) return '';
  return '<div class="brief-row"><dt>' + safe(label) + '</dt><dd' +
    (field && field.quote ? ' title="Source: ' + safe(field.quote) + '"' : '') + '>' + value + briefSourceLink(key) + '</dd></div>';
}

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

function briefView(brief, id, compact = false) {
  if (!brief) return '';
  const f = brief.fields;
  const located = brief.passages || {};
  briefSourceLink = key => key && located[key] ? ' <a class="source-link" href="' + passageUrl(id, located[key]) +
    '" title="Open the line this was read from">source</a>' : '';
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
  const facts = val('brief_facts');
  const skipped = Object.keys(brief.skip || {}).length;
  return '<section class="card brief" aria-label="Case brief"><div class="card-title"><h2>Case brief <span class="status pass">' +
    safe(kind) + '</span></h2><p>Read from the form by rules in under a second, before any model runs. Hover a value to see the ' +
    'source text it came from, or use its source link to open the exact line.' +
    (remaining ? ' <strong>' + safe(remaining) + '.</strong>' : '') +
    (compact ? ' <a href="#brief/' + safe(id) + '">Read the whole case in English →</a>' : '') + '</p></div>' +
    '<div class="card-body">' + (brief.can_rebuild ? '<details class="fold"><summary>Review updated form extraction</summary>' +
      '<button type="button" class="button secondary" data-brief-preview="' + safe(id) + '">Preview changes</button>' +
      '<div role="status" data-brief-preview-result></div></details>' : '') + '<dl class="brief-grid">' +
    briefRow('Crime no.', safe(val('crime_number')), f.crime_number, 'crime_number') +
    briefRow('Chargesheet no.', safe(val('chargesheet_number')), f.chargesheet_number) +
    briefRow('Police station', f.police_station ? safe(f.police_station.latin) + ' <span dir="auto">' +
      safe(val('police_station')) + '</span>' : '', f.police_station, 'police_station') +
    briefRow('Offence', safe([when(occurred), occurred.place_latin, occurred.distance_km ? occurred.distance_km +
      ' km from station' : '', occurred.beat ? occurred.beat + ' beat' : ''].filter(Boolean).join(' · ')), f.occurred, 'occurred') +
    briefRow('Reported', safe(when(reported)), f.reported, 'reported') +
    briefRow('Complainant', list('complainant'), f.complainant, 'complainant') +
    briefRow('Accused', accusedHtml, f.accused, 'accused') +
    briefRow('Witnesses', list('witnesses'), f.witnesses) +
    briefRow('Panch', list('panch'), f.panch) +
    briefRow('Registered by', list('registered_by'), f.registered_by, 'registered_by') +
    briefRow('Investigating officer', list('investigated_by'), f.investigated_by, 'investigated_by') +
    briefRow('Property and identifiers', [vehicleLinks, safe(property.join(' · '))].filter(Boolean).join(' · '), null) +
    '</dl>' +
    (facts ? '<div class="comparison">' + panel('Brief facts (original)', facts) +
      (brief.brief_facts_english ? panel('Brief facts (checked English)', brief.brief_facts_english, true) :
        '<div class="text-panel"><h3>Brief facts in English</h3><p>Being translated and checked.</p></div>') + '</div>' : '') +
    (sections ? '<h3 class="brief-heading">Sections cited</h3><div class="table-wrap"><table class="brief-sections"><thead><tr>' +
      '<th>Section</th><th>Offence</th><th>Punishment</th><th>Classification</th><th>Triable by</th></tr></thead><tbody>' +
      sections + '</tbody></table></div><p class="hint">From the draft KB (pending legal review). Section analysis on the ' +
      'FIR tab checks each element against the evidence.</p>' : '') +
    (brief.consistency && brief.consistency.length ? '<div class="notice"><strong>Check these on the form</strong><ul>' +
      brief.consistency.map(item => '<li>' + safe(item) + '</li>').join('') + '</ul></div>' : '') +
    (brief.missing && brief.missing.length ? '<div class="notice"><strong>Not found on this ' + safe(kind) + '</strong><ul>' +
      brief.missing.map(item => '<li>' + safe(item) + '</li>').join('') +
      '</ul><p>Check the original; the reader may have missed an unusual layout.</p></div>' : '') +
    (brief.checklist && brief.checklist.length ? '<details class="fold" open><summary>Investigation checklist (' +
      brief.checklist.length + ')</summary><ul class="checklist">' +
      brief.checklist.map(step => '<li>' + safe(step) + '</li>').join('') + '</ul></details>' : '') +
    linkedCasesView(brief, id) +
    (skipped ? '<p class="hint">' + skipped + ' form lines are held in this brief and skip the models. ' +
      '<a href="#case/' + safe(id) + '">Open the text</a> to send any of them for translation.</p>' : '') +
    '</div></section>';
}

document.addEventListener('click', async event => {
  const button = event.target.closest('[data-brief-preview]');
  if (!button) return;
  const base = '/api/cases/' + button.dataset.briefPreview + '/brief';
  const output = button.parentElement.querySelector('[data-brief-preview-result]');
  try {
    const result = await request(base + '/preview');
    output.innerHTML = '<p>' + safe(result.brief.field_count) + ' fields in the preview. ' +
      safe(result.reopen.length ? 'Send back for checking: ' + result.reopen.join(', ') + '.' :
        'No previously skipped passages need to be reopened.') + '</p>' +
      '<form data-form="brief-rebuild" data-url="' + safe(base) + '/rebuild">' +
      hiddenInput('previous_id', result.previous_id) + '<p class="form-error" role="alert" hidden></p>' +
      '<button class="button secondary" type="submit">Apply updated brief</button></form>';
  } catch (error) {
    output.textContent = error.message;
  }
});
