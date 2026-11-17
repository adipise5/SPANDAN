'use strict';

// The LangGraph case pipeline, drawn from GET /api/pipeline (the compiled graph's own nodes and edges).
// With a case, it also shows where that case is and the nodes it has run (GET /api/cases/{id}/pipeline).

const PIPE_W = 960, PIPE_H = 520, NODE_H = 40;
const pipeGates = ['review_text', 'review_claims', 'review_fir', 'start_plan', 'investigate', 'police_report',
  'supervisory_review', 'court_follow_up'];
const pipePos = {
  __start__: [70, 110, 90], verify_translation: [250, 110, 170], extract_claims: [460, 110, 150],
  router: [630, 110, 0], __end__: [630, 210, 80],
  analyze_sections: [460, 330, 160], assess_impact: [460, 430, 160],
  ...Object.fromEntries(pipeGates.map((key, i) => [key, [800, 56 + i * 60, 190]])),
};
const pipeKinds = {auto: 'Automatic node', gate: 'Officer gate (interrupt)', action: 'Automatic action', terminal: ''};
let pipeSelected = 'verify_translation';
let pipeReplay = null;

const box = key => { const [x, y, w] = pipePos[key]; return {x, y, w, l: x - w / 2, r: x + w / 2, t: y - NODE_H / 2, b: y + NODE_H / 2}; };

function pipeEdges(edges) {
  // Conditional edges out of extract_claims all leave through one router junction (next_gate).
  const out = [{from: 'extract_claims', to: 'router', d: `M${box('extract_claims').r},110 L622,110`, kind: 'solid'}];
  for (const e of edges) {
    const s = e.source, t = e.target;
    if (s === 'extract_claims') {
      if (t === '__end__') out.push({from: 'router', to: t, d: 'M630,118 L630,190', kind: 'cond'});
      else if (t === 'verify_translation') out.push({from: 'router', to: t, d: 'M630,102 C630,40 250,40 250,90', kind: 'cond'});
      else out.push({from: 'router', to: t, d: `M638,110 C700,110 690,${box(t).y} ${box(t).l},${box(t).y}`, kind: 'cond'});
    } else if (pipeGates.includes(s) && t === 'verify_translation') {
      const g = box(s);
      out.push({from: s, to: t, d: `M${g.r},${g.y} L938,${g.y} L938,14 L250,14 L250,90`, kind: 'back'});
    } else if (pipeGates.includes(s)) {
      const g = box(s), a = box(t);
      out.push({from: s, to: t, d: `M${g.l},${g.y + 6} C680,${g.y + 6} 640,${a.y} ${a.r},${a.y}`, kind: 'cond'});
    } else if (t === 'verify_translation' && s !== '__start__') {
      const a = box(s);
      out.push({from: s, to: t, d: `M${a.l},${a.y} L250,${a.y} L250,130`, kind: 'solid'});
    } else if (s === '__start__') {
      out.push({from: s, to: t, d: `M${box(s).r},110 L${box(t).l},110`, kind: 'solid'});
    } else if (s === 'verify_translation' && t === 'extract_claims') {
      out.push({from: s, to: t, d: `M${box(s).r},110 L${box(t).l},110`, kind: 'solid'});
    }
  }
  return out;
}

function pipelineGraphView(graph, status, id) {
  const nodes = Object.fromEntries(graph.nodes.map(n => [n.id, n]));
  const visited = {};
  (status?.log || []).forEach((entry, i) => { visited[entry.node] = (visited[entry.node] || 0) + 1; });
  const currentNode = pipeReplay ? pipeReplay.node : status?.stage;
  const edges = pipeEdges(graph.edges);
  const edgeSvg = edges.map(e => {
    const on = pipeSelected === e.from || pipeSelected === e.to || (pipeSelected === 'extract_claims' && e.from === 'router');
    return '<path class="pipe-edge ' + e.kind + (on ? ' on' : '') + '" d="' + e.d + '" marker-end="url(#pipe-arrow' + (on ? '-on' : '') + ')"/>';
  }).join('');
  const nodeSvg = graph.nodes.map(n => {
    const b = box(n.id);
    const cls = ['pipe-node', n.kind, n.id === pipeSelected ? 'selected' : '', n.id === currentNode ? 'current' : '',
      visited[n.id] ? 'visited' : ''].join(' ');
    const label = n.kind === 'terminal' ? n.title : n.id;
    return '<g class="' + cls + '" data-pipe-node="' + safe(n.id) + '" tabindex="0" role="button" aria-label="' +
      safe(n.title + (n.id === currentNode ? ', current stage' : '')) + '">' +
      '<rect x="' + b.l + '" y="' + b.t + '" width="' + b.w + '" height="' + NODE_H + '" rx="' + (n.kind === 'terminal' ? 20 : n.kind === 'gate' ? 4 : 10) + '"/>' +
      '<text x="' + b.x + '" y="' + (b.y + 4) + '" text-anchor="middle">' + safe(label) + '</text>' +
      (visited[n.id] && !pipeReplay ? '<circle class="pipe-count" cx="' + (b.r - 4) + '" cy="' + (b.t + 2) + '" r="9"/><text class="pipe-count-text" x="' + (b.r - 4) + '" y="' + (b.t + 6) + '" text-anchor="middle">' + visited[n.id] + '</text>' : '') +
      '</g>';
  }).join('');
  const router = '<g class="pipe-router' + (pipeSelected === 'extract_claims' ? ' on' : '') + '"><path d="M630,98 L642,110 L630,122 L618,110 Z"/>' +
    '<text x="630" y="146" text-anchor="middle">next_gate()</text></g>';
  const svg = '<svg class="pipe-svg" viewBox="0 0 ' + PIPE_W + ' ' + PIPE_H + '" role="img" aria-label="LangGraph case pipeline">' +
    '<defs>' + ['', '-on'].map(s => '<marker id="pipe-arrow' + s + '" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="pipe-arrow' + s + '"/></marker>').join('') + '</defs>' +
    edgeSvg + router + nodeSvg +
    '<text class="pipe-note" x="938" y="508" text-anchor="end">Every officer action resumes the graph at verify_translation</text></svg>';

  const n = nodes[pipeSelected] || nodes.verify_translation;
  const detail = '<h3>' + safe(n.id) + '</h3><p class="pipe-kind">' + safe(pipeKinds[n.kind]) + '</p>' +
    (n.does ? '<p>' + safe(n.does) + '</p>' : '') +
    (n.code ? '<dl class="pipe-dl"><dt>Code</dt><dd><code>spandan/pipeline.py · ' + safe(n.code) + '</code></dd>' +
      '<dt>How it works</dt><dd>' + safe(n.uses) + '</dd><dt>Then</dt><dd>' + safe(n.stops) + '</dd>' +
      (n.can_start?.length ? '<dt>Officer can start</dt><dd>' + n.can_start.map(safe).join(', ') + '</dd>' : '') + '</dl>' : '') +
    (n.id === 'extract_claims' ? '<p class="subtle">After this node, <code>next_gate()</code> calls <code>route()</code>: queued automatic work first, otherwise the earliest open officer gate, in this order: ' +
      safe(graph.router.order.join(' → ')) + '.</p>' : '') +
    (visited[n.id] ? '<p class="subtle">This case has run this node ' + visited[n.id] + ' time(s).</p>' : '');

  const log = status ? (status.log || []).slice(-12).reverse().map(entry => '<li><button type="button" class="link" data-pipe-node="' +
    safe(entry.node) + '">' + safe(entry.node) + '</button> ' + safe(Object.entries(entry).filter(([k, v]) =>
      !['node', 'at'].includes(k) && v !== null && v !== undefined).map(([k, v]) => k + ' ' + v).join(' · ')) +
    ' <small>' + safe(timestamp(entry.at)) + '</small></li>').join('') : '';
  const legend = '<p class="pipe-legend"><span class="auto">Automatic node</span><span class="gate">Officer gate</span>' +
    '<span class="action">Automatic action</span><span class="cur">' + (status ? 'This case is here' : 'Selected') + '</span></p>';
  const heading = status ? '<div class="heading"><h1>Case pipeline</h1><span class="status">' +
    safe(status.running ? 'Running' : status.waiting ? 'Waiting for officer' : 'Idle') + '</span></div>' +
    '<p>' + safe(status.waiting ? 'Paused at ' + status.stage + ': ' + status.description : status.description) + '</p>' :
    '<div class="heading"><h1>How a case moves through SPANDAN</h1></div><p>One LangGraph <code>StateGraph</code> per case. ' +
    'Click a node to see what it does. Open a case and choose <strong>Pipeline</strong> to see where it is.</p>';
  const replay = status?.log?.length ? '<button type="button" class="button secondary" data-pipe-replay>' +
    (pipeReplay ? 'Stop replay' : 'Replay this case') + '</button>' : '';
  return heading + '<section class="card pipe-card"><div class="card-body">' + legend + svg + '</div></section>' +
    '<div class="pipe-grid"><section class="card"><div class="card-body pipe-detail" aria-live="polite">' + detail + '</div></section>' +
    (status ? '<section class="card"><div class="card-title"><h2>Nodes this case ran</h2>' + replay + '</div><div class="card-body">' +
      (log ? '<ul class="pipeline-log">' + log + '</ul>' : '<p class="subtle">Nothing yet.</p>') + '</div></section>' : '') + '</div>';
}

function pipeRerender() {
  const data = current.data;
  if (!data?.graph) return;
  const nav = content.querySelector('.case-nav');
  content.innerHTML = (nav ? nav.outerHTML : '') + pipelineGraphView(data.graph, data.status, current.key);
}

document.addEventListener('click', event => {
  const node = event.target.closest('[data-pipe-node]');
  if (node && content.contains(node)) {
    pipeSelected = node.dataset.pipeNode;
    pipeRerender();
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
    }, 900);
    pipeSelected = pipeReplay.node;
    pipeRerender();
  }
});

document.addEventListener('keydown', event => {
  const node = event.target.closest?.('[data-pipe-node]');
  if (node && (event.key === 'Enter' || event.key === ' ')) {
    event.preventDefault();
    pipeSelected = node.dataset.pipeNode;
    pipeRerender();
  }
});
