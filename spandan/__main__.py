import os
from pathlib import Path

import uvicorn

BUNDLED_KB = Path(__file__).resolve().parent.parent / 'kb'

if __name__ == '__main__':
    port = int(os.environ.get('SPANDAN_PORT', '8765'))
    # Demo mode uses the bundled draft KB unless told otherwise (SPANDAN_KB_DIR=none turns it off).
    # Pilot mode never picks a KB implicitly: it must be a signed release chosen by the administrator.
    if os.environ.get('SPANDAN_MODE', 'demo') != 'pilot' and 'SPANDAN_KB_DIR' not in os.environ \
            and (BUNDLED_KB / 'RELEASE.json').is_file():
        os.environ['SPANDAN_KB_DIR'] = str(BUNDLED_KB)
    if os.environ.get('SPANDAN_KB_DIR', '').lower() == 'none':
        del os.environ['SPANDAN_KB_DIR']
    print(f'\n  SPANDAN workspace: http://127.0.0.1:{port}/'
          f'\n  Legal KB: {os.environ.get("SPANDAN_KB_DIR", "not configured")}'
          '\n  (Ollama serves its own API on 11434 and may open its own chat page; that is not SPANDAN.)\n',
          flush=True)
    # Phase 1 (O5): from here on this process may connect only to loopback and the allow-listed model host.
    if os.environ.get('SPANDAN_EGRESS_GUARD', '1') != '0':
        from spandan import netguard
        from spandan.models import OLLAMA
        netguard.check_model_url(OLLAMA)
        netguard.install()
        print('  Network: runtime egress guard on (loopback'
              + (', ' + os.environ['SPANDAN_ALLOWED_MODEL_HOSTS'] if os.environ.get('SPANDAN_ALLOWED_MODEL_HOSTS') else '')
              + ' only)\n', flush=True)
    # Docker binds 0.0.0.0 inside the container; compose publishes the port on the host's loopback only.
    host = os.environ.get('SPANDAN_HOST', '127.0.0.1')
    uvicorn.run('spandan.app:app', host=host, port=port,
                workers=1, proxy_headers=False, access_log=False)
