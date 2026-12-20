"""v7.7 optional models: a direct source-to-English NLI check and a dedicated translation model.

Both are OFF unless their files are installed (by `python -m spandan.setup_models --extra`, a separate download step;
the running application never downloads anything). When present:

1. Cross-lingual NLI (`SPANDAN_XNLI_DIR`, default models/xnli). A multilingual NLI model (planned:
   MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7, ONNX export, MIT licence per its model card) compares
   the ORIGINAL language passage with the English directly. Before v7 the NLI model only compared English A with
   English B (Phase 0 gap: "no direct source-to-English check"). In validation it is an L2 check that holds the
   passage on contradiction and fails closed when it cannot run, like the Phase 1 NLI check. The label order is read
   from the model's config.json (id2label), never assumed.
2. Dedicated MT (`SPANDAN_MT_DIR`, default models/mt). IndicTrans2 Indic->English distilled 200M (AI4Bharat; gated on
   Hugging Face: the person accepts its terms before download). Its English is a third candidate (C) for the officer's
   question card, and its agreement with model A (NLI contradiction A<->C) is a calibration signal. It never releases
   or holds anything by itself. Needs the optional packages `transformers`, `torch` and `IndicTransToolkit`.

Every file's sha256 is recorded at setup (SHA256SUMS.json next to the files) and checked when loaded, as for the
Phase 1 NLI model. RAM and latency on the target workstation are NOT measured yet.
"""

import json
import os
from functools import lru_cache
from pathlib import Path

from . import languages
from .models import ModelError, NLIInputTooLong, file_sha256, recorded_json

XNLI_REPO = 'MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7'
XNLI_FILES = {'tokenizer.json': 'tokenizer.json', 'config.json': 'config.json', 'model.onnx': 'onnx/model.onnx'}
MT_REPO = 'ai4bharat/indictrans2-indic-en-dist-200M'
# v7.9: every IndicTrans2 direction comes from the language registry (all 22 scheduled languages, with the script
# variants for Kashmiri, Sindhi and Manipuri); before v7.9 only 11 languages had a code here.
MT_CODES = {code: lang.mt[lang.scripts[0]] for code, lang in languages.LANGUAGES.items()
            if code != 'en' and lang.mt.get(lang.scripts[0])}



def xnli_dir():
    return Path(os.environ.get('SPANDAN_XNLI_DIR', 'models/xnli'))


def mt_dir():
    return Path(os.environ.get('SPANDAN_MT_DIR', 'models/mt'))


def _verify(folder, names):
    recorded = recorded_json(folder / 'SHA256SUMS.json')
    for name in names:
        if name in recorded and (folder / name).is_file() and file_sha256(folder / name) != recorded[name]:
            raise ModelError(f'{folder / name} does not match its recorded sha256. Run the model setup again.')


class CrossLingualNLI:
    """ONNX multilingual NLI. entailment([(premise, hypothesis)]) -> [{entailment, neutral, contradiction}]."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self._runtime = None

    @property
    def available(self):
        return all((self.folder / name).is_file() for name in XNLI_FILES)

    def runtime(self):
        if self._runtime is None:
            if not self.available:
                raise ModelError('Cross-lingual NLI files are not installed.')
            _verify(self.folder, XNLI_FILES)
            try:
                import onnxruntime
                from tokenizers import Tokenizer
                labels = json.loads((self.folder / 'config.json').read_text(encoding='utf-8'))['id2label']
                order = {int(k): v.lower() for k, v in labels.items()}
                tokenizer = Tokenizer.from_file(str(self.folder / 'tokenizer.json'))
                tokenizer.no_truncation()
                tokenizer.enable_padding()
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = 2
                session = onnxruntime.InferenceSession(str(self.folder / 'model.onnx'), sess_options=options,
                                                       providers=['CPUExecutionProvider'])
            except ModelError:
                raise
            except Exception as error:
                raise ModelError('Cross-lingual NLI could not be loaded.') from error
            self._runtime = tokenizer, session, order
        return self._runtime

    def entailment(self, pairs):
        import numpy as np
        tokenizer, session, order = self.runtime()
        encodings = tokenizer.encode_batch(pairs)
        if any(len(e.ids) > 512 for e in encodings):
            raise NLIInputTooLong('A pair exceeds the cross-lingual NLI context.')
        fields = {'input_ids': [e.ids for e in encodings], 'attention_mask': [e.attention_mask for e in encodings],
                  'token_type_ids': [e.type_ids for e in encodings]}
        try:
            logits = session.run(None, {i.name: np.asarray(fields[i.name], dtype=np.int64)
                                        for i in session.get_inputs() if i.name in fields})[0]
        except Exception as error:
            raise ModelError('Cross-lingual NLI inference failed.') from error
        probabilities = np.exp(logits - logits.max(axis=1, keepdims=True))
        probabilities /= probabilities.sum(axis=1, keepdims=True)
        return [{order[i]: round(float(row[i]), 4) for i in range(len(row))} for row in probabilities]


class IndicMT:
    """IndicTrans2 Indic->English. translate(text, language_code) -> English. Optional dependencies, loaded lazily."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self._runtime = None

    @property
    def available(self):
        return (self.folder / 'config.json').is_file()

    def runtime(self):
        if self._runtime is None:
            if not self.available:
                raise ModelError('The translation model is not installed.')
            _verify(self.folder, [p.name for p in self.folder.iterdir() if p.is_file() and p.name != 'SHA256SUMS.json'])
            try:
                import torch
                from IndicTransToolkit.processor import IndicProcessor
                from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
                tokenizer = AutoTokenizer.from_pretrained(self.folder, trust_remote_code=True, local_files_only=True)
                model = AutoModelForSeq2SeqLM.from_pretrained(self.folder, trust_remote_code=True,
                                                              local_files_only=True)
                model.eval()
                torch.set_num_threads(2)
            except Exception as error:
                raise ModelError('The translation model could not be loaded (optional packages missing?).') from error
            self._runtime = tokenizer, model, IndicProcessor(inference=True), torch
        return self._runtime

    def translate(self, text, language):
        code = languages.mt_code(language, languages.main_script(text))
        if not code:
            raise ModelError(f'No translation model direction for {language}.')
        tokenizer, model, processor, torch = self.runtime()
        try:
            batch = processor.preprocess_batch([text], src_lang=code, tgt_lang='eng_Latn')
            inputs = tokenizer(batch, truncation=True, padding='longest', return_tensors='pt')
            with torch.no_grad():
                output = model.generate(**inputs, num_beams=4, max_length=512)
            decoded = tokenizer.batch_decode(output, skip_special_tokens=True, clean_up_tokenization_spaces=True)
            return processor.postprocess_batch(decoded, lang='eng_Latn')[0]
        except Exception as error:
            raise ModelError('The translation model failed on this passage.') from error


@lru_cache(maxsize=None)
def _load(kind, folder):
    model = CrossLingualNLI(folder) if kind == 'xnli' else IndicMT(folder)
    return model if model.available else None


def cross_lingual_nli():
    """The installed cross-lingual NLI model, or None (off)."""
    if os.environ.get('SPANDAN_XNLI', '1') == '0':
        return None
    return _load('xnli', str(xnli_dir()))


def indic_mt():
    """The installed translation model, or None (off)."""
    if os.environ.get('SPANDAN_MT', '1') == '0':
        return None
    return _load('mt', str(mt_dir()))
