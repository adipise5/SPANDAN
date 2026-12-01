'use strict';

// The LangGraph case pipeline. Nodes, edges, the steps inside each node and the models each node runs come from
// GET /api/pipeline (the compiled graph plus spandan/pipeline.py STEPS). With a case, GET /api/cases/{id}/pipeline
// adds where the case is and the nodes it has run.

const PIPE = {w: 1240, h: 500, nodeH: 54, lane1: 100, lane2: 268, lane3: 420, resumeBus: 188, actionBus: 476, top: 30};
const pipeKindLabels = {rules: 'Rules', model_a: 'Model A · writer', model_b: 'Model B · checker', nli: 'NLI',
  search: 'Search', data: 'Case records'};
const pipeBadges = {model_a: 'A', model_b: 'B', nli: 'NLI', search: 'S'};
let pipeSelected = 'route';
let pipeReplay = null;

function pipeLayout(graph) {
  const gateX = Object.fromEntries(graph.gates.map((key, i) => [key, 250 + i * 128]));
  return {
    __start__: {x: 46, y: PIPE.lane1, w: 60},
    route: {x: 168, y: PIPE.lane1, w: 112},
    brief: {x: 300, y: PIPE.lane1, w: 100},
    read_case: {x: 430, y: PIPE.lane1, w: 116},
    translate: {x: 572, y: PIPE.lane1, w: 120},
    check_translation: {x: 726, y: PIPE.lane1, w: 140},
    extract_claims: {x: 884, y: PIPE.lane1, w: 128},
    extract_evidence: {x: 1040, y: PIPE.lane1, w: 140},
    analyze_sections: {x: gateX.review_fir, y: PIPE.lane3, w: 140},
    assess_impact: {x: (gateX.start_plan + gateX.investigate) / 2 + 64, y: PIPE.lane3, w: 140},
    ...Object.fromEntries(graph.gates.map(key => [key, {x: gateX[key], y: PIPE.lane2, w: 120}])),
  };
}

function pipeDiagram(graph, status) {
  const pos = pipeLayout(graph);
  const has = (s, t) => graph.edges.some(e => e.source === s && e.target === t);
  const visited = {};
  (status?.log || []).forEach(entry => { visited[entry.node] = (visited[entry.node] || 0) + 1; });
  const here = pipeReplay ? pipeReplay.node : status?.stage;
  const half = PIPE.nodeH / 2;
  const sel = (...keys) => keys.includes(pipeSelected);
  const L = key => pos[key].x - pos[key].w / 2, R = key => pos[key].x + pos[key].w / 2;
  const edge = (d, on, cls = '') => '<path class="pipe-edge ' + cls + (on ? ' on' : '') + '" d="' + d +
    '" marker-end="url(#pipe-arrow' + (on ? '-on' : '') + ')"/>';
  const label = (x, y, text, anchor = 'start') => '<text class="pipe-note" x="' + x + '" y="' + y + '" text-anchor="' + anchor + '">' + safe(text) + '</text>';
  const out = [];

  // Lanes.
  [[PIPE.lane1, 'AUTOMATIC · every pass starts and ends at Route'],
   [PIPE.lane2, 'OFFICER GATES · interrupt() pauses the graph until someone acts'],
   [PIPE.lane3, 'AUTOMATIC, STARTED BY THE OFFICER']].forEach(([y, text], i) => {
    out.push('<rect class="pipe-lane l' + i + '" x="0" y="' + (y - 48) + '" width="' + PIPE.w + '" height="96" rx="10"/>');
    // The officer lane's title sits at its bottom edge: the lines back to Route leave from the top of each gate.
    out.push('<text class="pipe-lane-label" x="' + (PIPE.w - 12) + '" y="' + (i === 1 ? y + 42 : y - 33) + '" text-anchor="end">' + text + '</text>');
  });

  // Intake chain: Start → Route ⇢ Translate → Check translation → Extract claims → Route.
  if (has('__start__', 'route')) out.push(edge(`M${R('__start__')},${PIPE.lane1} L${L('route') - 3},${PIPE.lane1}`, sel('route')));
  // v2: Route sends an unbriefed case to the rules-only brief first; brief returns to Route.
  if (has('route', 'brief')) out.push(edge(`M${R('route')},${PIPE.lane1 - 8} L${L('brief') - 3},${PIPE.lane1 - 8}`, sel('route', 'brief'), 'cond'));
  if (has('brief', 'route')) out.push(edge(`M${L('brief')},${PIPE.lane1 + 8} L${R('route') + 3},${PIPE.lane1 + 8}`, sel('brief', 'route'), 'back'));
  if (has('translate', 'check_translation')) out.push(edge(`M${R('translate')},${PIPE.lane1} L${L('check_translation') - 3},${PIPE.lane1}`, sel('translate', 'check_translation')));
  if (has('check_translation', 'extract_claims')) out.push(edge(`M${R('check_translation')},${PIPE.lane1} L${L('extract_claims') - 3},${PIPE.lane1}`, sel('check_translation', 'extract_claims')));
  if (has('extract_claims', 'extract_evidence')) out.push(edge(`M${R('extract_claims')},${PIPE.lane1} L${L('extract_evidence') - 3},${PIPE.lane1}`, sel('extract_claims', 'extract_evidence')));
  const returning = has('extract_evidence', 'route') ? 'extract_evidence' : 'extract_claims';
  if (has(returning, 'route')) {
    out.push(edge(`M${pos[returning].x},${PIPE.lane1 - half} L${pos[returning].x},${PIPE.top} L${pos.route.x},${PIPE.top} L${pos.route.x},${PIPE.lane1 - half - 3}`, sel(returning, 'route'), 'back'));
    out.push(label(pos.route.x + 10, PIPE.top - 6, 'back to Route'));
  }
  // Route can skip ahead when only checking or claim work is waiting.
  // v6: Read the case refines the checklist with model B, then returns to Route along the top.
  if (has('read_case', 'route')) out.push(edge(`M${pos.read_case.x},${PIPE.lane1 - half} L${pos.read_case.x},${PIPE.top + 2}`, sel('read_case', 'route'), 'back'));
  for (const target of ['read_case', 'translate', 'check_translation', 'extract_claims', 'extract_evidence']) {
    if (has('route', target)) out.push(edge(`M${pos.route.x + 30},${PIPE.lane1 + half} C${pos.route.x + 60},${PIPE.lane1 + 60} ${pos[target].x - 30},${PIPE.lane1 + 60} ${pos[target].x - 20},${PIPE.lane1 + half + 3}`, sel('route', target), 'cond faint'));
  }
  out.push(label(pos.brief.x + 70, PIPE.lane1 + 58, 'then to the step that has work waiting'));

  // Route ⇢ the earliest open gate; gates in lifecycle order.
  const first = graph.gates[0];
  out.push(edge(`M${pos.route.x - 20},${PIPE.lane1 + half} L${pos.route.x - 20},${PIPE.lane2} L${L(first) - 3},${PIPE.lane2}`, sel('route', first), 'cond'));
  out.push(label(pos.route.x - 14, PIPE.lane2 + 42, 'earliest gate with open work'));
  graph.gates.slice(0, -1).forEach((key, i) => out.push(edge(`M${R(key)},${PIPE.lane2} L${L(graph.gates[i + 1]) - 3},${PIPE.lane2}`, false, 'order')));

  // Every gate resumes at Route (bus between lane 1 and lane 2).
  const back = graph.gates.filter(key => has(key, 'route'));
  back.forEach(key => out.push('<path class="pipe-edge back' + (sel(key) ? ' on' : '') + '" d="M' + (pos[key].x + 30) + ',' + (PIPE.lane2 - half) + ' L' + (pos[key].x + 30) + ',' + PIPE.resumeBus + '"/>'));
  out.push(edge(`M${pos[back.at(-1)].x + 30},${PIPE.resumeBus} L${pos.route.x + 20},${PIPE.resumeBus} L${pos.route.x + 20},${PIPE.lane1 + half + 3}`, sel(...back, 'route'), 'back'));
  out.push(label(pos[back.at(-1)].x + 24, PIPE.resumeBus - 6, 'officer acted: back to Route', 'end'));

  // Gates start the two officer-requested actions; both return to Route.
  for (const action of ['analyze_sections', 'assess_impact']) {
    const starters = graph.nodes.filter(n => n.kind === 'gate' && n.can_start.includes(action));
    starters.forEach((gate, i) => {
      const gx = pos[gate.id].x + (action === 'analyze_sections' ? -24 : -4);
      const tx = starters.length > 1 ? pos[action].x - 48 + i * (96 / (starters.length - 1)) : gx;
      out.push(edge(`M${gx},${PIPE.lane2 + half} L${tx},${PIPE.lane3 - half - 3}`, sel(gate.id, action), 'cond'));
    });
    if (has(action, 'route')) {
      out.push('<path class="pipe-edge back' + (sel(action) ? ' on' : '') + '" d="M' + pos[action].x + ',' + (PIPE.lane3 + half) + ' L' + pos[action].x + ',' + PIPE.actionBus + '"/>');
    }
  }
  out.push(edge(`M${pos.assess_impact.x},${PIPE.actionBus} L104,${PIPE.actionBus} L104,${PIPE.lane1 + 10} L${L('route') - 3},${PIPE.lane1 + 10}`, sel('analyze_sections', 'assess_impact'), 'back'));
  out.push(label(pos.analyze_sections.x - 60, PIPE.actionBus - 6, 'results saved: back to Route'));

  // Nodes, with badges for the models each one runs.
  for (const n of graph.nodes) {
    const p = pos[n.id];
    if (!p) {  // END is reached only when the app shuts down; the case resumes from Start
      if (n.id !== '__end__') console.warn('pipeline diagram: no layout for node', n.id);  // parity: see tests/test_pipeline_layout.py
      continue;
    }
    const cls = ['pipe-node', n.kind, sel(n.id) ? 'selected' : '', n.id === here ? 'current' : ''].join(' ');
    const x0 = p.x - p.w / 2, y0 = p.y - half;
    let inner;
    if (n.kind === 'terminal') {
      inner = '<text x="' + p.x + '" y="' + (p.y + 4) + '" text-anchor="middle">' + safe(n.title) + '</text>';
    } else {
      const badges = n.kind === 'gate' ? [['officer', 'Officer']] : n.kind === 'router' ? [['rules', 'rules']] :
        n.models.map(kind => [kind, pipeBadges[kind]]);
      const widths = badges.map(([, text]) => 10 + text.length * 6.4);
      let bx = p.x - (widths.reduce((a, b) => a + b, 0) + 4 * (badges.length - 1)) / 2;
      inner = '<text x="' + p.x + '" y="' + (p.y - 6) + '" text-anchor="middle">' + safe(n.title) + '</text>' +
        badges.map(([kind, text], i) => {
          const g = '<rect class="pipe-badge ' + kind + '" x="' + bx + '" y="' + (p.y + 4) + '" width="' + widths[i] + '" height="15" rx="7"/>' +
            '<text class="pipe-badge-text" x="' + (bx + widths[i] / 2) + '" y="' + (p.y + 15) + '" text-anchor="middle">' + safe(text) + '</text>';
          bx += widths[i] + 4;
          return g;
        }).join('');
    }
    const count = visited[n.id] && !pipeReplay ? '<circle class="pipe-count" cx="' + (x0 + p.w - 3) + '" cy="' + (y0 + 2) +
      '" r="9"/><text class="pipe-count-text" x="' + (x0 + p.w - 3) + '" y="' + (y0 + 6) + '" text-anchor="middle">' + visited[n.id] + '</text>' : '';
    out.push('<g class="' + cls + '" data-pipe-node="' + safe(n.id) + '" tabindex="0" role="button" aria-label="' +
      safe(n.title + (n.id === here ? ', this case is here' : '')) + '"><rect x="' + x0 + '" y="' + y0 + '" width="' + p.w +
      '" height="' + PIPE.nodeH + '" rx="' + (n.kind === 'terminal' || n.kind === 'router' ? 27 : n.kind === 'gate' ? 6 : 12) + '"/>' +
      inner + count + '</g>');
  }
  return '<svg class="pipe-svg" viewBox="0 0 ' + PIPE.w + ' ' + PIPE.h + '" role="img" aria-label="LangGraph case pipeline">' +
    '<defs>' + ['', '-on'].map(s => '<marker id="pipe-arrow' + s + '" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" ' +
      'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="pipe-arrow' + s + '"/></marker>').join('') +
    '</defs>' + out.join('') + '</svg>';
}

function pipeDetail(graph, status) {
  const nodes = Object.fromEntries(graph.nodes.map(n => [n.id, n]));
  const n = nodes[pipeSelected] || nodes.route;
  const runs = (status?.log || []).filter(entry => entry.node === n.id).length;
  const models = n.models?.length ? '<p class="pipe-models">' + n.models.map(kind => '<span class="pipe-chip ' + kind + '">' +
    safe(pipeKindLabels[kind]) + ': ' + safe(graph.models[kind]) + '</span>').join('') + '</p>' : '';
  let body = '<p class="pipe-kind">' + safe(n.lane || '') + ' · <code>' + safe(n.id) + '</code></p>' +
    (n.kind === 'gate' ? '' : '<p>' + safe(n.does) + '</p>') + models;
  const link = (key, text) => '<button type="button" class="link" data-pipe-node="' + safe(key) + '">' + safe(text || nodes[key].title) + '</button>';
  if (n.steps?.length) {
    body += '<ol class="pipe-steps">' + n.steps.map((step, i) => '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">' +
      (i + 1) + '</span><strong>' + safe(step.title) + '</strong></div><div class="pipe-chips">' +
      step.kinds.map(kind => '<span class="pipe-chip ' + kind + '">' + safe(pipeKindLabels[kind]) + '</span>').join('') +
      '</div><p>' + safe(step.does) + '</p>' + (step.holds ? '<p class="pipe-holds"><strong>Holds when it fails:</strong> ' + safe(step.holds) + '</p>' : '') +
      '<code class="pipe-code">spandan/' + safe(step.code.replace(':', '.py · ')) + '</code></li>').join('') + '</ol>';
    const next = graph.edges.filter(e => e.source === n.id).map(e => e.target).filter(key => nodes[key] && key !== '__end__');
    if (next.length) body += '<p class="subtle">Next: ' + (n.id === 'route' ? 'one of ' : '') + next.map(key => link(key)).join(', ') + '.</p>';
  } else if (n.kind === 'gate') {
    body += '<ol class="pipe-steps gate">' +
      '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">1</span><strong>Pause</strong></div><p><code>interrupt()</code> stops the graph. Its position is saved in SQLite, so a restart continues here.</p></li>' +
      '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">2</span><strong>Officer acts</strong></div><p>' + safe(n.does) + '.</p></li>' +
      (n.can_start.length ? '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">3</span><strong>Optional action</strong></div><p>From here the officer can start ' +
        n.can_start.map(key => link(key)).join(' or ') + '.</p></li>' : '') +
      '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">' + (n.can_start.length ? 4 : 3) + '</span><strong>Resume</strong></div><p>The graph returns to ' +
      link('route') + ', which sends any new or corrected text through ' + link('translate') + ' and its checks before choosing the next gate.</p></li></ol>';
  } else {
    body += '<p class="subtle">Every case is one LangGraph thread. It starts at Route and is checkpointed after every node.</p>';
  }
  if (runs) body += '<p class="subtle">This case has run this node ' + runs + ' time(s).</p>';
  return '<section class="card pipe-detail"><div class="card-title"><h2>' + safe(n.title) + '</h2></div><div class="card-body">' + body + '</div></section>';
}

function pipelineGraphView(graph, status) {
  const models = '<p class="pipe-legend models">' + Object.entries(pipeBadges).map(([kind, badge]) =>
    '<span class="pipe-model"><b class="pipe-chip ' + kind + '">' + badge + '</b> ' + safe(pipeKindLabels[kind]) + ': <code>' +
    safe(graph.models[kind]) + '</code></span>').join('') + '</p>';
  const legend = '<p class="pipe-legend"><span class="auto">Automatic node</span><span class="router">Router</span>' +
    '<span class="gate">Officer gate</span><span class="action">Started by the officer</span>' + (status ? '<span class="cur">This case is here</span>' : '') +
    '<span class="line solid">always next</span><span class="line cond">conditional edge</span><span class="line order">gate order</span><span class="line back">return to Route</span></p>';
  const heading = status ? '<div class="heading"><h1>Case pipeline</h1><span class="status">' +
    safe(status.running ? 'Running' : status.waiting ? 'Waiting for officer' : 'Idle') + '</span></div><p>' +
    safe(status.waiting ? 'Paused at ' + status.stage + ': ' + status.description : status.description) + '</p>' :
    '<div class="heading"><h1>How a case moves</h1></div><p class="pipe-intro">The graph reads, translates and checks each case on this computer. It stops where a person has to decide, and it does not use a detail that failed a check. ' +
    'Underneath, each case is one LangGraph <code>StateGraph</code>. <strong>Route</strong> reads the case from SQLite and sends it to whatever has work waiting: new text through translation and its checks, then the earliest officer gate. Every path returns to Route. Select a box to see its steps.</p>';
  const log = status ? (status.log || []).slice(-12).reverse().map(entry => '<li><button type="button" class="link" data-pipe-node="' +
    safe(entry.node) + '">' + safe(entry.node) + '</button> ' + safe(Object.entries(entry).filter(([k, v]) =>
      !['node', 'at'].includes(k) && v !== null && v !== undefined).map(([k, v]) => k + ' ' + v).join(' · ')) +
    ' <small>' + safe(timestamp(entry.at)) + '</small></li>').join('') : '';
  const replay = status?.log?.length ? '<button type="button" class="button secondary" data-pipe-replay>' +
    (pipeReplay ? 'Stop replay' : 'Replay this case') + '</button>' : '';
  return heading + '<section class="card pipe-card"><div class="card-body">' + models + legend + '<div class="pipe-scroll">' +
    pipeDiagram(graph, status) + '</div></div></section>' + pipeDetail(graph, status) +
    (status ? '<section class="card"><div class="card-title"><h2>Nodes this case ran</h2>' + replay + '</div><div class="card-body">' +
      (log ? '<ul class="pipeline-log">' + log + '</ul>' : '<p class="subtle">Nothing yet.</p>') + '</div></section>' : '');
}

function pipeRerender() {
  const data = current.data;
  if (!data?.graph) return;
  const nav = content.querySelector('.case-nav');
  content.innerHTML = (nav ? nav.outerHTML : '') + pipelineGraphView(data.graph, data.status);
}

function pipeSelect(key) {
  pipeSelected = key;
  pipeRerender();
  const detail = content.querySelector('.pipe-detail');
  if (detail && detail.getBoundingClientRect().top > window.innerHeight * 0.8) detail.scrollIntoView({behavior: 'smooth', block: 'nearest'});
}

document.addEventListener('click', event => {
  const node = event.target.closest('[data-pipe-node]');
  if (node && content.contains(node)) {
    pipeSelect(node.dataset.pipeNode);
    return;
  }
  if (event.target.closest('[data-pipe-replay]')) {
    if (pipeReplay) { clearInterval(pipeReplay.timer); pipeReplay = null; pipeRerender(); return; }
    const log = current.data.status.log;
    pipeReplay = {index: 0, node: log[0].node};
    pipeReplay.timer = setInterval(() => {
      if (!pipeReplay || !current.data?.graph) return;
      pipeReplay.index += 1;
      if (pipeReplay.index >= log.length) { clearInterval(pipeReplay.timer); pipeReplay = null; pipeRerender(); return; }
      pipeReplay.node = pipeSelected = log[pipeReplay.index].node;
      pipeRerender();
    }, 1100);
    pipeSelected = pipeReplay.node;
    pipeRerender();
  }
});

document.addEventListener('keydown', event => {
  const node = event.target.closest?.('[data-pipe-node]');
  if (node && (event.key === 'Enter' || event.key === ' ')) {
    event.preventDefault();
    pipeSelect(node.dataset.pipeNode);
  }
});
