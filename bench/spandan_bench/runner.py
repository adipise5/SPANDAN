"""Shared helpers for the real-model benchmark scripts (run on the authorised machine only).

Privacy rules enforced here: a --private output must be outside the repository; aggregate outputs are scanned for
document text before they are written (same rules as tests/test_no_real_text.py)."""

import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUJARATI_RUN = re.compile(r'[઀-૿][઀-૿\s.,:\-()0-9]{40,}')
DEVANAGARI_RUN = re.compile(r'[ऀ-ॿ][ऀ-ॿ\s.,:\-()0-9]{40,}')
PHONE = re.compile(r'(?<!\d)[6-9]\d{9}(?!\d)')


def load_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def private_path(path):
    """Refuse a private output inside the repository."""
    resolved = Path(path).resolve()
    if resolved == ROOT or ROOT in resolved.parents:
        raise SystemExit(f'Refusing: {path} is inside the repository. Case-level output must stay outside it.')
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def write_aggregate(path, data):
    text = json.dumps(data, indent=1, ensure_ascii=False)
    for pattern, what in ((GUJARATI_RUN, 'Gujarati text'), (DEVANAGARI_RUN, 'Devanagari text'), (PHONE, 'a phone number')):
        if pattern.search(text):
            raise SystemExit(f'Refusing to write {path}: the aggregate contains {what}.')
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding='utf-8')


def mask_reference(source, english):
    """Mask a reference English the way the translator is asked to write it: identifiers as the source's ⟦TAGn⟧
    tokens, and a glossary term's English word (threat for ધમકી) back as its ⟦TERMn⟧ token."""
    from spandan.rules import TOKEN, Masker
    masker = Masker([source])
    masked_source, masked_english = masker.mask(source), masker.mask(english)
    for token in TOKEN.findall(masked_source):
        gloss = masker.glossary.get(token)
        if gloss and token not in masked_english:
            masked_english = re.sub(rf'\b{re.escape(gloss)}\w*', token, masked_english, count=1, flags=re.I)
    return masked_source, masked_english


class FixedTranslationA:
    """Wrap real models so that 'Translation A' returns a given English (an injected error or a clean reference).

    Everything else (language id, frames, independent review, translation B, NLI) goes to the real local models, so
    the hold/pass decision is the real gate stack's decision on that English."""

    def __init__(self, models, repair_with_model=False):
        # v7.2: with repair_with_model, a repair request (retry_feedback set) goes to the real model A, so the
        # benchmark measures whether the repair loop fixes the injected error; otherwise the fixed English is
        # returned every round and the benchmark measures detection only, as before v7.
        self._models = models
        self.english = None
        self.repair_with_model = repair_with_model

    def __getattr__(self, name):
        return getattr(self._models, name)

    def chat(self, model, role, instruction, data, schema, trace, inventory, budget=700):
        if role == 'Translation A' and self.english is not None and not (
                self.repair_with_model and data.get('retry_feedback')):
            return schema.model_validate({'id': data['id'], 'english': self.english})
        return self._models.chat(model, role, instruction, data, schema, trace, inventory, budget)


def check_passage(validator, item, masker_cls):
    """Run the full Validator on one passage; return (verdict, slot, checks, seconds)."""
    source = item['source']
    passage = {'id': item.get('id', 'P'), 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
               'document_hash': 'bench', 'language_override': item.get('lang') or None}
    start = time.monotonic()
    result = validator.check(passage, masker_cls([source]), [], 'en')
    checks = result['attempts'][-1]['checks'] if result.get('attempts') else []
    return result, time.monotonic() - start, checks


def install_egress_guard():
    """Refuse every non-loopback connection from this benchmark process (O5), whichever SPANDAN version it imports.

    Loads spandan/netguard.py from this checkout by file path, so it also guards runs of old versions (bench_pipeline
    --repo <worktree of v1.0>) that have no guard of their own. SPANDAN_EGRESS_GUARD=0 turns it off.
    """
    import importlib.util
    import os
    if os.environ.get('SPANDAN_EGRESS_GUARD', '1') == '0':
        return None
    path = Path(__file__).resolve().parents[2] / 'spandan' / 'netguard.py'
    spec = importlib.util.spec_from_file_location('spandan_bench_netguard', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.check_model_url(os.environ.get('SPANDAN_OLLAMA_URL', 'http://127.0.0.1:11434'))
    module.install()
    return module
