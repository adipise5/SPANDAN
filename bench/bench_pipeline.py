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

    from fastapi.testclient import TestClient
    from spandan import models as model_module
    from spandan.app import create_app

    calls = collections.defaultdict(lambda: {'n': 0, 'ms': 0, 'errors': 0})
    original_chat = model_module.LocalModels.chat

    def counted_chat(self, model, role, instruction, data, schema, trace, models, budget=700):
        start = time.monotonic()
        failed = False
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
                first_useful = None
                while time.monotonic() - started < args.timeout:
                    time.sleep(2)
                    status = client.get(f'/api/cases/{case_id}/pipeline').json()
                    brief = client.get(f'/api/cases/{case_id}/brief')
                    if first_useful is None and brief.status_code == 200 and brief.json().get('fields'):
                        first_useful = time.monotonic() - started
                    if status.get('waiting') and not status.get('running'):
                        overview = client.get(f'/api/cases/{case_id}/overview').json()
                        if not overview.get('text_queued') and not overview.get('claims_queued') \
                                and not overview.get('text_translated'):
                            break
                elapsed = time.monotonic() - started
                case = client.get(f'/api/cases/{case_id}').json()
                graph = client.get(f'/api/cases/{case_id}/graph').json()
                verdicts = collections.Counter(p.get('status') for p in case['passages'])
                held = [{'id': p['id'], 'status': p['status'], 'slot': (p.get('result') or {}).get('slot'),
                         'reason': ((p.get('result') or {}).get('reason') or '')[:160]}
                        for p in case['passages'] if p['status'] in ('clarify', 'unresolved', 'form')]
                claim_status = collections.Counter(c['status'] for c in graph.get('claims', []))
                result = {
                    'file': path.name, 'seconds_to_gate': round(elapsed, 1),
                    'seconds_to_first_brief': round(first_useful, 1) if first_useful else None,
                    'stage': status.get('stage'), 'passages': len(case['passages']),
                    'passage_status': dict(verdicts), 'claims': dict(claim_status),
                    'model_calls': {role: dict(v) for role, v in calls.items()},
                    'total_calls': sum(v['n'] for v in calls.values()),
                    'model_seconds': round(sum(v['ms'] for v in calls.values()) / 1000, 1),
                    'held': held,
                }
                if brief.status_code == 200:
                    body = brief.json()
                    result['brief_fields'] = sorted(k for k, v in body.get('fields', {}).items() if v)
                    result['brief_sections'] = [s.get('label') for s in body.get('sections', [])]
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
