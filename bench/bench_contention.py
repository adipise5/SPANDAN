"""Upload several real documents at once and measure how long each case waits for the shared model worker.

    python bench/bench_contention.py --repo <checkout> --label "v3 GPU" --out bench/results/v3_contention.json A.docx B.docx

v3 added this measurement. In v2 the worker finishes one case before it starts the next, so the second case gets
nothing past its brief until the first reaches an officer. v3 works in bounded batches and hands the worker to the
waiting case between batches. For each case the script records the seconds from upload until its brief, its first
checked passage, its first verified claim and its first officer gate, and the model calls for the whole run.
Every version is measured by the same script, on the same files, in a fresh data folder with cold caches.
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
    files = [Path(f).resolve() for f in args.files]
    out = Path(args.out).resolve()
    sys.path.insert(0, str(repo))
    os.chdir(repo)
    os.environ.setdefault('SPANDAN_KB_DIR', str(repo / 'kb'))
    sys.stdout.reconfigure(encoding='utf-8')

    from fastapi.testclient import TestClient
    from spandan import models as model_module
    from spandan.app import create_app

    calls = collections.defaultdict(lambda: {'n': 0, 'ms': 0})
    original_chat = model_module.LocalModels.chat

    def counted_chat(self, *a, **k):
        start = time.monotonic()
        try:
            return original_chat(self, *a, **k)
        finally:
            calls[a[1] if len(a) > 1 else k.get('role')]['n'] += 1
            calls[a[1] if len(a) > 1 else k.get('role')]['ms'] += round(1000 * (time.monotonic() - start))

    model_module.LocalModels.chat = counted_chat
    try:
        from spandan.component3 import load_release
        load_release(os.environ['SPANDAN_KB_DIR'])
    except Exception:
        pass

    with tempfile.TemporaryDirectory(prefix='spandan-contention-') as folder:
        app = create_app(data_dir=folder)
        with TestClient(app) as client:
            started = time.monotonic()
            cases = {}
            for index, path in enumerate(files):
                response = client.post('/api/cases', files={'file': (path.name, path.read_bytes())},
                                       data={'officer_language': 'en'})
                response.raise_for_status()
                cases[response.json()['id']] = {'case': chr(65 + index), 'uploaded': round(time.monotonic() - started, 1),
                                                'brief': None, 'first_checked_passage': None,
                                                'first_verified_claim': None, 'gate': None}
            while time.monotonic() - started < args.timeout and any(c['gate'] is None for c in cases.values()):
                time.sleep(2)
                now = round(time.monotonic() - started, 1)
                for case_id, row in cases.items():
                    if row['gate'] is not None:
                        continue
                    if row['brief'] is None:
                        brief = client.get(f'/api/cases/{case_id}/brief')
                        if brief.status_code == 200 and brief.json().get('fields'):
                            row['brief'] = now
                    case = client.get(f'/api/cases/{case_id}').json()
                    if row['first_checked_passage'] is None and any(p['status'] == 'pass' for p in case['passages']):
                        row['first_checked_passage'] = now
                    if row['first_verified_claim'] is None:
                        graph = client.get(f'/api/cases/{case_id}/graph').json()
                        if any(c['status'] == 'verified' for c in graph.get('claims', [])):
                            row['first_verified_claim'] = now
                    status = client.get(f'/api/cases/{case_id}/pipeline').json()
                    if status.get('waiting') and not status.get('running'):
                        overview = client.get(f'/api/cases/{case_id}/overview').json()
                        if not overview.get('text_queued') and not overview.get('claims_queued') \
                                and not overview.get('text_translated'):
                            row['gate'] = now
                            row['stage'] = status.get('stage')
                            row['passages'] = collections.Counter(p['status'] for p in case['passages'])
                            print(json.dumps(row, ensure_ascii=False), flush=True)
            total = round(time.monotonic() - started, 1)
    result = {'label': args.label, 'cpu_only': os.environ.get('SPANDAN_CPU_ONLY'),
              'model_a': os.environ.get('SPANDAN_MODEL_A', 'gemma3:4b'),
              'model_b': os.environ.get('SPANDAN_MODEL_B', 'qwen3:4b'),
              'total_seconds': total, 'model_calls': {role: dict(v) for role, v in calls.items()},
              'total_calls': sum(v['n'] for v in calls.values()),
              'cases': [{'file': path.name, **row} for path, row in zip(files, cases.values())]}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=dict), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'cases'}), flush=True)


if __name__ == '__main__':
    main()
