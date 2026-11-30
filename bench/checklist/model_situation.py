"""Ask a small local model (default qwen3:4b through Ollama) for the 24 situation facts of each FIR.

    python bench/checklist/model_situation.py --texts <folder> --out bench/checklist/results/model_situation_qwen3-4b.json

Each answer must quote the exact words of the FIR it rests on. A yes or no whose quote is not found in the FIR
(after collapsing spaces) is discarded and counted as an abstention: the model may not invent evidence. Temperature
0 and a fixed seed, so a rerun gives the same answers. Only counts and answers are written; no FIR text.
"""

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import regex  # noqa: E402

from spandan import brief as B  # noqa: E402
from spandan.checklist import FEATURES, GOLD_FEATURES  # noqa: E402
from run_benchmark import GOLD, doc_key  # noqa: E402

INSTRUCTION = (
    'You read a Gujarati police FIR and answer yes/no questions about the case. For each question answer "yes", '
    '"no" or "unknown". For "yes" or "no" copy the exact Gujarati words from the FIR that show it (at most 12 words, '
    'copied character for character). Answer "no" when the FIR describes the incident and the thing is absent; '
    'answer "unknown" only when the FIR does not let you decide. Questions:\n')


def schema():
    answer = {'type': 'object', 'properties': {'answer': {'type': 'string', 'enum': ['yes', 'no', 'unknown']},
                                               'quote': {'type': 'string'}}, 'required': ['answer', 'quote']}
    return {'type': 'object', 'properties': {f: answer for f in GOLD_FEATURES}, 'required': GOLD_FEATURES}


def ask(url, model, text):
    questions = '\n'.join(f'- {f}: {FEATURES[f][0]}' for f in GOLD_FEATURES)
    body = {'model': model, 'stream': False, 'think': False, 'format': schema(), 'keep_alive': '30m',
            'options': {'temperature': 0, 'seed': 7, 'num_ctx': 8192, 'num_predict': 2048},
            'messages': [{'role': 'system', 'content': INSTRUCTION + questions},
                         {'role': 'user', 'content': text}]}
    request = urllib.request.Request(url + '/api/chat', json.dumps(body).encode(), {'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=900) as response:
        return json.loads(json.loads(response.read())['message']['content'])


def squash(text):
    return regex.sub(r'\s+', '', text or '')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--texts', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--model', default='qwen3:4b')
    parser.add_argument('--url', default='http://127.0.0.1:11434')
    parser.add_argument('--chars', type=int, default=6000)
    args = parser.parse_args()
    out = {'model': args.model, 'chars': args.chars, 'answers': {}, 'stats': {}}
    for path in sorted(Path(args.texts).glob('1119*.txt')):
        key = doc_key(path.name)
        if key not in GOLD['documents']:
            continue
        text = path.read_text(encoding='utf-8')
        fields = B.extract_fields(text, path.name)
        facts = ((fields.get('brief_facts') or {}).get('value') or '')
        shown = (('Brief facts: ' + facts + '\n\n') if facts else '') + regex.sub(r'[ \t]+', ' ', text)[:args.chars]
        t0 = time.perf_counter()
        try:
            raw = ask(args.url, args.model, shown)
        except Exception as error:  # a failed call is an abstention on every fact, and is counted
            raw, failed = {}, repr(error)[:200]
        else:
            failed = None
        seconds = time.perf_counter() - t0
        flat = squash(text)
        answers, ungrounded = {}, 0
        for f in GOLD_FEATURES:
            item = raw.get(f) or {}
            value = {'yes': True, 'no': False}.get(item.get('answer'))
            quote = squash(item.get('quote'))
            if value is not None and (len(quote) < 4 or quote not in flat):
                ungrounded += 1
                value = None
            answers[f] = value
        out['answers'][key] = answers
        out['stats'][key] = {'seconds': round(seconds, 1), 'ungrounded': ungrounded, 'failed': failed}
        print(key, round(seconds, 1), 's, ungrounded', ungrounded, failed or '', flush=True)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
