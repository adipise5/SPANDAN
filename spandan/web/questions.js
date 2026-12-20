'use strict';

// v7.3: one batched, pre-filled question card per case (spandan/questions.py). Nothing is pre-selected: each item
// needs its own decision, and a confirmed English is still checked against the original before it is used.
const questionSlots = {statement: 'Meaning', quantity: 'Numbers and amounts', service: 'Checks to retry',
  language: 'Language', length: 'Long passages', transcription: 'Scanned text', speaker: 'Who said it',
  polarity: 'Happened or not', evidentiality: 'Seen or heard', actor: 'Who did it', object: 'What was affected',
  time: 'Time', place: 'Place', certainty: 'Certainty', act: 'Action', manner: 'Manner', tense: 'Tense'};

function questionItem(item, index) {
  const name = suffix => 'q' + index + '-' + suffix;
  const candidates = item.candidates.map(candidate =>
    '<label class="choice"><input type="radio" name="' + name('version') + '" value="' + safe(candidate.version) + '">' +
    '<span><strong>' + (candidate.version === item.best ? 'Suggested English' : 'Second translation') +
    '</strong> ' + safe(candidate.english) + '</span></label>').join('');
  const defects = item.defects.length ? '<ul class="defects">' + item.defects.map(defect =>
    '<li>' + safe(defect.check) + ': ' + safe(defect.detail) + '</li>').join('') + '</ul>' : '';
  const actions = [['', 'Decide later'], ...(item.candidates.length && item.slot !== 'service' ?
    [['confirm', 'The selected English matches the highlighted original']] : []),
    ['clarify', 'Correct the original or confirm the language'], ['unresolved', 'The complainant is unsure'],
    ...(item.slot === 'service' ? [['retry', 'Retry the checks']] : [])];
  return '<fieldset class="question-item" data-question="' + index + '" data-document="' + safe(item.document_id) +
    '" data-passage="' + safe(item.passage_id) + '" data-revision="' + item.revision + '">' +
    '<legend>' + safe(item.reporter ? 'Statement of ' + item.reporter : item.document) + ' · ' + safe(item.passage_id) +
    (item.span.page ? ' · page ' + item.span.page : '') + '</legend>' +
    '<p><strong>' + safe(item.question) + '</strong></p>' + (item.reason ? '<p class="subtle">' + safe(item.reason) + '</p>' : '') +
    '<blockquote class="source-span">' + safe(item.span.before) + '<mark>' + safe(item.span.text) + '</mark>' +
    safe(item.span.after) + '</blockquote>' +
    (item.repair_rounds ? '<p class="subtle">The writer tried ' + item.repair_rounds + ' repair round(s); these problems remain:</p>' : '') +
    defects + candidates +
    (item.reference_english ? '<p class="subtle">Dedicated translation model (for comparison only): ' +
      safe(item.reference_english) + '</p>' : '') +
    '<label class="field">Decision<select name="' + name('action') + '">' + actions.map(([value, label]) =>
      '<option value="' + value + '">' + safe(label) + '</option>').join('') + '</select></label>' +
    '<label class="field">Note (required unless you confirm an English)<input name="' + name('answer') + '" maxlength="2000"></label>' +
    '<label class="field">Corrected original (only to correct the source)<textarea name="' + name('corrected') + '" rows="2">' +
    '</textarea></label>' +
    '<p class="subtle">Checked by layers: ' + safe(item.checked_by.join(', ') || 'none yet') + '</p></fieldset>';
}

function questionsView(data, id) {
  if (!data.total) {
    return '<div class="heading"><h1>Questions for this case</h1></div>' +
      workspaceCard('Nothing to answer', '<p>No passage is waiting for you. Checks repaired or passed everything so far.</p>');
  }
  let index = 0;
  const groups = data.groups.map(group => workspaceCard((questionSlots[group.slot] || group.slot) + ' · ' + group.items.length,
    group.items.map(item => questionItem(item, index++)).join(''))).join('');
  return '<div class="heading"><h1>Questions for this case</h1><p class="subtle">' + data.total + ' item(s): ' +
    data.clicks + ' can be confirmed with a click, ' + data.typed + ' need a typed answer.</p></div>' +
    '<form data-questions-form data-url="/api/cases/' + safe(id) + '/questions/answers">' + officerField() + groups +
    formError + submitButton('Send these answers') + '</form>';
}

document.addEventListener('submit', async event => {
  const form = event.target.closest('[data-questions-form]');
  if (!form) return;
  event.preventDefault();
  const error = form.querySelector('.form-error');
  const answers = [...form.querySelectorAll('[data-question]')].map(fieldset => {
    const get = suffix => fieldset.querySelector('[name="q' + fieldset.dataset.question + '-' + suffix + '"]' +
      (suffix === 'version' ? ':checked' : ''))?.value || '';
    const action = get('action');
    if (!action) return null;
    const answer = {document_id: fieldset.dataset.document, passage_id: fieldset.dataset.passage,
      revision: Number(fieldset.dataset.revision), action, answer: get('answer')};
    if (action === 'confirm') answer.version = get('version') || null;
    if (action === 'clarify') answer.corrected_source = get('corrected');
    return answer;
  }).filter(Boolean);
  if (!answers.length) {
    error.textContent = 'Choose a decision for at least one item.';
    error.hidden = false;
    return;
  }
  try {
    const officer = form.querySelector('[name="officer"]').value;
    const result = await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({officer, answers})});
    const failed = result.results.filter(item => !item.ok);
    error.hidden = !failed.length;
    error.textContent = failed.map(item => item.passage_id + ': ' + item.error).join(' ');
    notify(result.applied + ' answer(s) recorded. The checks run again on each one.');
    if (!failed.length) refresh(true);
  } catch (problem) {
    error.textContent = problem.message;
    error.hidden = false;
  }
});
