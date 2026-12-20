"""v8.4: blind annotation sheet for comparing versions (authorised machine only).

    python bench/blind_sheet.py make --outputs <private>/compare/v6.jsonl <private>/compare/v7.jsonl ... \
        --passages <private>/frozen_passages.jsonl --salt <secret> --private-dir <private>/annotation
    # each annotator fills sheet.jsonl independently -> labels_A.jsonl, labels_B.jsonl
    #   {item, critical: true|false, types: [polarity|speaker|evidentiality|quantity|entity], note}
    python bench/blind_sheet.py expand --labels <private>/annotation/labels_A.jsonl \
        --key <private>/annotation/key.json --out <private>/annotation/labels_A_by_config.jsonl
    python bench/score_annotations.py --outputs <private>/compare/*.jsonl \
        --labels-a <private>/annotation/labels_A_by_config.jsonl --labels-b ... [--adjudicated ...] ...

`make` lists every RELEASED English once (identical English from two versions is one item), in a salted random order,
with no version label, so an annotator cannot tell which version wrote it or how many released it. key.json maps
items back to (version, doc, id) and stays with the person running the study, not with the annotators.
`expand` turns item labels back into the per-version rows score_annotations.py reads.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from spandan_bench.runner import load_jsonl, private_path  # noqa: E402


def make(outputs, passages, salt, folder):
    sources = {(p['doc'], p['id']): p for p in load_jsonl(passages)}
    items = {}
    for path in outputs:
        for row in load_jsonl(path):
            if not row.get('released') or not row.get('english'):
                continue
            unique = (row['doc'], row['id'], row['english'].strip())
            items.setdefault(unique, []).append([row['config'], row['doc'], row['id']])
    ordered = sorted(items, key=lambda u: hashlib.sha256((salt + json.dumps(u, ensure_ascii=False)).encode()).hexdigest())
    key, sheet = {}, []
    for number, unique in enumerate(ordered, 1):
        item = f'I{number:05d}'
        key[item] = items[unique]
        source = sources.get(unique[:2], {})
        sheet.append({'item': item, 'doc': unique[0], 'lang': source.get('lang'), 'source': source.get('source'),
                      'english': unique[2], 'critical': None, 'types': [], 'note': ''})
    folder = private_path(Path(folder) / 'sheet.jsonl').parent
    (folder / 'sheet.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in sheet),
                                        encoding='utf-8')
    (folder / 'key.json').write_text(json.dumps(key, indent=1), encoding='utf-8')
    return {'items': len(sheet), 'released_rows': sum(len(v) for v in key.values())}


def expand(labels, key_path, out):
    key = json.loads(Path(key_path).read_text(encoding='utf-8'))
    rows = []
    for label in load_jsonl(labels):
        if label.get('critical') is None:
            continue  # not labelled yet: left out, and score_annotations reports it as unscored
        for config, doc, passage in key[label['item']]:
            rows.append({'config': config, 'doc': doc, 'id': passage, 'critical': bool(label['critical']),
                         'types': label.get('types') or []})
    private_path(out).write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
    return {'labels': len(rows)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    m = sub.add_parser('make')
    m.add_argument('--outputs', nargs='+', required=True)
    m.add_argument('--passages', required=True)
    m.add_argument('--salt', required=True)
    m.add_argument('--private-dir', required=True)
    e = sub.add_parser('expand')
    e.add_argument('--labels', required=True)
    e.add_argument('--key', required=True)
    e.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    result = (make(args.outputs, args.passages, args.salt, args.private_dir) if args.command == 'make'
              else expand(args.labels, args.key, args.out))
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    main()
