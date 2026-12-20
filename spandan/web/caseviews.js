'use strict';

// v3: the case brief with the whole case side by side in the original and English, and the uploaded documents.

const trustLabels = {
  checked: ['pass', 'Checked English'],
  draft: ['running', 'Draft English · not verified yet'],
  waiting: ['queued', 'Waiting for translation'],
  form: ['form', 'Form line · not translated'],
};

// v4: the exact brief fields a line was read into, with the words each came from, in place of a generic label.
function destinationList(p) {
  const items = p.destinations || [];
  if (!items.length) return '';
  return '<ul class="dest-list" aria-label="Brief fields read from this line">' + items.map(d => '<li><span class="dest">' + safe(d.label) +
    '</span>' + (d.quotes && d.quotes.length ? ' <q dir="auto" lang="gu">' + safe(excerpt(d.quotes[0], 80)) + '</q>' : '') + '</li>').join('') + '</ul>';
}

function englishCell(p, docId) {
  const [cls, label] = p.english_status === 'waiting' && p.status === 'unresolved' ?
    ['queued', 'No checked English'] : trustLabels[p.english_status] || trustLabels.waiting;
  const review = ['clarify', 'unresolved'].includes(p.status);
  const where = (p.destinations || []).map(d => d.label).join(', ');
  const body = p.english_status === 'form' ?
    (p.english ? '<p>' + safe(p.english) + '</p><p class="subtle">Read from the form, beside the Gujarati.</p>' :
      '<p class="subtle">' + safe(where ? 'Read into: ' + where + '. It is not translated.' :
        (p.reason || 'Read into the brief by rules.') + ' It is not translated.') +
      ' <a href="' + passageUrl(docId, p.id) + '">Open the line to send it for translation</a> if it says more.</p>') :
    p.english ? '<p dir="auto">' + safe(p.english) + '</p>' :
      '<p class="subtle">' + (review ? 'Open the passage for the review record.' :
        'The models have not reached this line yet.') + '</p>';
  return '<div class="tx-english ' + safe(p.english_status) + '"><span class="status ' + cls + '">' + safe(label) + '</span>' +
    (p.mixed ? ' <span class="status clarify" title="' + safe(p.mixed.reason) + '">Fields read · rest still checked</span>' : '') +
    (review ? ' <a class="status clarify" href="' + passageUrl(docId, p.id) + '">' +
      (p.status === 'unresolved' ? 'Left open by an officer →' : 'Needs your review →') + '</a>' : '') + body +
    (review && p.reason ? '<p class="warn">' + safe(p.reason) + '</p>' : '') + '</div>';
}

// One continuous text per document: the original and the English run side by side in reading order, each line keeps
// its number and the brief fields it fed, and the brief facts are marked where they begin and end.
function readerBlock(doc, p) {
  return '<div class="reader-block' + (p.brief_facts ? ' facts' : '') + (p.status === 'form' ? ' form' : '') + '" id="line-' + safe(doc.id) + '-' + safe(p.id) + '">' +
    '<div class="reader-original"><a class="tx-id" href="' + passageUrl(doc.id, p.id) + '" aria-label="Open line ' + safe(p.id) + '">' + safe(p.id) + '</a>' +
    (p.brief_facts ? '<span class="status form">Brief facts</span>' : '') +
    '<p dir="auto"' + (p.language && p.language !== 'mul' ? ' lang="' + safe(p.language) + '"' : '') + '>' + safe(p.effective_source || p.source) + '</p>' + destinationList(p) + '</div>' +
    '<div class="reader-english">' + englishCell(p, doc.id) + '</div></div>';
}

function englishReader(translation, id) {
  const docs = (translation && translation.documents) || [];
  if (!docs.length) return '';
  const all = docs.flatMap(d => d.passages);
  const counts = {checked: 0, draft: 0, waiting: 0, form: 0};
  all.forEach(p => { counts[p.english_status] = (counts[p.english_status] || 0) + 1; });
  const review = all.filter(p => p.status === 'clarify').length;
  const unresolved = all.filter(p => p.status === 'unresolved').length;
  const summary = '<p class="tx-summary">' + [
    counts.checked + (counts.checked === 1 ? ' line in checked English' : ' lines in checked English'),
    counts.draft ? counts.draft + (counts.draft === 1 ? ' in draft English' : ' in draft English') : '',
    counts.waiting ? counts.waiting + ' waiting' : '', counts.form ? counts.form + ' form lines read into brief fields' : '',
    review ? review + (review === 1 ? ' needs your review' : ' need your review') : '',
    unresolved ? unresolved + ' left open by an officer' : '',
  ].filter(Boolean).join(' · ') + '</p>';
  const sections = docs.map(doc => '<section class="card tx-doc"><div class="card-title"><h2>' +
    safe(doc.id === id ? 'Complaint' : 'Statement of ' + (doc.reporter || 'a witness')) + '</h2><p>' + safe(doc.filename) +
    ' · received ' + safe(timestamp(doc.received_at)) + ' · <a href="#documents/' + safe(id) + '">see the file</a></p></div>' +
    '<div class="card-body"><div class="reader" role="group" aria-label="Original and English, in reading order">' +
    '<div class="reader-head"><span>Original</span><span>English</span></div>' +
    doc.passages.map(p => readerBlock(doc, p)).join('') + '</div></div></section>').join('');
  return '<h2 class="section-heading" id="english">The case in English</h2>' +
    '<p class="hint">A line marked Draft English has not passed the checks. It is shown so you can see what the model wrote. It is not the case record.</p>' +
    summary + sections;
}

function caseEnglishView(data, id) {
  const docs = (data.translation && data.translation.documents) || [];
  const all = docs.flatMap(d => d.passages);
  const review = all.filter(p => p.status === 'clarify').length;
  const unresolved = all.filter(p => p.status === 'unresolved').length;
  const first = docs.flatMap(doc => doc.passages.map(p => ({...p, docId: doc.id})))
    .find(p => p.status === (review ? 'clarify' : 'unresolved'));
  return '<div class="heading"><div><h1>Brief and English</h1><p>Everything the case says, read from the form and translated line by line. ' +
    'Only lines marked <strong>Checked English</strong> have passed every check.</p></div></div>' +
    '<div class="actions">' + caseAction('brief', id + '/english', 'Read original and English') +
    (first ? caseAction('case', first.docId + '/' + first.id, review ? 'Open first issue' : 'Open first passage left open') : '') +
    '</div>' + briefView(data.brief, id, false, data.evidence) + englishReader(data.translation, id);
}

const kb = size => size > 1048576 ? (size / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(size / 1024)) + ' KB';

function documentsView(data, id) {
  const base = '/api/cases/' + safe(id);
  const docs = data.documents.documents.map(doc => {
    const url = base + '/documents/' + safe(doc.id) + '/file';
    const ext = doc.filename.split('.').pop().toLowerCase();
    const preview = ext === 'pdf' ? '<iframe class="doc-frame" src="' + url + '" title="' + safe(doc.filename) + '"></iframe>' :
      ['png', 'jpg', 'jpeg'].includes(ext) ? '<img class="doc-image" src="' + url + '" alt="' + safe(doc.filename) + '">' :
      '<pre class="doc-text" dir="auto">' + safe(doc.text) + '</pre>';
    return '<section class="card"><div class="card-title"><h2>' + safe(doc.role + (doc.reporter ? ' · ' + doc.reporter : '')) +
      '</h2><p>' + safe(doc.filename) + ' · ' + kb(doc.size) + ' · received ' + safe(timestamp(doc.received_at)) + '</p></div>' +
      '<div class="card-body"><div class="actions"><a class="button secondary" href="' + url + '" target="_blank" rel="noopener">Open in a new tab</a>' +
      '<a class="button secondary" href="' + base + '/documents/' + safe(doc.id) + '/file" download="' + safe(doc.filename) + '">Download</a>' +
      '<span class="subtle">SHA-256 <code>' + safe(doc.sha256.slice(0, 16)) + '…</code></span></div>' +
      (['docx', 'doc'].includes(ext) ? '<p class="hint">Word files cannot be shown in the browser. This is the text SPANDAN read from it; download the file to see the layout.</p>' : '') +
      '<details class="fold"><summary>Statement date · ' + safe(doc.statement_date || 'unknown') + '</summary>' +
      '<form data-form="statement-date" data-url="' + url.replace(/\/file$/, '/statement-date') + '">' +
      '<label class="field">Date the person made the statement<input type="date" name="statement_date" value="' +
      safe(doc.statement_date || '') + '"></label>' + hiddenInput('previous_date', doc.statement_date || '') +
      '<p class="form-error" role="alert" hidden></p><button class="button secondary" type="submit">Save statement date</button></form></details>' +
      '<details class="fold" open><summary>Preview</summary>' + preview + '</details></div></section>';
  }).join('');
  const evidence = data.documents.evidence;
  const exhibits = evidence.length ? '<section class="card"><div class="card-title"><h2>Investigation evidence</h2><p>Files added to investigation steps, with their custody trail on the Investigation tab.</p></div>' +
    '<div class="card-body"><div class="table-wrap"><table><thead><tr><th>File</th><th>Kind</th><th>Acquired</th><th>Source</th><th>Added by</th><th>SHA-256</th></tr></thead><tbody>' +
    evidence.map(e => '<tr><td><a href="/api/cases/' + safe(id) + '/investigation/evidence/' + safe(e.id) + '">' + safe(e.filename) + '</a></td><td>' +
      safe(e.kind) + '</td><td>' + safe(timestamp(e.acquired_at)) + '</td><td>' + safe(e.source) + '</td><td>' + safe(e.uploaded_by) +
      '</td><td><code>' + safe(e.sha256.slice(0, 12)) + '…</code></td></tr>').join('') + '</tbody></table></div></div></section>' : '';
  return '<div class="heading"><div><h1>Documents</h1><p>The files uploaded for this case, exactly as received.</p></div></div>' + docs + exhibits;
}
