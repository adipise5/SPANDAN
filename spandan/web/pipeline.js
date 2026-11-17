'use strict';

// The LangGraph case pipeline. Nodes, edges and the steps inside each automatic node come from GET /api/pipeline
// (the compiled graph plus spandan/pipeline.py STEPS). With a case, GET /api/cases/{id}/pipeline adds where the
// case is and the nodes it has run.

const PIPE = {w: 1420, h: 350, nodeH: 46, laneAuto: 92, laneGate: 248, bus: 318, top: 18};
const pipeKindLabels = {rules: 'Rules', model_a: 'Model A · writer', model_b: 'Model B · checker', nli: 'NLI',
  search: 'Search', data: 'Data'};
let pipeSelected = 'verify_translation';
let pipeReplay = null;

function pipeLayout(graph) {
  const gateX = Object.fromEntries(graph.gates.map((key, i) => [key, 480 + i * 124]));
  return {
    __start__: {x: 52, y: PIPE.laneAuto, w: 64},
    verify_translation: {x: 178, y: PIPE.laneAuto, w: 132},
    extract_claims: {x: 336, y: PIPE.laneAuto, w: 124},
    analyze_sections: {x: gateX.review_fir, y: PIPE.laneAuto, w: 124},
    assess_impact: {x: (gateX.start_plan + gateX.investigate) / 2, y: PIPE.laneAuto, w: 124},
    ...Object.fromEntries(graph.gates.map(key => [key, {x: gateX[key], y: PIPE.laneGate, w: 116}])),
  };
}

function pipeDiagram(graph, status) {
  const pos = pipeLayout(graph);
  const nodes = Object.fromEntries(graph.nodes.map(n => [n.id, n]));
  const has = (s, t) => graph.edges.some(e => e.source === s && e.target === t);
  const visited = {};
  (status?.log || []).forEach(entry => { visited[entry.node] = (visited[entry.node] || 0) + 1; });
  const here = pipeReplay ? pipeReplay.node : status?.stage;
  const half = PIPE.nodeH / 2;
  const sel = key => pipeSelected === key;
  const edge = (d, on, cls = '') => '<path class="pipe-edge ' + cls + (on ? ' on' : '') + '" d="' + d +
    '" marker-end="url(#pipe-arrow' + (on ? '-on' : '') + ')"/>';
  const out = [];

  // Lane bands.
  out.push('<rect class="pipe-lane" x="0" y="' + (PIPE.laneAuto - 52) + '" width="' + PIPE.w + '" height="104" rx="10"/>');
  out.push('<rect class="pipe-lane officer" x="0" y="' + (PIPE.laneGate - 52) + '" width="' + PIPE.w + '" height="104" rx="10"/>');
  out.push('<text class="pipe-lane-label" x="12" y="' + (PIPE.laneAuto - 36) + '">AUTOMATIC · local models and rules</text>');
  out.push('<text class="pipe-lane-label" x="12" y="' + (PIPE.laneGate - 36) + '">OFFICER · the graph pauses with interrupt() and waits</text>');

  // Start → check translation → extract claims.
  const r = key => pos[key].x + pos[key].w / 2, l = key => pos[key].x - pos[key].w / 2;
  if (has('__start__', 'verify_translation')) out.push(edge(`M${r('__start__')},${PIPE.laneAuto} L${l('verify_translation') - 3},${PIPE.laneAuto}`, sel('verify_translation')));
  if (has('verify_translation', 'extract_claims')) out.push(edge(`M${r('verify_translation')},${PIPE.laneAuto} L${l('extract_claims') - 3},${PIPE.laneAuto}`, sel('verify_translation') || sel('extract_claims')));

  // extract_claims → next_gate() → earliest open gate (conditional edges, drawn as one router).
  const first = graph.gates[0];
  const rx = pos.extract_claims.x + 30;
  out.push(edge(`M${rx},${PIPE.laneAuto + half} L${rx},${PIPE.laneGate} L${l(first) - 3},${PIPE.laneGate}`, sel('extract_claims'), 'cond'));
  out.push('<g class="pipe-router' + (sel('extract_claims') ? ' on' : '') + '"><path d="M' + rx + ',' + (PIPE.laneAuto + 66) +
    ' l9,9 l-9,9 l-9,-9 z"/><text x="' + (rx + 14) + '" y="' + (PIPE.laneAuto + 79) + '">next_gate()</text>' +
    '<text class="small" x="' + (rx + 14) + '" y="' + (PIPE.laneAuto + 92) + '">earliest gate with open work</text></g>');
  // The lifecycle order route() walks through.
  graph.gates.slice(0, -1).forEach((key, i) => {
    const next = graph.gates[i + 1];
    out.push(edge(`M${r(key)},${PIPE.laneGate} L${l(next) - 3},${PIPE.laneGate}`, false, 'order'));
  });

  // Officer actions: gate → action (up), action → back to the translation check (top bus).
  for (const action of ['analyze_sections', 'assess_impact']) {
    const starters = graph.nodes.filter(n => n.kind === 'gate' && n.can_start.includes(action));
    starters.forEach((gate, i) => {
      const gx = pos[gate.id].x + (action === 'analyze_sections' ? -14 : 14);
      const tx = pos[action].x - 40 + i * (80 / Math.max(1, starters.length - 1));
      out.push(edge(`M${gx},${PIPE.laneGate - half} L${starters.length > 1 ? tx : gx},${PIPE.laneAuto + half + 3}`,
        sel(gate.id) || sel(action), 'cond'));
    });
    if (has(action, 'verify_translation')) {
      out.push(edge(`M${pos[action].x},${PIPE.laneAuto - half} L${pos[action].x},${PIPE.top} L${pos.verify_translation.x + 20},${PIPE.top} L${pos.verify_translation.x + 20},${PIPE.laneAuto - half - 3}`, sel(action), 'back'));
    }
  }
  out.push('<text class="pipe-note" x="' + (pos.verify_translation.x + 30) + '" y="' + (PIPE.top - 5) + '">results are re-checked</text>');

  // Every gate resumes the graph at verify_translation (bottom bus).
  const gatesBack = graph.gates.filter(key => has(key, 'verify_translation'));
  const anyGate = gatesBack.some(sel);
  gatesBack.forEach(key => out.push('<path class="pipe-edge back' + (sel(key) ? ' on' : '') + '" d="M' + pos[key].x + ',' +
    (PIPE.laneGate + half) + ' L' + pos[key].x + ',' + PIPE.bus + '"/>'));
  out.push(edge(`M${pos[gatesBack.at(-1)].x},${PIPE.bus} L${pos.verify_translation.x - 20},${PIPE.bus} L${pos.verify_translation.x - 20},${PIPE.laneAuto + half + 3}`, anyGate, 'back'));
  out.push('<text class="pipe-note" x="' + (pos.verify_translation.x - 10) + '" y="' + (PIPE.bus - 7) +
    '">every officer action resumes the graph here, so new or corrected text is checked first</text>');

  // Nodes.
  for (const n of graph.nodes) {
    const p = pos[n.id];
    if (!p) continue;  // END is reached only when the app shuts down; the case resumes from Start
    const cls = ['pipe-node', n.kind, sel(n.id) ? 'selected' : '', n.id === here ? 'current' : '',
      visited[n.id] ? 'visited' : ''].join(' ');
    const title = n.kind === 'terminal' ? n.title : n.title;
    out.push('<g class="' + cls + '" data-pipe-node="' + safe(n.id) + '" tabindex="0" role="button" aria-label="' +
      safe(title + (n.id === here ? ', this case is here' : '')) + '"><rect x="' + (p.x - p.w / 2) + '" y="' + (p.y - half) +
      '" width="' + p.w + '" height="' + PIPE.nodeH + '" rx="' + (n.kind === 'terminal' ? 23 : n.kind === 'gate' ? 6 : 12) + '"/>' +
      (n.kind === 'terminal' ? '<text x="' + p.x + '" y="' + (p.y + 4) + '" text-anchor="middle">' + safe(title) + '</text>' :
        '<text x="' + p.x + '" y="' + (p.y - 2) + '" text-anchor="middle">' + safe(title) + '</text>' +
        '<text class="code" x="' + p.x + '" y="' + (p.y + 13) + '" text-anchor="middle">' +
        safe(n.steps?.length ? n.steps.length + ' steps ▾' : n.id) + '</text>') +
      (visited[n.id] && !pipeReplay ? '<circle class="pipe-count" cx="' + (p.x + p.w / 2 - 3) + '" cy="' + (p.y - half + 2) +
        '" r="9"/><text class="pipe-count-text" x="' + (p.x + p.w / 2 - 3) + '" y="' + (p.y - half + 6) +
        '" text-anchor="middle">' + visited[n.id] + '</text>' : '') + '</g>');
  }
  return '<svg class="pipe-svg" viewBox="0 0 ' + PIPE.w + ' ' + (PIPE.h) + '" role="img" aria-label="LangGraph case pipeline">' +
    '<defs>' + ['', '-on'].map(s => '<marker id="pipe-arrow' + s + '" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" ' +
      'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="pipe-arrow' + s + '"/></marker>').join('') +
    '</defs>' + out.join('') + '</svg>';
}

function pipeDetail(graph, status) {
  const nodes = Object.fromEntries(graph.nodes.map(n => [n.id, n]));
  const n = nodes[pipeSelected] || nodes.verify_translation;
  const runs = (status?.log || []).filter(entry => entry.node === n.id).length;
  let body = '<p class="pipe-kind">' + safe(n.lane || '') + ' · <code>' + safe(n.id) + '</code></p>' +
    (n.kind === 'gate' ? '' : '<p>' + safe(n.does) + '</p>');
  if (n.steps?.length) {
    body += '<ol class="pipe-steps">' + n.steps.map((step, i) => '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">' +
      (i + 1) + '</span><strong>' + safe(step.title) + '</strong></div><div class="pipe-chips">' +
      step.kinds.map(kind => '<span class="pipe-chip ' + kind + '">' + safe(pipeKindLabels[kind]) + '</span>').join('') +
      '</div><p>' + safe(step.does) + '</p>' + (step.holds ? '<p class="pipe-holds"><strong>Holds when it fails:</strong> ' + safe(step.holds) + '</p>' : '') +
      '<code class="pipe-code">spandan/' + safe(step.code.replace(':', '.py · ')) + '</code></li>').join('') + '</ol>';
  } else if (n.kind === 'gate') {
    body += '<ol class="pipe-steps gate">' +
      '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">1</span><strong>Pause</strong></div><p><code>interrupt()</code> stops the graph. Its position is saved in SQLite, so a restart continues here.</p></li>' +
      '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">2</span><strong>Officer acts</strong></div><p>' + safe(n.does) + '.</p></li>' +
      (n.can_start.length ? '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">3</span><strong>Optional action</strong></div><p>From here the officer can start ' +
        n.can_start.map(key => '<button type="button" class="link" data-pipe-node="' + safe(key) + '">' + safe(nodes[key].title) + '</button>').join(' or ') + '.</p></li>' : '') +
      '<li class="pipe-step"><div class="pipe-step-head"><span class="pipe-step-no">' + (n.can_start.length ? 4 : 3) + '</span><strong>Resume</strong></div><p>The graph resumes at <button type="button" class="link" data-pipe-node="verify_translation">Check translation</button>, then <code>next_gate()</code> picks the next gate with open work.</p></li></ol>';
  } else {
    body += '<p class="subtle">Every case is one LangGraph thread. It starts here and is checkpointed after every node.</p>';
  }
  if (n.id === 'extract_claims') body += '<p class="subtle">Then <code>' + safe(graph.router.function) + '</code>: ' + safe(graph.router.rule) + '</p>';
  if (runs) body += '<p class="subtle">This case has run this node ' + runs + ' time(s).</p>';
  return '<section class="card pipe-detail"><div class="card-title"><h2>' + safe(n.title) + '</h2></div><div class="card-body">' + body + '</div></section>';
}

function pipelineGraphView(graph, status) {
  const legend = '<p class="pipe-legend"><span class="auto">Automatic node</span><span class="action">Automatic, started by the officer</span>' +
    '<span class="gate">Officer gate</span>' + (status ? '<span class="cur">This case is here</span>' : '') +
    '<span class="line cond">conditional edge</span><span class="line order">gate order</span><span class="line back">resume / re-check</span></p>';
  const heading = status ? '<div class="heading"><h1>Case pipeline</h1><span class="status">' +
    safe(status.running ? 'Running' : status.waiting ? 'Waiting for officer' : 'Idle') + '</span></div><p>' +
    safe(status.waiting ? 'Paused at ' + status.stage + ': ' + status.description : status.description) + '</p>' :
    '<div class="heading"><h1>How a case moves through SPANDAN</h1></div><p class="pipe-intro">Each case is one LangGraph ' +
    '<code>StateGraph</code>. Automatic nodes run local models and rules; officer gates pause the graph until someone acts. ' +
    'Select any box to see the steps inside it.</p>';
  const log = status ? (status.log || []).slice(-12).reverse().map(entry => '<li><button type="button" class="link" data-pipe-node="' +
    safe(entry.node) + '">' + safe(entry.node) + '</button> ' + safe(Object.entries(entry).filter(([k, v]) =>
      !['node', 'at'].includes(k) && v !== null && v !== undefined).map(([k, v]) => k + ' ' + v).join(' · ')) +
    ' <small>' + safe(timestamp(entry.at)) + '</small></li>').join('') : '';
  const replay = status?.log?.length ? '<button type="button" class="button secondary" data-pipe-replay>' +
    (pipeReplay ? 'Stop replay' : 'Replay this case') + '</button>' : '';
  return heading + '<section class="card pipe-card"><div class="card-body">' + legend + '<div class="pipe-scroll">' +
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
