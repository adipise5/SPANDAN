"""Prompt registry (Phase 2, O1): every fixed prompt the models are sent, hashed, and pinned to PROMPT_VERSION.

    python -m spandan.prompts            # show each prompt's sha256 and whether it matches the lock
    python -m spandan.prompts --write    # rewrite prompts.lock.json (refused unless PROMPT_VERSION changed)

prompts.lock.json records PROMPT_VERSION, the sha256 of each registered prompt and a digest over all of them.
tests/test_phase2_prompts.py fails when a prompt text differs from the lock, so a prompt cannot change without a new
PROMPT_VERSION and a new lock (v4.0 changed REVIEW_PROMPT without a bump; replay could not tell). Every model call
also records the sha256 of the exact system prompt it sent (LocalModels.chat, 'prompt_sha256'), so a stored trace
can be matched to a registered prompt even for prompts built at run time.
"""

import hashlib
import importlib
import json
import sys
from pathlib import Path

LOCK = Path(__file__).with_name('prompts.lock.json')

# (module, attribute). Add a prompt here when you add one.
REGISTRY = (
    ('spandan.models', 'SYSTEM_SUFFIX'),
    ('spandan.validation', 'LANGUAGE_PROMPT'),
    ('spandan.validation', 'TRANSLATION_PROMPT'),
    ('spandan.validation', 'REVIEW_PROMPT'),
    ('spandan.validation', 'FRAME_PROMPT'),
    ('spandan.validation', 'ROLE_PROMPT'),
    ('spandan.claims', 'EXTRACT'),
    ('spandan.claims', 'VERIFY'),
    ('spandan.evidence', 'EXTRACT'),
    ('spandan.evidence', 'VERIFY'),
    ('spandan.quality', 'ASK_PROMPT'),
    ('spandan.component3', 'ELEMENT_PROPOSAL_PROMPT'),
    ('spandan.component3', 'ELEMENT_VERIFY_PROMPT'),
    ('spandan.component3', 'COUNTER_PROMPT'),
    ('spandan.reader', 'FACT_INSTRUCTION'),
    ('spandan.reader', 'DONE_INSTRUCTION'),
    ('spandan.reader', 'CHOICE_INSTRUCTION'),
    ('spandan.reader', 'GLOSS'),
)


def sha256(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def current():
    """{'module.NAME': sha256} for every registered prompt."""
    out = {}
    for module, name in REGISTRY:
        value = getattr(importlib.import_module(module), name)
        if not isinstance(value, str):
            raise TypeError(f'{module}.{name} is not a string prompt')
        out[f'{module}.{name}'] = sha256(value)
    return out


def digest(hashes):
    return sha256(json.dumps(hashes, sort_keys=True))


_DIGEST = []


def registry_digest():
    """Digest over every registered prompt, computed once per process; stored on each passage result."""
    if not _DIGEST:
        _DIGEST.append(digest(current()))
    return _DIGEST[0]


def version():
    from .models import PROMPT_VERSION
    return PROMPT_VERSION


def lock():
    try:
        return json.loads(LOCK.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def changed():
    """Registered prompts whose text differs from the lock (added, removed or edited)."""
    locked, now = lock().get('prompts', {}), current()
    return sorted(k for k in set(locked) | set(now) if locked.get(k) != now.get(k))


def write():
    old = lock()
    now = current()
    if old and old.get('prompts') != now and old.get('prompt_version') == version():
        raise SystemExit(f'Prompts changed ({", ".join(changed())}) but PROMPT_VERSION is still {version()}. '
                         'Bump PROMPT_VERSION in spandan/models.py first.')
    LOCK.write_text(json.dumps({'prompt_version': version(), 'digest': digest(now), 'prompts': now}, indent=1) + '\n',
                    encoding='utf-8')
    return LOCK


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if '--write' in argv:
        print(write())
        return
    diff = changed()
    for name, value in current().items():
        print(f'{"CHANGED" if name in diff else "ok":8s} {value[:16]}  {name}')
    print(f'PROMPT_VERSION {version()}; lock {lock().get("prompt_version")}; digest {digest(current())[:16]}')
    sys.exit(1 if diff or lock().get('prompt_version') != version() else 0)


if __name__ == '__main__':
    main()
