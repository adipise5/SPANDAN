'use strict';

const caseStages = [
  ['overview', 'Overview'], ['brief', 'Brief and English'], ['documents', 'Documents'], ['case', 'Complaint text'],
  ['graph', 'Accounts and timeline'], ['guidance', 'FIR'], ['investigation', 'Investigation'],
  ['chargesheet', 'Chargesheet'], ['supervision', 'Review and court'], ['quality', 'Checks and questions'],
  ['pipeline', 'Pipeline'],
];

const workLabels = {
  review_text: 'Review text', review_accounts: 'Review accounts', wait_for_checks: 'Running checks',
  retry_checks: 'Local checks need retry',
  review_fir: 'Review FIR', start_plan: 'Start investigation plan', work_investigation: 'Continue investigation',
  prepare_report: 'Prepare report', check_report: 'Check report draft', correct_report: 'Correct report',
  revisit_report_evidence: 'Report evidence needs review', supervisory_review: 'Supervisory review',
  court_follow_up: 'Court follow-up',
};

function caseNavigation(id, view) {
  return '<nav class="case-nav" aria-label="Case navigation">' + caseStages.map(([key, label]) =>
    '<a href="#' + key + '/' + safe(id) + '"' + (key === view ? ' aria-current="page"' : '') +
    '>' + label + '</a>').join('') + '</nav>';
}

function nextAction(title, detail, action = '') {
  return '<section class="next-action" aria-label="Next action"><div><h2>' + safe(title) +
    '</h2>' + (detail ? '<p>' + safe(detail) + '</p>' : '') + '</div>' + action + '</section>';
}

function caseAction(view, id, label) {
  return '<a class="button" href="#' + view + '/' + safe(id) + '">' + safe(label) + '</a>';
}

const pipelineStages = [
  ['brief', 'Case brief', 'auto'], ['translate', 'Translate', 'auto'], ['check_translation', 'Check translation', 'auto'], ['extract_claims', 'Extract claims', 'auto'],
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
  const current = pipelineStages.findIndex(([key]) => key === pipeline.stage);
  const steps = pipelineStages.map(([key, label, kind], index) =>
    '<li class="' + kind + (index === current ? ' current' : index < current && kind === 'officer' ? ' passed' : '') + '">' +
    safe(label) + '</li>').join('');
  const log = pipeline.log.slice(-5).reverse().map(entry => '<li><strong>' + safe(pipelineNames[entry.node] || entry.node) +
    '</strong> ' + safe(Object.entries(entry).filter(([k, v]) => !['node', 'at'].includes(k) && v !== null && v !== undefined)
      .map(([k, v]) => k + ' ' + v).join(' · ')) + ' <small>' + safe(timestamp(entry.at)) + '</small></li>').join('');
  return '<section class="card pipeline" aria-label="Case pipeline"><div class="card-title"><h2>Case pipeline</h2><p>' +
    safe(pipeline.running ? 'Running automatic checks…' : pipeline.waiting ? 'Waiting: ' + pipeline.description : pipeline.description) +
    '</p></div><div class="card-body"><ol class="pipeline-steps">' + steps + '</ol>' +
    (log ? '<ul class="pipeline-log">' + log + '</ul>' : '') + '</div></section>';
}

function overviewView(data, id) {
  const options = {
    review_text: ['Review the complaint text', 'Confirm the original wording before relying on the affected details.',
      caseAction('case', data.first_text_review?.document_id + '/' + data.first_text_review?.passage_id, 'Open first section')],
    review_accounts: ['Review accounts that need attention', 'Compare the statements and record your decision.',
      caseAction('graph', id, 'Review accounts')],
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
  const heading = b && !blankNumber && (b.crime_number || b.chargesheet_number) ? ({fir: 'FIR ', chargesheet: 'Chargesheet '}[data.brief.kind] || '') +
    (b.chargesheet_number || b.crime_number).value + (data.brief.sections.length ? ' · ' +
      data.brief.sections.slice(0, 4).map(s => s.label).join(', ') : '') : data.title;
  return '<div class="heading"><div><h1>' + safe(heading) + '</h1><p>' +
    safe(data.registered ? 'FIR ' + data.fir_number : 'Complaint received ' + timestamp(data.received_at)) +
    '</p></div></div>' + nextAction(title, detail, action) + briefView(data.brief, id, true) + pipelineView(data.pipeline) +
    (data.registered ? '<div class="metric-grid overview-metrics">' +
      metric('Open investigation tasks', data.tasks_open) + metric('Overdue tasks', data.tasks_overdue) +
      metric('Updates to review', data.updates_to_review) + '</div>' : '');
}
