'use strict';

const content = document.querySelector('#content');
const statusIndicator = document.querySelector('#system-status');
const toast = document.querySelector('#toast');
const labels = {pass: 'Checked', clarify: 'Needs review', needs_recheck: 'Needs recheck', unresolved: 'Left open', running: 'Checking', queued: 'Waiting',
  review: 'Checking', form: 'Form line', ocr_pending: 'Waiting for OCR'};
const layers = {L0: 'Text and format', L1: 'Numbers and key details', L2: 'Agreement in meaning', L3: 'Match with the original'};
const textCheckNames = {
  'Passage ID and output': 'Text is present', 'English and length': 'English text and length',
  'Protected values': 'Private details preserved', 'Values and roles': 'Numbers and dates',
  'Clock words': 'Times written in words', 'Police vocabulary': 'Police words kept',
  'Meaning markers': 'Denials, uncertainty and reported information',
  'Bidirectional equivalence': 'Same meaning both ways', 'English statement coverage': 'Statements included',
  'Source and English evidence coverage': 'Original wording covered', 'Factual ambiguity': 'Unclear wording',
  'Statement pairing': 'Matching statements', 'Bidirectional entailment': 'Same meaning both ways',
  'Statement count': 'Number of statements', 'Material slots': 'Key details match'
};
const reviewErrors = {
  'Record the answer and a corrected passage or confirmed language.': 'Add a short note and either choose the language or enter the corrected text.',
  'Record why the complainant is uncertain.': 'Tell us why you are leaving this open.',
  'The graph changed. Reload it before recording a decision.': 'The case has changed. Refresh it before saving your review.',
  'The passage changed. Reload it before recording a review.': 'This section has changed. Refresh it before saving your review.',
  'Only compatible entity types can be merged.': 'Choose two names for the same kind of thing, such as two names for one person.',
  'The quote, grounded fields and suspicion wording must remain faithful to the source.': 'Keep the detail consistent with the original text, including any uncertainty or suspicion.',
};
const languageNames = new Intl.DisplayNames(['en'], {type: 'language'});
const documentLanguages = ['en', 'hi', 'gu', 'bn', 'mr', 'pa', 'ur', 'ta', 'te', 'kn', 'ml', 'or', 'as', 'ne', 'mai', 'sa', 'sd', 'kok', 'mni', 'brx', 'doi', 'ks', 'sat', 'si', 'mul'];
let current = {key: '', signature: '', passage: '', draft: false};
let reportOrigin = null;
let toastTimer;
let workspaceSession;

const safe = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[char]));
const timestamp = value => new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'}).format(new Date(value));
const badge = status => '<span class="status ' + safe(status) + '">' + safe(labels[status] || status) + '</span>';
const metric = (label, value) => '<div class="metric"><span>' + safe(label) + '</span><strong>' + safe(value) + '</strong></div>';
const passageUrl = (documentId, passageId) => '#case/' + safe(documentId) + '/' + safe(passageId);
const needsIntake = passage => ['clarify', 'unresolved', 'needs_recheck'].includes(passage.status);
const excerpt = (value, limit = 105) => {
  const text = String(value || '').replace(/\s+/g, ' ').trim();
  return text.length > limit ? text.slice(0, limit - 1) + '…' : text;
};
const panel = (title, text, checked = false) => '<div class="text-panel ' + (checked ? 'checked' : '') +
  '"><h3>' + safe(title) + '</h3><p dir="auto">' + safe(text) + '</p></div>';

async function request(url, options) {
  const result = await fetch(url, options);
  if (!result.ok) {
    const error = await result.json().catch(() => ({}));
    const detail = typeof error.detail === 'string' ? error.detail : error.detail?.[0]?.msg;
    const message = (detail || 'The app could not finish. Try again.').replace(/^Value error, /, '');
    const known = Object.keys(reviewErrors).find(text => message.startsWith(text) && message !== text);
    throw new Error(reviewErrors[message] || (known ? reviewErrors[known] + message.slice(known.length) : message));
  }
  return result.json();
}

async function runCaseCommand(form, body, version) {
  const payload = JSON.stringify(body);
  const command = form.caseCommand?.payload === payload && form.caseCommand.version === version ? form.caseCommand :
    {id: crypto.randomUUID().replaceAll('-', ''), payload, version};
  form.caseCommand = command;
  const headers = {'Content-Type': 'application/json', 'Idempotency-Key': command.id};
  if (version) headers['If-Match'] = version;
  const job = await request(form.dataset.url, {method: 'POST', headers, body: payload});
  const button = form.querySelector('button[type=submit]');
  button.textContent = 'Waiting for checks…';
  while (form.isConnected) {
    const status = await request(job.status_url);
    if (status.status === 'failed') {
      delete form.caseCommand;
      throw new Error(status.error.detail);
    }
    if (status.status === 'complete') {
      delete form.caseCommand;
      return status;
    }
    await new Promise(resolve => setTimeout(resolve, 1200));
  }
  return {detached: true};
}

function notify(message) {
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 5000);
}

function route() {
  const hash = location.hash;
  const match = /^#(overview|brief|documents|case|graph|guidance|investigation|chargesheet|supervision|quality|questions|pipeline)\/([a-f0-9]{32})(?:\/([\w:.-]+))?$/.exec(hash);
  if (hash === '#pipeline') return {key: 'pipeline', view: 'pipeline', passage: ''};
  return {key: match ? match[2] : hash === '#new' ? 'new' : 'home', view: match?.[1] || 'home', passage: match?.[3] || ''};
}

async function refresh(force = false) {
  if (!workspaceSession) return;
  if (await refreshAccountWorkspace(force)) return;
  const {key, view, passage} = route();
  if (key !== current.key || view !== current.view) {
    // v3: never show the previous case under the new address while the new one loads.
    if (current.key && key !== current.key) content.innerHTML = '<p class="subtle">Loading the case…</p>';
    current = {key, view, signature: '', passage, draft: false};
  }
  if (current.routePassage !== passage) {
    current.routePassage = passage;
    current.passage = passage;
    current.focusTarget = passage;
    if (view === 'graph' && /^(claim|issue)-/.test(passage)) {
      const [type, ...id] = passage.split('-');
      current.graphSelection = {type, id: id.join('-')};
    }
  }
  const state = current;
  if (!force && (state.draft || view === 'quality' || (view === 'pipeline' && pipeReplay))) return;
  try {
    const url = key === 'home' || key === 'new' ? '/api/cases' :
      '/api/cases/' + key + (view === 'case' ? '' : '/' + view);
    const data = view === 'pipeline' ? {graph: await request('/api/pipeline'),
      status: key === 'pipeline' ? null : await request(url)} :
      view === 'brief' ? {translation: await request('/api/cases/' + key + '/translation'),
        brief: await request('/api/cases/' + key + '/brief').catch(() => null),
        // The evidence record is read-only here and optional: the brief still shows if it is unavailable.
        evidence: await request('/api/cases/' + key + '/evidence').catch(() => null)} :
      view === 'documents' ? {documents: await request('/api/cases/' + key + '/documents')} : await request(url);
    if (view === 'investigation') data.updates = await request(url + '/updates');
    if (view === 'guidance') {
      data.brief = await request('/api/cases/' + key + '/brief').catch(() => null);
      data.pipeline = await request('/api/cases/' + key + '/pipeline').catch(() => null);  // an earlier step may block
    }
    // The complaint text names the brief field each form line was read into (statements have no brief).
    if (view === 'case' && !data.parent_case) data.brief = await request('/api/cases/' + key + '/brief').catch(() => null);
    if (view === 'overview') {
      data.pipeline = await request('/api/cases/' + key + '/pipeline');
      data.brief = await request('/api/cases/' + key + '/brief').catch(() => null);
      data.translation = await request('/api/cases/' + key + '/translation').catch(() => null);
    }
    if (state !== current || key !== route().key || view !== route().view || passage !== route().passage || (!force && state.draft)) return;
    const signature = JSON.stringify(data);
    if (!force && signature === state.signature) return;
    // v3: keep updating while the officer reads. Only typing in a field pauses the refresh; open folds, the
    // focused control and the scroll position are restored after the new results are drawn.
    const typing = content.contains(document.activeElement) && document.activeElement.matches('input, textarea, select');
    if (!force && typing) return;
    const keep = !force && state.signature ? keepPlace() : null;
    state.signature = signature;
    state.data = data;
    const page = Array.isArray(data) ? dashboard(data, key === 'new') :
      view === 'pipeline' ? pipelineGraphView(data.graph, data.status) :
      view === 'overview' ? overviewView(data, key) :
      view === 'brief' ? caseEnglishView(data, key) : view === 'documents' ? documentsView(data, key) :
      view === 'graph' ? graphView(data) : view === 'guidance' ? guidanceView(data, key) :
      view === 'investigation' ? investigationView(data, key) : view === 'chargesheet' ? chargesheetView(data, key) :
      view === 'supervision' ? supervisionView(data, key) :
      view === 'quality' ? qualityView(data, key) : view === 'questions' ? questionsView(data, key) : caseView(data);
    const rootId = view === 'case' ? data.parent_case || key : key;
    const backToReport = reportOrigin?.id === rootId && reportOrigin.href === location.hash && view !== 'chargesheet' ?
      '<p class="actions"><a href="#chargesheet/' + safe(rootId) + '/report-evidence">Back to report readiness</a></p>' : '';
    content.innerHTML = (Array.isArray(data) || key === 'pipeline' ? '' : workspaceSession.principal?.role === 'legal' ?
      legalCaseNavigation(rootId) : caseNavigation(rootId, view)) + backToReport + page;
    if (workspaceSession.principal?.role === 'legal') {
      content.querySelectorAll('form[data-form]').forEach(form => {
        const action = form.dataset.action;
        if (!['approve', 'checklist', 'expert-audit', 'decision', 'filing', 'follow_up', 'step', 'applicability'].includes(action)) form.remove();
        if (action === 'step') {
          form.querySelectorAll('option').forEach(option => {
            if (['in_progress', 'submitted', 'blocked', 'pending'].includes(option.value)) option.remove();
          });
        }
      });
    }
    prepareReviewForms();
    fillOfficerName();
    if (keep) restorePlace(keep);
    if (state.focusTarget) {
      const target = state.focusTarget;
      const node = view === 'graph' ? document.getElementById('case-evidence') :
        document.getElementById(target) || [...content.querySelectorAll('[data-step], [data-field-id]')]
          .find(element => element.dataset.step === target || element.dataset.fieldId === target);
      if (node) {
        if (node.matches('details')) node.open = true;
        const fold = node.parentElement.closest('details');
        if (fold) fold.open = true;
        node.tabIndex = -1;
        node.focus({preventScroll: true});
        node.scrollIntoView({block: 'start'});
      }
      state.focusTarget = '';
    }
    content.setAttribute('aria-busy', 'false');
    document.querySelector('#breadcrumb').textContent = key === 'new' ? 'New complaint' :
      caseStages.find(([stage]) => stage === view)?.[1] || 'Cases';
    document.querySelector('#nav-cases').classList.toggle('active', key !== 'new' && key !== 'pipeline');
    document.querySelector('#nav-new').classList.toggle('active', key === 'new');
    document.querySelector('#nav-pipeline').classList.toggle('active', key === 'pipeline');
  } catch (error) {
    if (state !== current) return;
    content.setAttribute('aria-busy', 'false');
    content.innerHTML = '<p class="notice" role="alert">' + safe(error.message) + '</p><a class="back" href="#">← Back to complaints</a>';
  }
}

function foldKey(details, index) {
  return (details.querySelector('summary')?.textContent || '').trim().slice(0, 60) + '#' + index;
}

function keepPlace() {
  const folds = [...content.querySelectorAll('details')];
  const focused = document.activeElement && content.contains(document.activeElement) ?
    (document.activeElement.getAttribute('href') || document.activeElement.dataset.passage || document.activeElement.textContent.trim().slice(0, 40)) : null;
  return {open: new Set(folds.map((d, i) => d.open ? foldKey(d, i) : null).filter(Boolean)),
    closed: new Set(folds.map((d, i) => d.open ? null : foldKey(d, i)).filter(Boolean)), scroll: window.scrollY, focused};
}

function restorePlace(keep) {
  content.querySelectorAll('details').forEach((d, i) => {
    const key = foldKey(d, i);
    if (keep.open.has(key)) d.open = true;
    else if (keep.closed.has(key)) d.open = false;
  });
  if (keep.focused) {
    const target = [...content.querySelectorAll('a, button')].find(el => (el.getAttribute('href') || el.dataset.passage ||
      el.textContent.trim().slice(0, 40)) === keep.focused);
    target?.focus({preventScroll: true});
  }
  window.scrollTo(0, keep.scroll);
}

const complaintFileTypes = '.pdf,.docx,.doc,.txt,.jpg,.jpeg,.png';

function uploadCard() {
  return '<section class="card"><div class="card-title"><h2>New complaint</h2>' +
    '<p>Upload a complaint document, scan or photo.</p></div><div class="card-body">' +
    '<form data-form="upload"><label class="field">Complaint document' +
    '<input name="file" type="file" accept="' + complaintFileTypes + '" multiple required><small>PDF, Word, TXT, JPG or PNG · Up to 10 MB each · ' +
    'select several FIRs or chargesheets to open one case each</small></label>' +
    '<label class="field">Case reference <input name="case_ref" maxlength="100" placeholder="Optional, for example a station diary number"></label>' +
    documentStatusControl() + sourceLanguageControl() +
    '<details class="fold"><summary>If the person is with you</summary><div class="fold-body">' + statementDateControl() +
    '<div class="field-grid"><label class="field">Can you ask them questions now?<select name="mode"><option value="live">Yes, they are here</option>' +
    '<option value="deferred">No, follow up later</option></select></label>' +
    '<label class="field">Language for follow-up questions<select name="officer_language"><option value="en">English</option>' +
    '<option value="hi">हिन्दी</option><option value="gu">ગુજરાતી</option></select></label></div></div></details>' +
    '<p class="form-error" role="alert" hidden></p><button class="button" type="submit">Check complaint <span aria-hidden="true">→</span></button>' +
    '</form></div></section>';
}

// What the officer says this file is. Left on "not stated", nothing is recorded; the brief still shows what the
// document reads as, and the status can be changed later from the case brief.
function documentStatusControl() {
  return '<label class="field">What is this file?<select name="document_status"><option value="">Not stated</option>' +
    '<option value="complaint">Complaint (not yet an FIR)</option><option value="draft_fir">Draft FIR</option>' +
    '<option value="registered_fir">Registered FIR</option><option value="uncertain">I am not sure</option></select>' +
    '<small>Leave this if you are not sure. The app reads the document and will not change what it read.</small></label>';
}

function statementDateControl() {
  return '<label class="field">Date the statement was made <input type="date" name="statement_date">' +
    '<small>Optional. Use the date the person spoke or wrote, so the app can interpret words like “yesterday”.</small></label>';
}

function sourceLanguageControl() {
  return '<label class="field">Document language<select name="source_language"><option value="">Detect automatically</option>' +
    ['en', 'hi', 'gu', 'mr', 'bn', 'as', 'pa', 'ta', 'te', 'kn', 'ml', 'or', 'ne', 'ur',
     'kok', 'mai', 'sa', 'sd', 'ks', 'doi', 'brx', 'mni', 'sat'].map(code =>
      '<option value="' + code + '">' + safe(languageNames.of(code)) + '</option>').join('') +
    '</select><small>For scans and photos, choose the language to help read the text.</small></label>';
}

function prettyFile(name) {
  return String(name || 'Case').replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
}

function dashboard(cases, isNew) {
  if (isNew) return '<a class="back" href="#">← Cases</a><div class="single-form">' + uploadCard() + '</div>';
  const ordered = [...cases].sort((a, b) => Number(Boolean(b.review || b.next_work)) - Number(Boolean(a.review || a.next_work)));
  const rows = ordered.map(item => {
    const brief = item.brief || {};
    const title = item.case_ref || brief.who || brief.title || prettyFile(item.filename);
    caseTitles[item.id] = title;
    const facts = [brief.kind_label, brief.offence, (brief.sections || []).join(', '), brief.station, brief.occurred].filter(Boolean).join(' · ');
    const waiting = item.review ? item.review + (item.review === 1 ? ' section to decide' : ' sections to decide') : '';
    const meta = [brief.who || brief.title ? item.filename : '', timestamp(item.received_at), waiting].filter(Boolean).join(' · ');
    return '<a class="case-row" href="#overview/' + safe(item.id) + '"><div><strong>' + safe(title) + '</strong>' +
      (facts ? '<small class="case-brief-line">' + safe(facts) + '</small>' : '') +
      '<small>' + safe(meta) + '</small></div>' +
      (workLabels[item.next_work] ? '<span class="status ' + (item.pending ? 'running' : 'clarify') + '">' +
        safe(workLabels[item.next_work]) + '</span>' : item.review || item.pending ? badge(item.review ? 'clarify' : 'running') :
        '<span class="status pass">Text checked</span>') + '</a>';
  }).join('');
  return '<div class="heading"><h1>Cases</h1><a class="button" href="#new">New complaint</a></div>' +
    '<section class="card" aria-label="Case list">' + (rows || '<div class="empty"><h2>No cases yet</h2>' +
      '<p>Start with a new complaint.</p></div>') + '</section>';
}

// A form line is badged with the brief field it was read into ("Crime number"), not a generic label.
function passageBadge(doc, p) {
  const items = doc.brief?.destinations?.[p.id];
  if (p.status !== 'form' || !items?.length) return badge(p.status);
  return '<span class="status form">' + safe(items[0].label + (items.length > 1 ? ' +' + (items.length - 1) : '')) + '</span>';
}

function caseView(doc) {
  const passages = doc.passages;
  const passed = passages.filter(p => p.status === 'pass').length;
  const review = passages.filter(needsIntake).length;
  const filter = current.passageFilter === 'all' || current.passageFilter === 'review' ? current.passageFilter :
    (review ? 'review' : 'all');
  const visible = filter === 'review' ? passages.filter(needsIntake) : passages;
  const selected = visible.find(p => p.id === current.passage) || visible.find(needsIntake) || visible[0];
  const base = '/api/cases/' + safe(doc.id);
  const who = personName(doc.brief?.fields?.complainant);
  caseTitles[doc.id] = doc.case_ref || who || prettyFile(doc.filename);
  return '<div class="heading"><div><h1>' +
    safe(caseTitles[doc.id]) + '</h1><p>' +
    safe(review ? review + (review === 1 ? ' section needs a decision' : ' sections need a decision') :
      doc.mode === 'live' ? 'The person can be asked now' : 'Follow up with the person later') + '</p></div>' +
    '<details class="fold page-tools"><summary>File and downloads</summary><div class="actions">' +
    '<button type="button" class="button secondary" data-case-refresh>Refresh</button>' +
    '<a class="button secondary" href="' + base + '/original">Original file</a>' +
    (passed ? '<a class="button secondary" download="spandan-checked.json" href="' + base + '/handoff' +
      (passed === passages.length ? '?finalize=true">Download checked text' : '">Download checked sections') + '</a>' : '') +
    '</div></details></div>' +
    nextAction(review ? 'Decide the sections that failed a check' : passed < passages.length ? 'The graph is still checking' : 'Accounts are next',
      review ? 'Checked sections stay out of the way. A draft is not used until it passes again.' :
        passed + ' of ' + passages.length + ' sections checked',
      !review && passed === passages.length ? caseAction('graph', doc.parent_case || doc.id, 'Open accounts') : '') +
    '<div class="review-layout"><section class="card"><div class="card-title"><h2>' +
    (filter === 'review' ? 'Needs a decision' : 'Complaint text') + '</h2>' +
    '<div class="review-filters">' + [['review', 'Needs a decision'], ['all', 'All sections']].map(([name, label]) =>
      '<button type="button" class="button secondary" data-passage-filter="' + name + '" aria-pressed="' +
      (filter === name) + '">' + label + '</button>').join('') + '</div></div><div class="passage-list">' +
    visible.map(p => '<button type="button" class="passage-button ' + (p.id === selected?.id ? 'selected' : '') +
      '" data-passage="' + safe(p.id) + '" aria-pressed="' + (p.id === selected.id) + '"><span><strong>' + safe(p.id) +
      '</strong><small class="passage-excerpt">' + safe(excerpt(p.source, 85)) + '</small></span>' + passageBadge(doc, p) + '</button>').join('') +
    '</div></section>' + (selected ? passageView(doc, selected, base) : '<p class="notice info">No sections need your review.</p>') + '</div>';
}

function passageView(doc, p, base) {
  const result = p.result;
  const attempt = result?.attempts?.at(-1);
  const meta = [p.page ? 'Page ' + p.page : '', result?.language && result.slot !== 'language' ?
    (p.language_override ? 'Language confirmed: ' : 'Language detected: ') + languageNames.of(result.language.language) : '',
    // v7.9: languages whose rule words are not native-speaker reviewed always come to the officer
    result?.language?.coverage && result.language.coverage.status !== 'reviewed' ?
    'Rule words for this language are ' + result.language.coverage.status + ', so an officer confirms every section' : ''].filter(Boolean);
  let section = '<section class="card" id="' + safe(p.id) + '"><div class="card-title"><h2>Section ' + safe(p.id) + ' ' + badge(p.status) + '</h2>' +
    (meta.length ? '<p>' + safe(meta.join(' · ')) + '</p>' : '') + reviewPager(doc, p) + '</div><div class="card-body">' +
    '<div class="comparison">' +
    (p.ocr && ['png', 'jpg', 'jpeg'].includes(doc.format) && workspaceSession.principal?.role !== 'legal' ?
      '<div class="text-panel"><h3>Original image</h3><a href="' + base + '/image" target="_blank" rel="noopener">' +
      '<img class="ocr-image" src="' + base + '/image" alt="Open the original complaint photo at full size"></a></div>' : '') +
    (p.ocr && doc.format === 'pdf' ?
      '<div class="text-panel"><h3>Original PDF page</h3><iframe class="doc-frame" title="Original PDF page" src="/api/cases/' +
      safe(doc.parent_case || doc.id) + '/documents/' + safe(doc.id) + '/file#page=' + safe(p.page) + '"></iframe></div>' : '') +
    panel(p.ocr ? 'OCR draft' : 'Original text', p.source || (p.status === 'ocr_pending' ?
      'This page is waiting for local OCR.' : 'No reliable draft was found. Enter the transcription from the original file.')) +
    (p.status === 'pass' && result?.checked_english && result.checked_english !== p.source ?
      panel('Checked English', result.checked_english, true) : '') +
    (p.status !== 'pass' && attempt?.translations?.A ?
      panel('Draft English · not verified yet', attempt.translations.A) : '') + '</div>';
  if (p.revision > 1 && p.effective_source !== p.source) {
    section += panel(p.ocr ? 'Text checked by the officer' : 'Text after your clarification', p.effective_source);
  }
  if (p.translation_reviews?.length) {
    section += '<details class="fold" open><summary>Translation review</summary>' +
      reviewHistory(p.translation_reviews) + '</details>';
  }
  const destinations = doc.brief?.destinations?.[p.id] || [];
  if (p.status === 'form') {
    section += '<div class="notice info"><strong>' + safe(destinations.length ? 'Read into: ' + destinations.map(d => d.label).join(', ') :
      'Read by rules, not translated') + '</strong>' + (destinations.length ? '<ul>' + destinations.map(d => '<li>' + safe(d.label) +
      (d.quotes?.length ? ': <span dir="auto" lang="gu">' + safe(d.quotes.join(' · ')) + '</span>' : '') + '</li>').join('') + '</ul>' :
      '<p>' + safe(result?.reason || '') + '</p>') +
      '<p>The models skip this line so they can spend their time on the narrative. Send it for translation if it holds ' +
      'more than those fields show.</p><button type="button" class="button secondary" data-include="' + base + '/passages/' +
      safe(p.id) + '/include">Translate and check this line</button></div>';
  } else if (doc.brief?.mixed?.[p.id]) {
    section += '<div class="notice info"><strong>Fields were read from this section, and the rest is still checked</strong><p>' +
      safe('Read into: ' + doc.brief.mixed[p.id].fields.join(', ') + '.') + '</p></div>';
  }
  if (p.status === 'queued' || p.status === 'running') {
    section += '<p class="notice info">The app is checking the complaint. You can read the sections it has already checked.</p>';
  }
  if (p.status === 'needs_recheck') {
    section += '<div class="notice"><p>The earlier English failed the current identifier or placeholder checks.</p>' +
      '<button type="button" class="button secondary" data-include="' + base + '/passages/' +
      safe(p.id) + '/include">Recheck this section</button></div>';
  }
  if ((p.status === 'clarify' || p.status === 'unresolved') && attempt) {
    section += problemView(p, result, attempt);
  }
  if (p.status === 'clarify' || p.status === 'unresolved') {
    const next = result.slot === 'transcription' ? 'Open the original file and compare this section line by line. Add any text the scan missed before continuing.' :
      result.slot === 'language' ? 'The app could not tell which language this section is in. Choose the language below.' :
      result.slot === 'service' ? 'The app could not finish checking this section. Use Try again to check it once more.' :
      'Leave this open if the English cannot be trusted. Change the original only when the page itself is wrong.';
    section += '<div class="notice"><strong>' + safe(p.status === 'unresolved' ? 'You left this open' : 'This section needs a decision') +
      '</strong><p>' + safe(next) + '</p>' + (result.slot === 'transcription' ?
        '<a class="button secondary" href="' + base + '/original">Download original</a>' : '') + '</div>' + reviewForm(doc, p, base);
  }
  if (attempt) {
    section += '<details class="fold"><summary>What the app checked</summary><div class="checks">' +
      Object.entries(layers).map(([layer, title]) => layerDetail(layer, title, attempt.checks)).join('') + '</div></details>';
    if (attempt.translations.A || attempt.translations.B) {
      section += '<details class="fold"><summary>English text used for the checks</summary><div class="comparison">' +
        panel('First version', attempt.translations.A || 'Unavailable') + panel('Second version', attempt.translations.B || 'Unavailable') + '</div></details>';
    }
  }
  section += '<details class="fold" data-history="' + base + '/passages/' + safe(p.id) + '/history"><summary>Technical history</summary>' +
    '<pre>Loading the record…</pre></details>';
  if (result) section += feedbackForm(p, base);
  return section + '</div></section>';
}

// v3: what went wrong, in plain words, with the two independent English versions open beside the original.
const checkProblems = {
  'Cross-translation consistency': 'The two independent translations do not mean the same thing.',
  'Bidirectional equivalence': 'The English and the original do not say the same thing in both directions.',
  'Bidirectional entailment': 'The English and the original do not say the same thing in both directions.',
  'Protected values': 'A name, number or identifier changed or went missing in the English.',
  'Local inference': 'The model\'s answer was cut off or unusable. Choose Try again.',
  'Values and roles': 'A number, date or amount differs between the original and the English.',
  'Meaning markers': 'A denial, an uncertainty ("I think", "not sure") or reported speech ("she told me") was lost or added.',
  'English statement coverage': 'Part of the original has no matching English statement.',
  'Source and English evidence coverage': 'Some words of the original are not covered by the English.',
  'Factual ambiguity': 'The wording is unclear enough that the meaning has to be confirmed.',
  'Statement count': 'The English has a different number of statements from the original.',
  'Material slots': 'A key detail (who, what, when, where) differs between the versions.',
  'English and length': 'The English is missing, too short or too long for the original.',
};

function reviewPager(doc, p) {
  const queue = doc.passages.filter(needsIntake);
  const index = queue.findIndex(item => item.id === p.id);
  if (index < 0 || queue.length < 2) return '';
  const prev = queue[index - 1];
  const next = queue[index + 1];
  return '<div class="pager">' +
    (prev ? '<button type="button" class="button secondary" data-passage="' + safe(prev.id) + '">Previous</button>' : '<span></span>') +
    '<span>' + (index + 1) + ' of ' + queue.length + '</span>' +
    (next ? '<button type="button" class="button secondary" data-passage="' + safe(next.id) + '">Next section</button>' : '<span>Last one</span>') +
    '</div>';
}

function inventedBlank(text) {
  return /\[[^\]]{0,60}\]|_{3,}|complainant.?s name|placeholder/i.test(text || '');
}

function problemView(p, result, attempt) {
  const failed = (attempt.checks || []).filter(check => !check.ok);
  const reasons = [...new Set(failed.map(check => {
    const name = check.name.replace(/^Path [AB] · /, '');
    if (name === 'Protected values') {
      const expected = check.expected || {}, observed = check.observed || {};
      const values = [...new Set([...Object.keys(expected), ...Object.keys(observed)])]
        .filter(token => (expected[token] || 0) !== (observed[token] || 0))
        .map(token => result.vault?.[token] || result.glossary?.[token] || token).filter(Boolean);
      if (values.length) return 'A number or identifier changed. Keep these exactly as in the original: ' +
        values.slice(0, 5).map(value => '“' + value + '”').join(', ') + '.';
    }
    return checkProblems[name] || (textCheckNames[name] || name) + ' did not pass.';
  }))];
  const t = attempt.translations || {};
  const versions = [t.A, t.B].filter(Boolean);
  const unsafe = versions.some(inventedBlank);
  const pick = versions.length ? '<div class="comparison versions">' + [t.A, t.B].map((text, i) => {
    if (!text) return '';
    const blocked = inventedBlank(text);
    return '<div class="text-panel' + (blocked ? ' draft-unsafe' : '') + '"><h3>English draft ' + (i + 1) + '</h3>' +
      '<p dir="auto">' + safe(text) + '</p>' +
      (blocked ? '<p class="hint">This draft invented a blank or a name. Do not use it.</p>' :
        '<button type="button" class="button secondary" data-use-version="' + i +
        '">Check this English against the original</button>') + '</div>';
  }).join('') + '</div>' : '';
  return '<div class="notice problem"><strong>What failed</strong>' +
    (reasons.length ? '<ul>' + reasons.map(r => '<li>' + safe(r) + '</li>').join('') + '</ul>' : '') +
    // The checker's own words name the exact phrase; the plain label above only names the kind of check.
    (result?.reason && !reasons.includes(result.reason) ? '<p>' + safe(result.reason) + '</p>' : '') +
    (unsafe ? '<p>An English draft added something that is not in the original. Leave the section open, or correct the original only if the page itself is wrong. The case will not use a draft that fails again.</p>' :
      versions.length ? '<p>Read the original. If one English draft says the same thing, send it back through the checks. It is not used until those checks pass.</p>' : '') +
    '</div>' + pick;
}

function layerDetail(layer, title, allChecks) {
  const checks = allChecks.filter(check => check.layer === layer);
  const state = checks.length ? checks.every(check => check.ok) ? 'pass' : 'clarify' : 'Not run';
  return '<details class="check"><summary>' + title + ' ' + badge(state) + '</summary>' +
    (checks.map(check => {
      const name = check.name.replace(/^Path [AB] · /, '');
      return '<p><strong>' + safe(textCheckNames[name] || name) + '</strong> · ' +
        (check.ok ? 'Passed' : 'Needs review') + '</p>';
    }).join('') || '<p>The app stopped at an earlier check.</p>') +
    '</details>';
}

function reviewForm(doc, p, base) {
  const retry = p.result.slot === 'service';
  const transcription = p.result.slot === 'transcription';
  const attempt = p.result?.attempts?.at(-1);
  const unsafe = [attempt?.translations?.A, attempt?.translations?.B].some(inventedBlank);
  const officer = workspaceSession.principal?.id;
  return '<form data-form="review" data-url="' + base + '/passages/' + safe(p.id) + '/review" data-revision="' + p.revision + '">' +
    '<div class="field-grid">' + (officer ? hiddenInput('officer', officer) : officerField()) +
    '<label class="field">What do you want to do?<select name="action">' +
    (retry ? '<option value="retry">Try again</option>' : '') +
    '<option value="unresolved"' + (unsafe ? ' selected' : '') + '>Leave open — do not use this section yet</option>' +
    '<option value="clarify"' + (unsafe ? '' : ' selected') + '>' +
    (transcription ? 'Check transcription' : 'Correct the original wording') + '</option></select></label></div>' +
    '<label class="field" data-actions="clarify unresolved choose">Why are you deciding this?' +
    '<textarea name="answer" maxlength="750" rows="2" required></textarea></label>' +
    '<label class="field" data-actions="clarify">What should the original section say?<textarea name="corrected_source" maxlength="750" rows="3" dir="auto" ' +
    (transcription ? 'required>' + safe(p.effective_source) + '</textarea><small>Save the full wording you checked against the original.</small>' :
      '>' + safe(p.effective_source) + '</textarea><small>Change the original only when the page itself is wrong. A bad English draft is handled above, and it is checked again before the case uses it.</small>') +
    '</label>' +
    '<label class="field" data-actions="clarify">Language of this section<select name="language"><option value="">Keep the current language</option>' +
    namedLanguages().map(code => '<option value="' + code + '"' + (code === p.language_override ? ' selected' : '') +
      '>' + safe(languageNames.of(code)) + '</option>').join('') + '</select></label>' +
    '<p class="form-error" role="alert" hidden></p><div class="actions"><button class="button" type="submit">Save review</button></div>' +
    '<p class="hint">' + (doc.mode === 'live' ? 'If the person is here, ask them before you change their words.' :
      'The person is not here. Leave the section open if you cannot confirm the words.') + '</p></form>';
}

function namedLanguages() {
  return documentLanguages.filter(code => {
    try {
      const name = languageNames.of(code);
      return name && name.toLowerCase() !== code.toLowerCase();
    } catch { return false; }
  });
}

function feedbackForm(p, base) {
  return '<details class="fold"><summary>Flag a problem or add a note</summary><form data-form="feedback" data-url="' + base +
    '/passages/' + safe(p.id) + '/feedback" data-revision="' + p.revision + '"><div class="field-grid">' +
    officerField() +
    '<label class="field">What happened?<select name="kind"><option value="possible_escape">The app may have checked this incorrectly</option>' +
    '<option value="false_alarm">This may have been flagged by mistake</option><option value="readback_conflict">The person disagrees with the text</option>' +
    '<option value="downstream_conflict">A case detail disagrees with the text</option><option value="audit_note">I want to leave a note</option></select></label></div>' +
    '<label class="field">Tell us what you noticed<textarea name="detail" maxlength="2000" required></textarea></label>' +
    '<p class="form-error" role="alert" hidden></p><div class="actions"><button class="button secondary" type="submit">Save feedback</button></div></form></details>';
}

content.addEventListener('input', event => {
  if (event.target.closest('form')) current.draft = true;
});

function syncReviewForm(form) {
  const action = form.elements.action.value;
  // Confirming the words as they stand needs no written reason: the confirmation is the reason. Any other choice does.
  if (form.dataset.form === 'decision' && form.elements.reason) {
    form.elements.reason.required = action !== 'confirm';
    form.elements.reason.placeholder = action === 'confirm' ? 'Optional' : '';
  }
  for (const group of form.querySelectorAll('[data-actions]')) {
    group.hidden = !group.dataset.actions.split(' ').includes(action);
    for (const control of group.querySelectorAll('input, select, textarea')) control.disabled = group.hidden;
  }
  form.querySelector('button[type=submit]').textContent = action === 'retry' ? 'Try again' :
    action === 'clarify' ? 'Save and check again' :
    action === 'choose' ? 'Send this English through the checks' :
    action === 'unresolved' ? 'Leave this open' :
    (form.dataset.recommend === action && form.dataset.recommendLabel) ||
    (action === 'confirm' ? 'Save this reading' : action === 'correct' ? 'Save the correction' : 'Save review');
}

function prepareReviewForms() {
  content.querySelectorAll('form[data-form="review"], form[data-form="decision"]').forEach(syncReviewForm);
}

content.addEventListener('change', event => {
  const upload = event.target.closest('form[data-form="upload"]');
  if (upload && event.target.type === 'file') {
    // Several files open one case each: say so on the button, and number a typed case reference per file.
    const count = event.target.files.length;
    upload.querySelector('button[type=submit]').innerHTML = count > 1
      ? 'Open ' + count + ' cases <span aria-hidden="true">→</span>' : 'Check complaint <span aria-hidden="true">→</span>';
    upload.elements.case_ref.placeholder = count > 1 ? 'Optional; numbered 1, 2, 3… for each file'
      : 'Optional, for example a station diary number';
    return;
  }
  const form = event.target.closest('form[data-form="review"], form[data-form="decision"]');
  if (!form) return;
  if (event.target.name === 'action' && form.dataset.recommendReason && form.elements.reason) {
    const reason = form.elements.reason;
    if (reason.value === form.dataset.recommendReason && event.target.value !== form.dataset.recommend) reason.value = '';
    if (!reason.value && event.target.value === form.dataset.recommend) reason.value = form.dataset.recommendReason;
  }
  if (event.target.name === 'field') updateCorrectionValue(form, event.target.value);
  if (event.target.name === 'action' || event.target.name === 'field') syncReviewForm(form);
});

content.addEventListener('click', event => {
  if (event.target.closest('[data-review-jump]')) {
    const queue = document.querySelector('#review-queue');
    queue?.focus({preventScroll: true});
    queue?.scrollIntoView({block: 'start'});
    return;
  }
  const use = event.target.closest('[data-use-version]');
  if (use) {
    const form = content.querySelector('form[data-form="review"]');
    if (form) {
      // Choosing a version keeps the original as the source. The checker verifies that English against it.
      const select = form.elements.action;
      if (![...select.options].some(option => option.value === 'choose')) {
        select.add(new Option('Check this English against the original', 'choose'));
      }
      let version = form.querySelector('input[name="version"]');
      if (!version) {
        version = Object.assign(document.createElement('input'), {type: 'hidden', name: 'version'});
        form.append(version);
      }
      version.value = Number(use.dataset.useVersion) ? 'B' : 'A';
      select.value = 'choose';
      syncReviewForm(form);
      form.elements.answer.value = 'Check English draft ' + (Number(use.dataset.useVersion) + 1) +
        ' against the original before the case uses it.';
      current.draft = true;
      form.scrollIntoView({block: 'center'});
      form.elements.answer.focus();
    }
    return;
  }
  const include = event.target.closest('[data-include]');
  if (include) {
    include.disabled = true;
    request(include.dataset.include, {method: 'POST'}).then(() => { notify('Sent for translation and checks.'); refresh(true); })
      .catch(error => { include.disabled = false; notify(error.message); });
    return;
  }
  const button = event.target.closest('[data-passage], [data-passage-filter], [data-case-refresh]');
  if (!button) return;
  if (current.draft && !window.confirm('Discard your unsaved changes?')) return;
  current.draft = false;
  if (button.dataset.passageFilter) current.passageFilter = button.dataset.passageFilter;
  else if (button.dataset.passage) current.passage = button.dataset.passage;
  refresh(true);
});

content.addEventListener('toggle', async event => {
  const details = event.target;
  if (!details.open || !details.dataset.history || details.dataset.loaded) return;
  const output = details.querySelector('pre');
  try {
    output.textContent = JSON.stringify(await request(details.dataset.history), null, 2);
    details.dataset.loaded = 'true';
  } catch (error) {
    output.textContent = error.message;
  }
}, true);

// v3: remember the officer name typed in demo mode, so every review form does not ask for it again.
function fillOfficerName() {
  let name = '';
  try { name = localStorage.getItem('spandan-officer') || ''; } catch { /* storage blocked */ }
  if (name) content.querySelectorAll('input[name="officer"]:not([type=hidden])').forEach(input => { if (!input.value) input.value = name; });
}

content.addEventListener('toggle', fillOfficerName, true);  // forms drawn later inside folds (review panels)
content.addEventListener('focusin', event => { if (event.target.name === 'officer') fillOfficerName(); });

content.addEventListener('submit', async event => {
  const form = event.target.closest('[data-form]');
  if (!form) return;
  event.preventDefault();
  const officer = form.querySelector('input[name="officer"]:not([type=hidden])');
  if (officer?.value) try { localStorage.setItem('spandan-officer', officer.value); } catch { /* storage blocked */ }
  // A form with several answer buttons (yes / no) sends the one that was clicked.
  const submit = event.submitter?.name ? event.submitter : form.querySelector('button[type=submit]');
  const errorOutput = form.querySelector('.form-error');
  const type = form.dataset.form;
  const data = new FormData(form, event.submitter?.name ? event.submitter : null);
  if (data.get('statement_date') === '') data.delete('statement_date');
  if (data.get('document_status') === '') data.delete('document_status');
  const originalButton = submit.innerHTML;
  if (type === 'upload' || type === 'witness' || form.dataset.action === 'statement') {
    submit.textContent = 'Reading document…';
  }
  errorOutput.hidden = true;
  submit.disabled = true;
  current.draft = true;
  try {
    if (type === 'supervision') {
      await submitSupervision(form, data);
      current.draft = false;
      await refresh(true);
      notify('Case review record saved.');
    } else if (type === 'chargesheet') {
      await submitChargesheet(form, data);
      current.draft = false;
      await refresh(true);
      notify('Police report record saved.');
    } else if (type === 'investigation') {
      const result = await submitInvestigation(form, data);
      if (result?.detached) return;
      current.draft = false;
      await refresh(true);
      notify('Investigation record saved.');
    } else if (type === 'guidance') {
      const result = await submitGuidance(form, data);
      if (result?.detached) return;
      current.draft = false;
      await refresh(true);
      notify(result.reason || 'Guidance record saved.');
    } else if (type === 'link') {
      await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...Object.fromEntries(data), other_case: form.dataset.other})});
      current.draft = false;
      await refresh(true);
      notify('Link decision saved.');
    } else if (type === 'brief-review') {
      await submitBriefReview(form, data);
      current.draft = false;
      await refresh(true);
      notify('Decision saved.');
    } else if (type === 'evidence-retry') {
      await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
      current.draft = false;
      await refresh(true);
      notify('Evidence extraction queued.');
    } else if (type === 'checklist') {
      await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(Object.fromEntries(data))});
      current.draft = false;
      await refresh(true);
      notify('Checklist updated.');
    } else if (type === 'intake-status') {
      await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({status: data.get('status'), officer: data.get('officer'), previous_id: data.get('previous_id') || null})});
      current.draft = false;
      await refresh(true);
      notify('Intake status saved.');
    } else if (type === 'brief-rebuild' || type === 'statement-date') {
      const body = Object.fromEntries(data);
      if (type === 'statement-date') {
        body.statement_date = body.statement_date || null;
        body.previous_date = body.previous_date || null;
      }
      await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body)});
      current.draft = false;
      await refresh(true);
      notify(type === 'statement-date' ? 'Statement date saved.' : 'Updated brief saved.');
    } else if (type === 'upload' && form.querySelector('input[type=file]').files.length > 1) {
      // v2: several FIRs or chargesheets at once, one case each. The brief of each is ready within a second.
      const files = [...form.querySelector('input[type=file]').files];
      let made = 0;
      const failed = [];
      const ref = (form.elements.case_ref.value || '').trim();
      for (const [index, file] of files.entries()) {
        const one = new FormData(form);
        one.set('file', file);
        one.set('case_ref', ref ? (ref + ' · ' + (index + 1)).slice(0, 100) : '');
        one.delete('statement_date');
        if (one.get('document_status') === '') one.delete('document_status');
        submit.textContent = 'Reading ' + (made + failed.length + 1) + ' of ' + files.length + '…';
        try { await request('/api/cases', {method: 'POST', body: one}); made++; } catch (error) { failed.push(file.name + ': ' + error.message); }
      }
      current.draft = false;
      location.hash = '';
      notify(made + ' cases added.' + (failed.length ? ' Not added: ' + failed.join('; ') : ''));
    } else if (type === 'upload' || type === 'witness') {
      const created = await request('/api/cases', {method: 'POST', body: data});
      current.draft = false;
      if (type === 'witness') {
        await refresh(true);
        notify('Witness statement added. The app will check it next.');
      } else {
        location.hash = 'overview/' + created.id;
        notify('Complaint added. The app will start checking it.');
      }
    } else {
      const body = {...Object.fromEntries(data), revision: Number(form.dataset.revision)};
      if (type === 'review' && body.action !== 'clarify') {
        body.corrected_source = '';
        body.language = '';
      }
      if (type === 'review' && body.action !== 'choose') delete body.version;
      if (type === 'decision') {
        delete body.revision;
        body.version = form.dataset.version;
        body.target = form.dataset.target;
        for (const field of ['field', 'value', 'other']) body[field] = body[field] || null;
        if (body.action === 'confirm' && !(body.reason || '').trim()) body.reason = 'The officer read the quoted words; they support this detail.';
        if (body.action === 'correct' && body.also_field) body.also = {[body.also_field]: body.also_value || ''};
        delete body.also_field;
        delete body.also_value;
        for (const name of Object.keys(body).filter(name => name.startsWith('add:'))) {  // v3: details of an added claim
          if (body.action === 'add' && body[name]) body.also = {...(body.also || {}), [name.slice(4)]: body[name]};
          delete body[name];
        }
        if (body.action === 'retry') body.reason = 'Asked the app to check this section again.';
      }
      if (type === 'decision') current.graphSelection = null;
      if (type === 'review' && current.data?.passages) {
        const queue = current.data.passages.filter(needsIntake);
        const index = queue.findIndex(item => item.id === current.passage);
        if (index >= 0 && queue[index + 1]) current.passage = queue[index + 1].id;
      }
      await request(form.dataset.url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      current.draft = false;
      await refresh(true);
      notify(body.action === 'retry' ? 'The app will check this section again.' :
        type === 'review' || type === 'decision' ? 'Review saved.' : 'Note saved.');
    }
  } catch (error) {
    errorOutput.textContent = error.message;
    errorOutput.hidden = false;
  } finally {
    submit.disabled = false;
    submit.innerHTML = originalButton;
  }
});

async function updateStatus() {
  if (!workspaceSession) return;
  if (workspaceSession.mode === 'pilot' && !workspaceSession.principal) {
    statusIndicator.classList.remove('ready');
    statusIndicator.lastChild.textContent = ' Sign in to continue';
    statusIndicator.removeAttribute('title');
    return;
  }
  try {
    const status = await request('/api/status');
    statusIndicator.classList.toggle('ready', status.ready);
    statusIndicator.lastChild.textContent = status.ready ? ' Ready to check' : ' Local checks unavailable';
    statusIndicator.title = [
      ...status.models.map(model => model.name + (model.ready ? ' ready' : ' unavailable')),
      status.nli ? 'Meaning checker ready' : 'Meaning checker unavailable',
      status.capabilities?.ocr ? 'OCR installed' : 'Manual transcription available',
      status.capabilities?.kb_configured ? 'Knowledge base configured' : 'Knowledge base unconfigured',
    ].join(' · ');
  } catch {
    statusIndicator.classList.remove('ready');
    statusIndicator.lastChild.textContent = ' App offline';
  }
}

window.addEventListener('hashchange', () => refresh(true));
content.addEventListener('click', event => {
  const link = event.target.closest('[data-report-blocker]');
  if (link) reportOrigin = {id: current.key, href: link.hash};
});
loadWorkspace();
setInterval(refresh, 1800);
setInterval(updateStatus, 12000);
