'use strict';

const roleLabels = {officer: 'Investigating officer', legal: 'Legal authority',
  translator: 'Translation reviewer', admin: 'Administrator', approver: 'Pilot approver'};
const roleTitle = role => roleLabels[role] || role;
const jsonRequest = (url, method, body) => request(url, {
  method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
});
const workspaceCard = (title, body) => '<section class="card"><div class="card-title"><h2>' +
  safe(title) + '</h2></div><div class="card-body">' + body + '</div></section>';
const formError = '<p class="form-error" role="alert" hidden></p>';
const submitButton = label => '<button class="button" type="submit">' + safe(label) + '</button>';
const passwordField = '<label class="field">Password<input type="password" name="password" minlength="12" maxlength="256" autocomplete="new-password" required></label>';

async function loadWorkspace() {
  try {
    workspaceSession = await request('/api/session');
    const principal = workspaceSession.principal;
    const role = principal?.role;
    const signedOut = workspaceSession.mode === 'pilot' && !principal;
    document.querySelector('#nav-cases').hidden = signedOut || role === 'admin';
    document.querySelector('#nav-new').hidden = signedOut || !!role && role !== 'officer';
    document.querySelector('#nav-kb').hidden = !['legal', 'approver'].includes(role);
    document.querySelector('#sign-out').hidden = !principal;
    document.querySelector('#workspace-role').textContent = role ? roleTitle(role).toUpperCase() : 'WORKSPACE';
    document.querySelector('#identity').textContent = principal ?
      [principal.id, principal.station].filter(Boolean).join(' · ') : 'LOCAL ONLY';
    await refresh(true);
    updateStatus();
  } catch (error) {
    content.textContent = error.message;
  }
}

const reviewFields = '<label class="field">Decision<select name="outcome"><option value="verified">Verified</option>' +
  '<option value="needs_correction">Needs correction</option></select></label>' +
  '<label class="field">Review note<textarea name="note" maxlength="2000" required></textarea></label>';
const hiddenInput = (name, value) => '<input type="hidden" name="' + safe(name) + '" value="' + safe(value) + '">';
const reviewHistory = rows => rows.map(row => '<p><strong>' + safe(row.outcome.replaceAll('_', ' ')) +
  '</strong> · ' + safe(row.reviewer + ' · ' + timestamp(row.created_at)) + '<br>' + safe(row.note) + '</p>').join('');

function legalCaseNavigation(id) {
  return '<nav class="case-nav" aria-label="Assigned case">' +
    [['guidance', 'Sections and FIR'], ['case', 'Source passages'], ['graph', 'Claims'], ['investigation', 'Investigation'],
      ['supervision', 'Report review and court'], ['chargesheet', 'Police report'],
      ['quality', 'Checks and questions']].map(([view, label]) =>
    '<a class="button secondary" href="#' + view + '/' + safe(id) + '">' + safe(label) + '</a>').join(' ') + '</nav>';
}

function assignedCases(rows, role) {
  const view = role === 'translator' ? 'translation' : 'guidance';
  return '<div class="heading"><h1>Assigned cases</h1></div>' +
    (rows.length ? rows.map(row => workspaceCard(row.case_ref || row.filename,
      '<a class="button secondary" href="#' + view + '/' + safe(row.id) + '">' +
      (role === 'translator' ? 'Review translations' : 'Review case') + '</a>')).join('') :
      '<p class="notice">Assigned cases appear here after the case owner grants access.</p>');
}

function adminView(rows) {
  const newAccount = '<form data-account-form="create"><div class="field-grid">' +
    '<label class="field">Account ID<input name="username" pattern="[A-Za-z0-9_.\\-]+" maxlength="100" required></label>' +
    '<label class="field">Role<select name="role"><option value="officer">Investigating officer</option>' +
    '<option value="legal">Legal authority</option><option value="translator">Translation reviewer</option>' +
    '<option value="admin">Administrator</option></select></label>' +
    '<label class="field" data-station>Police station ID<input name="station" maxlength="100" required></label>' +
    passwordField + '</div>' + formError + submitButton('Create account') + '</form>';
  const list = rows.map(row => '<details class="fold"><summary>' +
    safe([row.id, roleTitle(row.role), row.station, row.enabled ? 'Active' : 'Disabled'].filter(Boolean).join(' · ')) +
    '</summary>' + (row.managed && row.id !== workspaceSession.principal.id ?
      '<form data-account-form="enabled" data-id="' + safe(row.id) + '">' + hiddenInput('enabled', !row.enabled) +
      formError + submitButton(row.enabled ? 'Disable account' : 'Enable account') + '</form>' +
      '<form data-account-form="password" data-id="' + safe(row.id) + '">' + passwordField + formError +
      submitButton('Reset password') + '</form>' : '<p>' +
      (row.managed ? 'Another administrator can manage this account.' : 'Managed in the server configuration.') +
      '</p>') + '</details>').join('');
  return '<div class="heading"><h1>Account administration</h1></div>' + workspaceCard('Create an account', newAccount) +
    workspaceCard('Accounts', list);
}

function kbView(data) {
  const options = data.tables.map(table => '<option value="' + safe(table) + '"' + (table === data.table ? ' selected' : '') + '>' +
    safe(table.split('/').at(-1).replace('.jsonl', '').replaceAll('_', ' ')) + '</option>').join('');
  const filters = '<label class="field">Rule table<select id="kb-table">' + options + '</select></label>';
  const entries = data.entries.map(entry => {
    const links = entry.citations.map(ref => {
      const url = /^https?:\/\//i.test(ref.url) ? '<a href="' + safe(ref.url) +
        '" target="_blank" rel="noopener noreferrer">' + safe(ref.source_id) + '</a>' : safe(ref.source_id);
      return '<li>' + url + ' · ' + safe(ref.locator) + '</li>';
    }).join('');
    const {fingerprint, citations, reviews, sources, ...record} = entry;
    const body = Object.entries(record).filter(([key, value]) => !['id', 'title', 'status'].includes(key)
      && value != null && (!Array.isArray(value) || value.length)).map(([key, value]) =>
      '<div class="text-panel"><h3>' + safe(key.replaceAll('_', ' ')) + '</h3><p dir="auto">' +
      safe(typeof value === 'object' ? JSON.stringify(value, null, 2) : value) + '</p></div>').join('');
    return '<details class="fold"><summary>' + safe([entry.id, entry.title || entry.step || entry.element,
      entry.status].filter(Boolean).join(' · ')) + '</summary>' + body +
      '<h3>Sources</h3><ul>' + links + '</ul>' + reviewHistory(reviews) +
      '<form data-account-form="kb">' + hiddenInput('table', data.table) + hiddenInput('rule_id', entry.id) +
      hiddenInput('fingerprint', fingerprint) + reviewFields + formError + submitButton('Save legal review') + '</form></details>';
  }).join('');
  const pages = Math.max(1, Math.ceil(data.total / 20));
  const pageControl = '<p>Page ' + data.page + ' of ' + pages + '</p>' +
    (data.page > 1 ? '<button type="button" class="button secondary" data-kb-page="' + (data.page - 1) + '">Previous</button> ' : '') +
    (data.page < pages ? '<button type="button" class="button secondary" data-kb-page="' + (data.page + 1) + '">Next</button>' : '');
  return '<div class="heading"><h1>Knowledge base review</h1></div>' + workspaceCard(data.version,
    '<p>Review the rule against its sources. Decisions are recorded for release review.</p>' + filters +
    (entries || '<p>No entries in this table.</p>') + pageControl);
}

function translationView(entries, id) {
  return '<a href="#">← Assigned cases</a><div class="heading"><h1>Translation review</h1></div>' +
    entries.map(item => '<details class="fold"><summary>' + safe(
      (item.document_id === id ? 'Complaint' : 'Statement ' + item.document_id.slice(0, 8)) +
      ' · ' + item.id + (item.page ? ' · Page ' + item.page : '') +
      ' · Revision ' + item.revision + ' · ' + (labels[item.status] || item.status)) + '</summary>' +
      panel('Source text', item.effective_source) + (item.english ? panel('Checked English', item.english, true) : '') +
      Object.entries(item.candidates).map(([path, text]) => panel('Candidate ' + path, text)).join('') +
      reviewHistory(item.reviews) + (item.fingerprint ? '<form data-account-form="translation" data-id="' + safe(id) + '">' +
      hiddenInput('fingerprint', item.fingerprint) + hiddenInput('passage_id', item.id) +
      (item.english ? reviewFields : hiddenInput('outcome', 'needs_correction') +
        '<label class="field">Correction needed<textarea name="note" maxlength="2000" required></textarea></label>') +
      formError + submitButton('Save translation review') + '</form>' :
      '<p>Waiting for a translation result.</p>') + '</details>').join('');
}

let kbTable = 'law/provisions.jsonl';
let kbPage = 1;
let accountRefresh = 0;

async function refreshAccountWorkspace(force) {
  const hash = location.hash;
  const role = workspaceSession.principal?.role;
  const signedOut = workspaceSession.mode === 'pilot' && !role;
  const translation = /^#translation\/([a-f0-9]{32})$/.exec(hash);
  const kb = hash === '#kb' && ['legal', 'approver'].includes(role);
  if (!signedOut && !kb && role !== 'admin' && role !== 'translator' &&
      !(role === 'legal' && !['guidance', 'case', 'graph', 'investigation', 'supervision', 'chargesheet', 'quality'].includes(route().view))) return false;
  if (!force) return true;
  const generation = ++accountRefresh;
  try {
    let html, title;
    if (signedOut) {
      title = 'Sign in';
      html = workspaceCard('Sign in to SPANDAN', '<form data-account-form="login">' +
        '<label class="field">Account ID<input name="username" autocomplete="username" autocapitalize="none" spellcheck="false" required></label>' +
        '<label class="field">Password<input type="password" name="password" autocomplete="current-password" required></label>' +
        formError + submitButton('Sign in') + '</form>');
    } else if (kb) {
      title = 'Knowledge base';
      html = kbView(await request('/api/kb-review?table=' + encodeURIComponent(kbTable) + '&page=' + kbPage));
    } else if (role === 'admin') {
      title = 'Accounts';
      html = adminView(await request('/api/accounts'));
    } else if (role === 'translator' && translation) {
      title = 'Translation review';
      html = translationView(await request('/api/cases/' + translation[1] + '/translation-review'), translation[1]);
    } else {
      title = 'Assigned cases';
      html = assignedCases(await request('/api/cases'), role);
    }
    if (generation !== accountRefresh || hash !== location.hash) return true;
    content.innerHTML = html;
    document.querySelector('#breadcrumb').textContent = title;
  } catch (error) {
    if (generation === accountRefresh && hash === location.hash) {
      content.innerHTML = '<p class="notice" role="alert">' + safe(error.message) + '</p><a href="#">← Workspace</a>';
    }
  }
  content.setAttribute('aria-busy', 'false');
  return true;
}

document.addEventListener('change', event => {
  if (event.target.id === 'kb-table') {
    kbTable = event.target.value;
    kbPage = 1;
    refresh(true);
  }
  if (event.target.matches('[data-account-form="create"] select[name="role"]')) {
    const field = event.target.form.querySelector('[data-station]');
    field.hidden = event.target.value !== 'officer';
    field.querySelector('input').required = !field.hidden;
  }
});

document.addEventListener('click', async event => {
  if (event.target.matches('[data-kb-page]')) {
    kbPage = Number(event.target.dataset.kbPage);
    await refresh(true);
  }
  if (event.target.id === 'sign-out') {
    try {
      await request('/api/session', {method: 'DELETE'});
      location.hash = '';
      await loadWorkspace();
    } catch (error) {
      notify(error.message);
    }
  }
});

document.addEventListener('submit', async event => {
  const form = event.target;
  const action = form.dataset.accountForm;
  if (!action) return;
  event.preventDefault();
  const button = form.querySelector('button[type=submit]');
  const errorOutput = form.querySelector('.form-error');
  const body = Object.fromEntries(new FormData(form));
  errorOutput.hidden = true;
  button.disabled = true;
  try {
    if (action === 'login') {
      body.username = body.username.trim();
      if (!/^[A-Za-z0-9_.-]{1,100}$/.test(body.username)) {
        throw new Error('Enter the Account ID using letters, numbers, dots, underscores or hyphens.');
      }
      await jsonRequest('/api/session', 'POST', body);
      location.hash = '';
      await loadWorkspace();
      return;
    }
    if (action === 'create') {
      body.station = body.role === 'officer' ? body.station : null;
      await jsonRequest('/api/accounts', 'POST', body);
    } else if (action === 'kb') {
      await jsonRequest('/api/kb-review', 'POST', body);
    } else if (action === 'translation') {
      await jsonRequest('/api/cases/' + form.dataset.id + '/translation-review', 'POST', body);
    } else {
      if (action === 'enabled') body.enabled = body.enabled === 'true';
      await jsonRequest('/api/accounts/' + encodeURIComponent(form.dataset.id), 'PATCH', body);
    }
    await refresh(true);
    notify('Saved.');
  } catch (error) {
    errorOutput.textContent = error.message;
    errorOutput.hidden = false;
  } finally {
    button.disabled = false;
  }
});
