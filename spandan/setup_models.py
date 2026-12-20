"""Download model weights only. The running application never downloads models."""

import json
import os
import shutil
import subprocess

import httpx

from .retrieval import DEFAULT_EMBED
from .models import (MODEL_LOCK, NLI_DIR, NLI_FILES, NLI_REPO, NLI_REVISION, NLI_SHA256, NLI_SUMS, OLLAMA, LocalModels,
                     file_sha256)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extra', action='store_true',
                        help='v7.7: also download the optional cross-lingual NLI and IndicTrans2 models')
    args = parser.parse_args(argv)
    if args.extra:
        extra()
    MODEL_LOCK.unlink(missing_ok=True)  # setup is the trusted step: re-record whatever it installs now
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
        wanted = {models.a, models.b, embed}
        lock = {'ollama': {name: digest for name, digest in models.inventory().items()
                           if name in wanted or name.split(':')[0] in wanted}}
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
            expected = NLI_SHA256.get(filename)
            if expected and file_sha256(temporary) != expected:
                temporary.unlink()
                raise SystemExit(f'{remote} does not match its pinned sha256; refusing it.')
            temporary.replace(destination)
    # Phase 1: record what was installed, so the running app can refuse a changed file or model build.
    NLI_SUMS.write_text(json.dumps({name: file_sha256(NLI_DIR / name) for name in NLI_FILES}, indent=1), encoding='utf-8')
    lock['nli'] = {'repo': NLI_REPO, 'revision': NLI_REVISION, 'files': json.loads(NLI_SUMS.read_text(encoding='utf-8'))}
    MODEL_LOCK.parent.mkdir(parents=True, exist_ok=True)
    MODEL_LOCK.write_text(json.dumps(lock, indent=1, sort_keys=True), encoding='utf-8')
    print(f'Recorded model digests in {MODEL_LOCK}', flush=True)


def extra():
    """v7.7: optional models, recorded by sha256 like the NLI model. Hugging Face is reached only in this step."""
    from .extra_models import MT_REPO, XNLI_FILES, XNLI_REPO, mt_dir, xnli_dir
    revision = os.environ.get('SPANDAN_XNLI_REVISION', 'main')  # pin a commit here once verified on the machine
    folder = xnli_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        for filename, remote in XNLI_FILES.items():
            destination = folder / filename
            if destination.is_file():
                continue
            print(f'Downloading {XNLI_REPO}/{remote}', flush=True)
            temporary = destination.with_suffix('.part')
            with client.stream('GET', f'https://huggingface.co/{XNLI_REPO}/resolve/{revision}/{remote}') as response:
                response.raise_for_status()
                with temporary.open('wb') as target:
                    for chunk in response.iter_bytes():
                        target.write(chunk)
            temporary.replace(destination)
    (folder / 'SHA256SUMS.json').write_text(json.dumps({name: file_sha256(folder / name) for name in XNLI_FILES},
                                                       indent=1), encoding='utf-8')
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print('Skipping IndicTrans2: install huggingface_hub, transformers, torch and IndicTransToolkit first.')
        return
    # Gated model: accept its terms on Hugging Face and set HF_TOKEN for this step only.
    target = mt_dir()
    snapshot_download(MT_REPO, local_dir=target, revision=os.environ.get('SPANDAN_MT_REVISION', 'main'))
    files = {p.name: file_sha256(p) for p in target.iterdir() if p.is_file() and p.name != 'SHA256SUMS.json'}
    (target / 'SHA256SUMS.json').write_text(json.dumps(files, indent=1), encoding='utf-8')
    print(f'Recorded optional model digests in {folder} and {target}', flush=True)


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
