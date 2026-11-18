'use strict';

const qualityStages = {
  intake: ['Complaint text', 'case'], claims: ['Claims and conflicts', 'graph'],
  sections: ['Legal sections', 'guidance'], fir: ['FIR draft', 'guidance'],
  investigation: ['Investigation tasks', 'investigation'], updates: ['Evidence updates', 'investigation'],
  report: ['Police report', 'chargesheet']
};
const qualityStates = {review: 'Needs review', stale: 'Recheck needed', checked: 'Checks clear',
  waiting: 'Awaiting this stage', ready_for_review: 'Ready for review', recorded: 'Recorded', approved: 'Approved'};
const qualityCategories = {missing_evidence: 'Missing evidence', irrelevant: 'Irrelevant answer',
  incorrect: 'Incorrect answer', unclear: 'Unclear answer'};

// Each open passage, claim or conflict links to the exact item where it is resolved.
const qualityRoutes = routes => guidanceList(routes.map(route => safe(route.message) +
  ' <a href="' + safe(route.href) + '">' + (route.role === 'system' ? 'View check' : 'Open item') + '</a>'));

function qualityView(data, id) {
  const base = '/api/cases/' + id + '/quality';
  const checks = Object.entries(data.checks).map(([key, check]) => {
    const [label, view] = qualityStages[key];
    const count = check.pending == null ? '' : ' · ' + check.pending +
      (check.total == null ? ' open' : ' of ' + check.total + ' open');
    return '<li><a href="#' + view + '/' + id + '">' + label + '</a> · ' +
      safe(qualityStates[check.status] + count) + '</li>';
  });
  const reasons = data.feedback.filter(item => item.outcome === 'needs_correction');
  const feedback = reasons.length ? workspaceCard('Answer corrections', guidanceList(reasons.map(item =>
    safe(data.topics[item.topic] + ' · ' + qualityCategories[item.category] + ' · ' + item.count)))) : '';
  const signals = data.signals.length ? workspaceCard('Reviewer findings', guidanceList(data.signals.map(item =>
    safe(item.stage + ' · ' + item.issue.replaceAll('_', ' ') + ' · ' + item.count + ' affected records')))) : '';
  return '<div class="heading"><h1>Checks and questions</h1></div>' +
    workspaceCard('Case verification', guidanceList(checks)) +
    (data.routes?.length ? workspaceCard('Open items on the timeline', qualityRoutes(data.routes)) : '') +
    workspaceCard('Ask about this case', '<form data-quality-form="question" data-url="' + base + '">' +
      '<label class="field">Question<select name="topic">' + Object.entries(data.topics).map(([key, label]) =>
        '<option value="' + safe(key) + '">' + safe(label) + '</option>').join('') + '</select></label>' +
      '<label class="field" data-quality-detail>Your question, or words to find in the checked evidence' +
      '<input name="detail" maxlength="240" required placeholder="For example: Who saw the man leave?"></label>' + formError + submitButton('Show answer') + '</form>' +
      '<div data-quality-answer aria-live="polite"></div>') + signals + feedback;
}

function renderQualityAnswer(response, question, base) {
  const title = {grounded: 'Answer', needs_review: 'Answer needs review', unavailable: 'Answer unavailable'};
  const sources = response.sources.map(source => source.quote ?
    (source.id && source.id.startsWith('E') ? '<strong>' + safe(source.id) + '</strong> ' : '') + '<a href="' + passageUrl(source.document_id, source.passage_id) + '">' + safe(source.quote) + '</a> · ' +
      safe(source.polarity + ' · ' + source.evidentiality) :
    safe([source.record, source.source_id, source.locator].filter(Boolean).join(' · ')));
  const corrections = response.corrections.map(row => safe(qualityCategories[row.category] + ' · ' + row.count));
  const routes = ['checks', 'report'].includes(question.topic) || response.status === 'needs_review' ? response.routes || [] : [];
  return '<h3>' + title[response.status] + '</h3>' + guidanceList(response.lines.map(safe)) +
    (sources.length ? '<h4>Sources</h4>' + guidanceList(sources) : '') +
    (routes.length ? '<h4>Open items on the timeline</h4>' + qualityRoutes(routes) : '') +
    (corrections.length ? '<h4>Reviewer feedback on this answer</h4>' + guidanceList(corrections) : '') +
    (current.data.feedback_enabled ? '<form data-quality-form="feedback" data-url="' + base + '">' +
      Object.entries({...question, fingerprint: response.fingerprint}).map(([key, value]) => hiddenInput(key, value)).join('') +
      '<label class="field">Rate this answer<select name="category"><option value="none">Helpful</option>' +
      Object.entries(qualityCategories).map(([key, label]) => '<option value="' + key + '">' + label +
      '</option>').join('') + '</select></label>' + formError + submitButton('Save feedback') + '</form>' : '');
}

document.addEventListener('change', event => {
  if (!event.target.matches('[data-quality-form="question"] select')) return;
  const field = event.target.form.querySelector('[data-quality-detail]');
  field.hidden = !['ask', 'evidence'].includes(event.target.value);
  const detail = field.querySelector('input');
  detail.required = !field.hidden;
  if (field.hidden) detail.value = '';
});

document.addEventListener('submit', async event => {
  const form = event.target;
  const action = form.dataset.qualityForm;
  if (!action) return;
  event.preventDefault();
  const base = form.dataset.url;
  const button = form.querySelector('button[type=submit]');
  const errorOutput = form.querySelector('.form-error');
  const body = Object.fromEntries(new FormData(form));
  const output = content.querySelector('[data-quality-answer]');
  button.disabled = true;
  errorOutput.hidden = true;
  if (action === 'question' && body.topic === 'ask') output.innerHTML = '<p class="notice info">Reading the checked evidence and drafting an answer with the local model…</p>';
  try {
    if (action === 'feedback') {
      await jsonRequest(base + '/feedback', 'POST', {...body, outcome: body.category === 'none' ? 'helpful' : 'needs_correction'});
      if (!form.isConnected) return;
      notify('Feedback saved.');
    }
    const question = {topic: body.topic, detail: body.detail};
    const result = await jsonRequest(base + '/question', 'POST', question);
    if (output.isConnected && form.isConnected) output.innerHTML = renderQualityAnswer(result, question, base);
  } catch (error) {
    errorOutput.textContent = error.message;
    errorOutput.hidden = false;
  } finally {
    button.disabled = false;
  }
});
