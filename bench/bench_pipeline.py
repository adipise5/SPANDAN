"""Run real documents through the SPANDAN pipeline headlessly and record what it costs and what it yields.

    python bench/bench_pipeline.py --repo . --out bench/results/v2.json FILE [FILE ...]

--repo points at a checkout of any SPANDAN version (for example a git worktree of v1-baseline), so every version is
measured by the same script on the same files. Each file becomes a fresh case in a temporary data folder; the script
waits until the case graph stops at an officer gate and then reads the case back through the public API.
"""

import argparse
import collections
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from datetime import datetime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', default='.')
    parser.add_argument('--out', required=True)
    parser.add_argument('--label', default='')
    parser.add_argument('--timeout', type=int, default=3600)
    parser.add_argument('files', nargs='+')
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    args.files = [str(Path(f).resolve()) for f in args.files]
    args.out = str(Path(args.out).resolve())
    sys.path.insert(0, str(repo))
    os.chdir(repo)
    os.environ.setdefault('SPANDAN_KB_DIR', str(repo / 'kb'))
    sys.stdout.reconfigure(encoding='utf-8')
    # Phase 1 (O5): no non-loopback connection from any measured version, old ones included.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from spandan_bench.runner import install_egress_guard
    install_egress_guard()

    from fastapi.testclient import TestClient
    from spandan import models as model_module
    from spandan.app import create_app

    calls = collections.defaultdict(lambda: {'n': 0, 'ms': 0, 'errors': 0, 'cache_hits': 0})
    original_chat = model_module.LocalModels.chat

    def counted_chat(self, model, role, instruction, data, schema, trace, models, budget=700):
        start = time.monotonic()
        failed = False
        traces_before = len(trace)
        try:
            return original_chat(self, model, role, instruction, data, schema, trace, models, budget)
        except Exception:
            failed = True
            raise
        finally:
            entry = calls[role]
            entry['n'] += 1
            entry['ms'] += round(1000 * (time.monotonic() - start))
            entry['errors'] += failed
            entry['cache_hits'] += sum(bool(item.get('cached')) for item in trace[traces_before:])

    model_module.LocalModels.chat = counted_chat
    try:  # validate the KB before timing (v2 caches it; v1 only reads it at section analysis)
        from spandan.component3 import load_release
        load_release(os.environ['SPANDAN_KB_DIR'])
    except Exception:
        pass
    results = []
    for name in args.files:
        path = Path(name)
        calls.clear()
        with tempfile.TemporaryDirectory(prefix='spandan-bench-') as folder:
            app = create_app(data_dir=folder)
            with TestClient(app) as client:
                started = time.monotonic()
                response = client.post('/api/cases', files={'file': (path.name, path.read_bytes())},
                                       data={'officer_language': 'en'})
                if response.status_code >= 400:
                    results.append({'file': path.name, 'error': response.text})
                    continue
                case_id = response.json()['id']
                original = client.get(f'/api/cases/{case_id}/original')
                if original.status_code != 200 or original.content != path.read_bytes():
                    raise RuntimeError(f'Original file could not be recovered after intake: {path.name}')
                first_source = time.monotonic() - started
                first_useful = None
                reached_gate = False
                brief, status = None, {}
                while time.monotonic() - started < args.timeout:
                    time.sleep(2)
                    status = client.get(f'/api/cases/{case_id}/pipeline').json()
                    brief = client.get(f'/api/cases/{case_id}/brief')
                    if first_useful is None and brief.status_code == 200 and brief.json().get('fields'):
                        first_useful = time.monotonic() - started
                    if status.get('waiting') and not status.get('running'):
                        overview = client.get(f'/api/cases/{case_id}/overview').json()
                        if not any(overview.get(k) for k in ('text_queued', 'claims_queued', 'text_translated', 'ocr_pending')):
                            reached_gate = True
                            break
                elapsed = time.monotonic() - started
                case = client.get(f'/api/cases/{case_id}').json()
                graph = client.get(f'/api/cases/{case_id}/graph').json()
                verdicts = collections.Counter(p.get('status') for p in case['passages'])
                held = [{'id': p['id'], 'status': p['status'], 'slot': (p.get('result') or {}).get('slot')}
                        for p in case['passages'] if p['status'] in ('clarify', 'unresolved', 'form')]
                claim_status = collections.Counter(c['status'] for c in graph.get('claims', []))
                received = datetime.fromisoformat(case['received_at'])
                brief_body = brief.json() if brief is not None and brief.status_code == 200 else {}
                brief_committed = brief_body.get('created_at')
                with app.state.store.connection() as db:
                    first_claim = db.execute('''
                        SELECT MIN(r.created_at) FROM claim_runs r
                        WHERE r.document_id=? AND EXISTS (
                            SELECT 1 FROM json_each(r.result, '$.claims') c
                            WHERE json_extract(c.value, '$.status')='verified')
                    ''', (case_id,)).fetchone()[0]
                result = {
                    'file': path.name, 'timed_out': not reached_gate,
                    'seconds_to_source_observed': round(first_source, 3),
                    'seconds_to_gate': round(elapsed, 3) if reached_gate else None,
                    'seconds_to_first_brief': (round((datetime.fromisoformat(brief_committed) - received).total_seconds(), 3)
                                               if brief_committed else None),
                    'seconds_to_first_brief_observed': round(first_useful, 3) if first_useful is not None else None,
                    'seconds_to_first_verified_claim': (round((datetime.fromisoformat(first_claim) - received).total_seconds(), 3)
                                                       if first_claim else None),
                    'stage': status.get('stage'), 'passages': len(case['passages']),
                    'passage_status': dict(verdicts), 'claims': dict(claim_status),
                    'model_calls': {role: dict(v) for role, v in calls.items()},
                    'total_calls': sum(v['n'] for v in calls.values()),
                    'model_seconds': round(sum(v['ms'] for v in calls.values()) / 1000, 1),
                    'held': held,
                }
                if brief_body:
                    result['brief_fields'] = sorted(k for k, v in brief_body.get('fields', {}).items() if v)
                    result['brief_sections'] = [s.get('label') for s in brief_body.get('sections', [])]
                results.append(result)
                print(json.dumps(result, ensure_ascii=False), flush=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({'label': args.label, 'repo': str(repo), 'cpu_only': os.environ.get('SPANDAN_CPU_ONLY'),
                               'model_a': os.environ.get('SPANDAN_MODEL_A', 'gemma3:4b'),
                               'model_b': os.environ.get('SPANDAN_MODEL_B', 'qwen3:4b'),
                               'results': results}, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
