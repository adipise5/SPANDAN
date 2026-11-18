'use strict';

// v3: the case brief with the whole case side by side in the original and English, and the uploaded documents.

const trustLabels = {
  checked: ['pass', 'Checked English'],
  draft: ['running', 'Draft English · not verified yet'],
  waiting: ['queued', 'Waiting for translation'],
  form: ['form', 'Form line · read into the brief'],
};

function englishCell(p, docId) {
  const [cls, label] = p.english_status === 'waiting' && p.status === 'unresolved' ?
    ['queued', 'No checked English'] : trustLabels[p.english_status] || trustLabels.waiting;
  const review = ['clarify', 'unresolved'].includes(p.status);
  const body = p.english_status === 'form' ? '<p class="subtle">The brief above holds this line. Send it for translation from Complaint text if it says more.</p>' :
    p.english ? '<p dir="auto">' + safe(p.english) + '</p>' :
      '<p class="subtle">' + (review ? 'Open the passage for the review record.' :
        'The models have not reached this line yet.') + '</p>';
  return '<div class="tx-english ' + safe(p.english_status) + '"><span class="status ' + cls + '">' + safe(label) + '</span>' +
    (review ? ' <a class="status clarify" href="' + passageUrl(docId, p.id) + '">' +
      (p.status === 'unresolved' ? 'Left open by an officer →' : 'Needs your review →') + '</a>' : '') + body +
    (review && p.reason ? '<p class="warn">' + safe(p.reason) + '</p>' : '') + '</div>';
}

function caseEnglishView(data, id) {
  const docs = data.translation.documents;
  const all = docs.flatMap(d => d.passages);
  const counts = {checked: 0, draft: 0, waiting: 0, form: 0};
  all.forEach(p => { counts[p.english_status] = (counts[p.english_status] || 0) + 1; });
  const review = all.filter(p => p.status === 'clarify').length;
  const unresolved = all.filter(p => p.status === 'unresolved').length;
  const first = docs.flatMap(doc => doc.passages.map(p => ({...p, docId: doc.id})))
    .find(p => p.status === (review ? 'clarify' : 'unresolved'));
  const summary = '<p class="tx-summary">' + [
    counts.checked + ' lines in checked English', counts.draft ? counts.draft + ' in draft English' : '',
    counts.waiting ? counts.waiting + ' waiting' : '', counts.form ? counts.form + ' form lines in the brief' : '',
    review ? review + ' need your review' : '', unresolved ? unresolved + ' left open by an officer' : ''
  ].filter(Boolean).join(' · ') + '</p>';
  const sections = docs.map(doc => '<section class="card tx-doc"><div class="card-title"><h2>' +
    safe(doc.id === id ? 'Complaint' : 'Statement of ' + (doc.reporter || 'a witness')) + '</h2><p>' + safe(doc.filename) +
    ' · received ' + safe(timestamp(doc.received_at)) + ' · <a href="#documents/' + safe(id) + '">see the file</a></p></div>' +
    '<div class="card-body"><div class="tx-grid" role="table" aria-label="Original and English, line by line">' +
    '<div class="tx-row tx-head" role="row"><span role="columnheader">Line</span><span role="columnheader">Original</span><span role="columnheader">English</span></div>' +
    doc.passages.map(p => '<div class="tx-row" role="row"><a class="tx-id" role="cell" href="' + passageUrl(doc.id, p.id) + '">' + safe(p.id) +
      '</a><div class="tx-original" role="cell"><p dir="auto">' + safe(p.effective_source || p.source) + '</p></div><div role="cell">' +
      englishCell(p, doc.id) + '</div></div>').join('') + '</div></div></section>').join('');
  return '<div class="heading"><div><h1>Brief and English</h1><p>Everything the case says, read from the form and translated line by line. ' +
    'Only lines marked <strong>Checked English</strong> have passed every check.</p></div></div>' + summary +
    '<div class="actions">' + caseAction('brief', id + '/english', 'Read original and English') +
    (first ? caseAction('case', first.docId + '/' + first.id, review ? 'Open first issue' : 'Open first passage left open') : '') +
    '</div>' + briefView(data.brief, id) + '<h2 class="section-heading" id="english">The case in English</h2>' + sections;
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
