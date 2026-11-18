"""Download model weights only. The running application never downloads models."""

import json
import os
import shutil
import subprocess

import httpx

from .retrieval import DEFAULT_EMBED
from .models import OLLAMA, NLI_DIR, NLI_FILES, NLI_REPO, NLI_REVISION, LocalModels


def main():
    ollama = shutil.which('ollama')
    models = LocalModels()
    try:
        installed = models.inventory()
        if not ollama and not installed and not _reachable(models):
            raise SystemExit('Install Ollama and start its local service first.')
        embed = os.environ.get('SPANDAN_EMBED_MODEL', DEFAULT_EMBED)  # retrieval embeddings
        for model in dict.fromkeys((models.a, models.b, *([embed] if embed not in ('', 'none') else []))):
            if model.endswith('-cloud') or ':cloud' in model:
                raise SystemExit('Select downloadable local Ollama models.')
            if model not in installed:
                if ollama and OLLAMA.startswith('http://127.0.0.1'):
                    subprocess.run([ollama, 'pull', model], check=True)
                else:  # Docker: the Ollama service runs in its own container
                    _pull(model)
    finally:
        models.close()
    NLI_DIR.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        for filename, remote in NLI_FILES.items():
            destination = NLI_DIR / filename
            if destination.is_file():
                continue
            print(f'Downloading {NLI_REPO}/{remote}', flush=True)
            temporary = destination.with_suffix('.part')
            with client.stream('GET', f'https://huggingface.co/{NLI_REPO}/resolve/{NLI_REVISION}/{remote}') as response:
                response.raise_for_status()
                with temporary.open('wb') as target:
                    for chunk in response.iter_bytes():
                        target.write(chunk)
            temporary.replace(destination)


def _reachable(models):
    try:
        return models.client.get('/api/version', timeout=5).status_code == 200
    except httpx.HTTPError:
        return False


def _pull(model):
    print(f'Pulling {model} through {OLLAMA}', flush=True)
    last = None
    with httpx.Client(base_url=OLLAMA, trust_env=False, timeout=httpx.Timeout(None, connect=10)) as client:
        with client.stream('POST', '/api/pull', json={'model': model, 'stream': True}) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if event.get('error'):
                    raise SystemExit(f'Pulling {model} failed: {event["error"]}')
                status = event.get('status')
                if status != last:
                    print(f'  {status}', flush=True)
                    last = status


if __name__ == '__main__':
    main()
