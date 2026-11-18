'use strict';

// v2: the case brief, read by rules from the form header the moment the file arrives.

function personLine(person) {
  if (!person) return '';
  const extra = [person.rank || '', person.age ? person.age + ' yrs' : '', person.badge ? 'badge ' + person.badge : '',
    person.mobile ? 'mob. ' + person.mobile : '', person.wanted ? 'absconding' : ''].filter(Boolean).join(' · ');
  return '<span class="person"><strong>' + safe(person.name_latin || person.name) + '</strong> <span dir="auto" lang="gu">' +
    safe(person.name) + '</span>' + (extra ? '<small>' + safe(extra) + '</small>' : '') +
    (person.address ? '<small dir="auto">' + safe(person.address) + '</small>' : '') + '</span>';
}

function briefRow(label, value, field) {
  if (!value) return '';
  return '<div class="brief-row"><dt>' + safe(label) + '</dt><dd' +
    (field && field.quote ? ' title="Source: ' + safe(field.quote) + '"' : '') + '>' + value + '</dd></div>';
}

function briefView(brief, id) {
  if (!brief) return '';
  const f = brief.fields;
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
  const property = [...(f.vehicles || []).map(v => 'Vehicle ' + v.value), ...(f.chassis || []).map(v => 'Chassis ' + v),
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
    'source text it came from.' + (remaining ? ' <strong>' + safe(remaining) + '.</strong>' : '') + '</p></div>' +
    '<div class="card-body"><dl class="brief-grid">' +
    briefRow('Crime no.', safe(val('crime_number')), f.crime_number) +
    briefRow('Chargesheet no.', safe(val('chargesheet_number')), f.chargesheet_number) +
    briefRow('Police station', f.police_station ? safe(f.police_station.latin) + ' <span dir="auto">' +
      safe(val('police_station')) + '</span>' : '', f.police_station) +
    briefRow('Offence', safe([when(occurred), occurred.place_latin, occurred.distance_km ? occurred.distance_km +
      ' km from station' : '', occurred.beat ? occurred.beat + ' beat' : ''].filter(Boolean).join(' · ')), f.occurred) +
    briefRow('Reported', safe(when(reported)), f.reported) +
    briefRow('Complainant', list('complainant'), f.complainant) +
    briefRow('Accused', accusedHtml, f.accused) +
    briefRow('Witnesses', list('witnesses'), f.witnesses) +
    briefRow('Panch', list('panch'), f.panch) +
    briefRow('Registered by', list('registered_by'), f.registered_by) +
    briefRow('Investigating officer', list('investigated_by'), f.investigated_by) +
    briefRow('Property and identifiers', safe(property.join(' · ')), null) +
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
    (brief.linked && brief.linked.length ? '<div class="notice info"><strong>Linked cases</strong><ul>' +
      brief.linked.map(link => '<li><a href="#overview/' + safe(link.case_id) + '">' + safe(link.title) + '</a> · ' +
        safe(link.sections.join(', ')) + ' · shares ' +
        safe(link.shared.map(s => s.kind.replace('_', ' ') + ' ' + s.value).join(', ')) + '</li>').join('') +
      '</ul></div>' : '') +
    (skipped ? '<p class="hint">' + skipped + ' form lines are held in this brief and skip the models. ' +
      '<a href="#case/' + safe(id) + '">Open the text</a> to send any of them for translation.</p>' : '') +
    '</div></section>';
}
