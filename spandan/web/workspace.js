'use strict';

const caseStages = [
  ['overview', 'Overview'], ['case', 'Complaint text'], ['graph', 'Accounts and timeline'],
  ['guidance', 'FIR'], ['investigation', 'Investigation'], ['chargesheet', 'Final report'],
  ['supervision', 'Review and court'], ['quality', 'Checks and questions'],
];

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

function overviewView(data, id) {
  const options = {
    review_text: ['Review the complaint text', 'Confirm the original wording before relying on the affected details.',
      caseAction('case', data.first_text_review?.document_id + '/' + data.first_text_review?.passage_id, 'Open first section')],
    review_accounts: ['Review accounts that need attention', 'Compare the statements and record your decision.',
      caseAction('graph', id, 'Review accounts')],
    wait_for_checks: ['The complaint is being checked', 'New results will appear here. You can read the original complaint while you wait.',
      caseAction('case', id, 'Read complaint')],
    review_fir: ['Review sections and prepare the FIR', 'Check the suggested sections and fill any missing FIR details.',
      caseAction('guidance', id, 'Open FIR guidance')],
    start_plan: ['Start the investigation plan', 'Open the case checklist after FIR registration.',
      caseAction('investigation', id, 'Open investigation')],
    work_investigation: ['Continue the investigation', 'Open a task to record work, add evidence, or review a new statement.',
      caseAction('investigation', id, 'Open investigation')],
    prepare_report: ['Prepare the final report', 'Review how the evidence supports or contradicts each section.',
      caseAction('chargesheet', id, 'Prepare report')],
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
  return '<div class="heading"><div><h1>' + safe(data.title) + '</h1><p>' +
    safe(data.registered ? 'FIR ' + data.fir_number : 'Complaint received ' + timestamp(data.received_at)) +
    '</p></div></div>' + nextAction(title, detail, action) +
    (data.registered ? '<div class="metric-grid overview-metrics">' +
      metric('Open investigation tasks', data.tasks_open) + metric('Overdue tasks', data.tasks_overdue) +
      metric('Updates to review', data.updates_to_review) + '</div>' : '');
}
