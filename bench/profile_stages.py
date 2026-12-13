"""Per-stage latency and peak memory (O6) for the case pipeline on this machine.

    SPANDAN_CPU_ONLY=1 python bench/profile_stages.py --out bench/results/phase1_profile_<label>.json FILE [FILE ...]
    python bench/profile_stages.py --scripted --out /tmp/profile_smoke.json demo/2_witnesses/witness_ankit_shah.txt

Each file becomes a fresh case in a temporary data folder (cold caches), run until it waits at an officer gate.
Every automatic LangGraph node call is timed. Memory is sampled every 0.25 s: the resident set of this process
(app + NLI + retrieval) and of every local process named `ollama*` (the model server and its runners), so the
reported peak covers the whole workstation footprint that SPANDAN causes. If Ollama runs in Docker its processes may
not be visible from here; the output then says `ollama_visible: false` and only the app is covered (run it on the
host, or read `docker stats` alongside).

--scripted uses the unit tests' scripted models (no Ollama): a smoke test of the profiler, not a measurement.
The output holds timings, memory and counts only; files are numbered, never named.
"""

import argparse
import json
import os
import platform
import sys
import tempfile
import threading
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

NODES = ('brief', 'read_case', 'translate', 'check_translation', 'extract_claims', 'extract_evidence')


def _status_kb(pid, field):
    try:
        for line in Path(f'/proc/{pid}/status').read_text().splitlines():
            if line.startswith(field + ':'):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def _ollama_pids():
    pids = []
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            try:
                if (entry / 'comm').read_text().strip().startswith('ollama'):
                    pids.append(int(entry.name))
            except OSError:
                continue
    return pids


class Sampler(threading.Thread):
    def __init__(self, interval=0.25):
        super().__init__(daemon=True)
        self.interval, self.stop_event = interval, threading.Event()
        self.samples = []  # (monotonic, app_kb, ollama_kb)
        self.ollama_visible = False

    def run(self):
        me = os.getpid()
        while not self.stop_event.is_set():
            pids = _ollama_pids()
            self.ollama_visible |= bool(pids)
            self.samples.append((time.monotonic(), _status_kb(me, 'VmRSS'), sum(_status_kb(p, 'VmRSS') for p in pids)))
            self.stop_event.wait(self.interval)

    def peak(self, start=None, end=None):
        pad = self.interval  # a call shorter than one interval still gets the nearest sample
        rows = [s for s in self.samples if (start is None or s[0] >= start - pad) and (end is None or s[0] <= end + pad)]
        if not rows:
            return {'app_mb': None, 'ollama_mb': None, 'total_mb': None}
        return {'app_mb': round(max(r[1] for r in rows) / 1024, 1), 'ollama_mb': round(max(r[2] for r in rows) / 1024, 1),
                'total_mb': round(max(r[1] + r[2] for r in rows) / 1024, 1)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', required=True)
    parser.add_argument('--timeout', type=int, default=3600)
    parser.add_argument('--scripted', action='store_true')
    parser.add_argument('files', nargs='+')
    args = parser.parse_args()
    files = [Path(f).resolve() for f in args.files]
    os.environ.setdefault('SPANDAN_KB_DIR', str(ROOT / 'kb'))
    from spandan_bench.runner import install_egress_guard
    install_egress_guard()

    from fastapi.testclient import TestClient
    from spandan import pipeline
    from spandan.app import create_app

    calls = []  # (node, case index, start, end)
    current = {'case': None}
    for name in NODES:
        original = getattr(pipeline, name)

        def timed(state, runtime, _original=original, _name=name):
            start = time.monotonic()
            try:
                return _original(state, runtime)
            finally:
                calls.append((_name, current['case'], start, time.monotonic()))
        timed.__name__ = name
        setattr(pipeline, name, timed)

    factory = None
    if args.scripted:
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_claims import WorkflowModels
        factory = WorkflowModels
    sampler = Sampler()
    sampler.start()
    results = []
    for index, path in enumerate(files, 1):
        current['case'] = index
        with tempfile.TemporaryDirectory(prefix='spandan-profile-') as folder:
            app = create_app(data_dir=folder, **({'models_factory': factory} if factory else {}))
            with TestClient(app) as client:
                started = time.monotonic()
                case_id = client.post('/api/cases', files={'file': (f'doc{index}{path.suffix}', path.read_bytes())},
                                      data={'officer_language': 'en'}).json()['id']
                reached = False
                while time.monotonic() - started < args.timeout:
                    time.sleep(0.5 if args.scripted else 2)
                    status = client.get(f'/api/cases/{case_id}/pipeline').json()
                    if status.get('waiting') and not status.get('running'):
                        reached = True
                        break
                ended = time.monotonic()
                passages = len(client.get(f'/api/cases/{case_id}').json().get('passages', []))
        mine = [c for c in calls if c[1] == index]
        stages = defaultdict(lambda: {'calls': 0, 'seconds': 0.0, 'max_call_seconds': 0.0})
        for node, _, start, end in mine:
            stage = stages[node]
            stage['calls'] += 1
            stage['seconds'] = round(stage['seconds'] + end - start, 3)
            stage['max_call_seconds'] = round(max(stage['max_call_seconds'], end - start), 3)
            stage['peak'] = sampler.peak(start, end) if 'peak' not in stage else max(
                (stage['peak'], sampler.peak(start, end)), key=lambda p: p['total_mb'] or 0)
        results.append({'document': index, 'passages': passages, 'reached_gate': reached,
                        'seconds_to_gate': round(ended - started, 2) if reached else None,
                        'stages': dict(stages), 'peak': sampler.peak(started, ended)})
        print(json.dumps(results[-1]), flush=True)
    sampler.stop_event.set()
    sampler.join(2)
    memory_total = None
    try:
        memory_total = round(os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2 ** 30, 1)
    except (ValueError, OSError, AttributeError):
        pass
    report = {'scripted': args.scripted, 'cpu_only': os.environ.get('SPANDAN_CPU_ONLY') == '1',
              'machine': {'cpus': os.cpu_count(), 'memory_gb': memory_total, 'python': platform.python_version(),
                          'system': platform.system()},
              'models': {'a': os.environ.get('SPANDAN_MODEL_A', 'gemma3:4b'), 'b': os.environ.get('SPANDAN_MODEL_B', 'qwen3:4b')},
              'ollama_visible': sampler.ollama_visible, 'app_peak_hwm_mb': round(_status_kb(os.getpid(), 'VmHWM') / 1024, 1),
              'overall_peak': sampler.peak(), 'documents': results}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
