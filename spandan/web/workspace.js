'use strict';

const caseStages = [
  ['overview', 'Overview'], ['brief', 'Brief and English'], ['documents', 'Documents'], ['case', 'Complaint text'],
  ['graph', 'Accounts and timeline'], ['guidance', 'FIR'], ['investigation', 'Investigation'],
  ['chargesheet', 'Chargesheet'], ['supervision', 'Review and court'], ['quality', 'Checks and questions'],
  ['questions', 'Open questions'],
  ['pipeline', 'Pipeline'],
];

const workLabels = {
  review_text: 'Check the wording', review_accounts: 'Decide the accounts', wait_for_checks: 'Checking',
  retry_checks: 'Retry the checks',
  review_fir: 'Prepare the FIR', start_plan: 'Start the plan', work_investigation: 'Continue investigation',
  prepare_report: 'Prepare the report', check_report: 'Check the report', correct_report: 'Correct the report',
  revisit_report_evidence: 'Report needs evidence', supervisory_review: 'Supervisory review',
  court_follow_up: 'Court follow-up',
};

// The working path is the officer gates, in graph order. English, files and the LangGraph view stay one click away
// without sitting in the same row as the decision the officer has to make.
const caseSteps = [
  ['overview', 'Case'], ['case', 'Text'], ['graph', 'Accounts'], ['guidance', 'FIR'],
  ['investigation', 'Investigation'], ['chargesheet', 'Report'], ['supervision', 'Court'],
];
const caseMore = [
  ['brief', 'English'], ['documents', 'Files'], ['questions', 'Open questions'], ['quality', 'Questions'],
  ['pipeline', 'LangGraph'],
];

function rememberedOfficer() {
  try { return localStorage.getItem('spandan-officer') || ''; } catch { return ''; }
}

function officerField() {
  const officer = workspaceSession?.principal?.id;
  if (officer) return hiddenInput('officer', officer);
  return '<label class="field">Officer name or ID<input name="officer" maxlength="100" required value="' +
    safe(rememberedOfficer()) + '"></label>';
}

function personName(field) {
  const value = field && field.value;
  if (!value || typeof value !== 'object') return '';
  return value.name_latin || value.name || '';
}

function caseNavigation(id, view) {
  const steps = '<ol class="case-steps">' + caseSteps.map(([key, label], index) =>
    '<li' + (key === view ? ' class="current"' : '') + '><a href="#' + key + '/' + safe(id) + '"' +
    (key === view ? ' aria-current="page"' : '') + '><span>' + (index + 1) + '</span>' + label + '</a></li>').join('') +
    '</ol>';
  const more = '<div class="case-more">' + caseMore.map(([key, label]) =>
    '<a href="#' + key + '/' + safe(id) + '"' + (key === view ? ' aria-current="page"' : '') + '>' + label + '</a>').join('') +
    '</div>';
  return '<nav class="case-nav" aria-label="Case navigation">' + steps + more + '</nav>';
}

function nextAction(title, detail, action = '') {
  return '<section class="next-action" aria-label="Next action"><div><h2>' + safe(title) +
    '</h2>' + (detail ? '<p>' + safe(detail) + '</p>' : '') + '</div>' + action + '</section>';
}

function caseAction(view, id, label) {
  return '<a class="button" href="#' + view + '/' + safe(id) + '">' + safe(label) + '</a>';
}

const pipelineStages = [
  ['brief', 'Case brief', 'auto'], ['read_case', 'Read the case', 'auto'], ['translate', 'Translate', 'auto'], ['check_translation', 'Check translation', 'auto'], ['extract_claims', 'Extract claims', 'auto'],
  ['extract_evidence', 'Extract evidence', 'auto'],
  ['review_text', 'Clarify text', 'officer'], ['review_claims', 'Review accounts', 'officer'],
  ['review_fir', 'Sections & FIR', 'officer'], ['start_plan', 'Start plan', 'officer'],
  ['investigate', 'Investigate', 'officer'], ['police_report', 'Police report', 'officer'],
  ['supervisory_review', 'Supervisory review', 'officer'], ['court_follow_up', 'Court follow-up', 'officer'],
];
const pipelineNames = Object.fromEntries([...pipelineStages.map(([key, label]) => [key, label]),
  ['route', 'Route'], ['analyze_sections', 'Analyse sections'], ['assess_impact', 'Assess impact']]);

function pipelineView(pipeline) {
  if (!pipeline) return '';
  const gatePlain = {
    'Officer clarifies passages that failed the translation check': 'Some wording failed a check. Decide those sections before the case uses them.',
    'Officer resolves escalated claims and timeline conflicts': 'A few account details still need a decision. The rest is already checked.',
    'Officer runs section analysis, drafts the FIR; approver signs the exact draft; officer registers it': 'The graph is ready for sections and the FIR. You confirm every section before it is added.',
    'Officer starts the investigation plan from the registered FIR': 'The FIR is registered. Start the investigation plan when you are ready.',
    'Officer completes plan steps and checks the impact of new statements': 'Investigation is open. The graph rechecks the law when a new statement arrives.',
    'Officer prepares the police report and sends it for review': 'Prepare the report from the checked record.',
    'Reviewer recommends approval or returns the report': 'The report is waiting for supervisory review.',
    'Approved report is filed; court follow-up is recorded': 'The report is approved. Record filing and court follow-up here.',
  };
  const current = pipelineStages.findIndex(([key]) => key === pipeline.stage);
  const steps = pipelineStages.map(([key, label, kind], index) =>
    '<li class="' + kind + (index === current ? ' current' : index < current ? ' passed' : '') + '">' +
    safe(label) + '</li>').join('');
  const logWords = {chunks: 'sections', translated: 'translated', held: 'held', asked: 'facts asked', answered: 'answered'};
  const log = pipeline.log.slice(-5).reverse().map(entry => '<li><strong>' + safe(pipelineNames[entry.node] || entry.node) +
    '</strong> ' + safe(Object.entries(entry).filter(([k, v]) => !['node', 'at'].includes(k) && v !== null && v !== undefined)
      .map(([k, v]) => (logWords[k] || k) + ' ' + v).join(' · ')) + ' <small>' + safe(timestamp(entry.at)) + '</small></li>').join('');
  const waiting = pipeline.running ? 'The graph is checking this case on this computer.' :
    pipeline.waiting ? (gatePlain[pipeline.description] || pipeline.description) : (pipeline.description || '');
  return '<section class="card pipeline" aria-label="Case pipeline"><div class="card-title"><h2>Where this case is</h2><p>' +
    safe(waiting) +
    '</p></div><div class="card-body"><ol class="pipeline-steps">' + steps + '</ol>' +
    (log ? '<ul class="pipeline-log">' + log + '</ul>' : '') + '</div></section>';
}

function overviewView(data, id) {
  const options = {
    review_text: ['Decide the wording that failed', 'Only the sections that failed a check are waiting. A draft is not used until it passes.',
      caseAction('questions', id, 'Answer them on one card')],
    review_accounts: ['Decide what the accounts say', 'The graph has already checked the rest. Record the lines it could not settle.',
      caseAction('graph', id, 'Open the decisions')],
    retry_checks: ['Retry local checks', 'Local verification could not finish. Check that the models are ready, then retry.',
      caseAction('case', data.first_text_review?.document_id + '/' + data.first_text_review?.passage_id, 'Open retry')],
    wait_for_checks: ['The complaint is being checked', 'New results will appear here. You can read the original complaint while you wait.',
      caseAction('case', id, 'Read complaint')],
    review_fir: ['Review sections and prepare the FIR', 'Check the suggested sections and fill any missing FIR details.',
      caseAction('guidance', id, 'Open FIR guidance')],
    start_plan: ['Start the investigation plan', 'Open the case checklist after FIR registration.',
      caseAction('investigation', id, 'Open investigation')],
    work_investigation: ['Continue the investigation', 'Open a task to record work, add evidence, or review a new statement.',
      caseAction('investigation', id, 'Open investigation')],
    prepare_report: ['Prepare the chargesheet', 'Review how the evidence supports or contradicts each section.',
      caseAction('chargesheet', id, 'Open chargesheet')],
    revisit_report_evidence: ['Review evidence blocking the report',
      data.report_evidence_left_open?.length + ' items need a decision before approval.',
      caseAction('chargesheet', id + '/report-evidence', 'See outstanding evidence')],
    correct_report: ['Review the requested corrections', 'Read the reviewer’s notes, then save a revised report.',
      caseAction('supervision', id, 'Read review notes')],
    supervisory_review: ['Open the supervisory review', 'Check the review decision and what remains before approval.',
      caseAction('supervision', id, 'Open review')],
    check_report: ['Check the report draft', 'Resolve missing details before sending the report for review.',
      caseAction('chargesheet', id, 'Open report')],
    court_follow_up: ['Open the approved report', 'Download the approved version or record an official filing or court update.',
      caseAction('supervision', id, 'Open court follow-up')],
  };
  const [title, detail, action] = options[data.next_work] || ['Open the complaint', '', caseAction('case', id, 'Read complaint')];
  const b = data.brief && data.brief.fields;
  // A placeholder crime number (zeros, blanks) is never shown as the case title.
  const blankNumber = (data.brief?.placeholders || []).some(item => item.field === 'crime_number');
  const who = personName(b?.complainant);
  const number = b && !blankNumber && (b.crime_number || b.chargesheet_number);
  const numberText = number ? (b.chargesheet_number || b.crime_number).value : '';
  const kindPrefix = {fir: 'FIR ', chargesheet: 'Chargesheet '}[data.brief?.kind] || '';
  const sectionLabels = (data.brief?.sections || []).slice(0, 3).map(section => section.label).filter(Boolean);
  const station = b?.police_station;
  const stationName = station?.latin || (typeof station?.value === 'string' ? station.value : '');
  // The officer's own case reference names the case first, as in the case list.
  const heading = data.case_ref ? [data.case_ref, ...sectionLabels].join(' · ') : who ? [who, ...sectionLabels].join(' · ') :
    number ? kindPrefix + numberText + (sectionLabels.length ? ' · ' + sectionLabels.join(', ') : '') :
    (data.case_ref || String(data.title || 'Case').replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '));
  caseTitles[id] = data.case_ref || who || heading;
  const registered = data.registered ? (data.fir_number && data.fir_number !== numberText ? 'Registered FIR ' + data.fir_number : 'Registered') : '';
  const subtitle = [number ? kindPrefix + numberText : '', stationName, registered,
    data.registered ? '' : 'Received ' + timestamp(data.received_at)].filter(Boolean).join(' · ');
  return '<div class="heading"><div><h1>' + safe(heading) + '</h1><p>' + safe(subtitle) +
    '</p></div></div>' + nextAction(title, detail, action) + briefView(data.brief, id, true) +
    englishReader(data.translation, id) + pipelineView(data.pipeline) +
    (data.registered ? '<div class="metric-grid overview-metrics">' +
      metric('Open investigation tasks', data.tasks_open) + metric('Overdue tasks', data.tasks_overdue) +
      metric('Updates to review', data.updates_to_review) + '</div>' : '');
}
