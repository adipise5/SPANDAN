"""Train / dev / frozen-test rules (rule 4 of the project plan).

- Assignment is by document, never by passage, so every sentence of a FIR lands in one split.
- `assign(doc_ids, salt)` is a keyed hash of the id: reproducible, independent of file order, and not chosen by eye.
- The frozen test manifest lists the test ids and a sha256 over them. It is written once (`freeze`) and committed.
  Code that tunes anything (rules, prompts, thresholds, trust tables, optimisers) must call `tuning_ids(...)`, which
  raises if a frozen test id is present. Only the final scoring scripts call `frozen_test_ids(...)`.
- Documents the rules or prompts were written from (all 35 current FIRs were read by the author) are recorded as
  `seen_by_authors` and may never enter the frozen test; a frozen test needs documents nobody has tuned on.
"""

import hashlib
import json
from pathlib import Path

DEFAULT_FRACTIONS = {'train': 0.5, 'dev': 0.25, 'test': 0.25}


class FrozenTestLeak(RuntimeError):
    """A tuning step was given a document from the frozen test split."""


def _unit(doc_id, salt):
    value = int.from_bytes(hashlib.sha256(f'{salt}:{doc_id}'.encode()).digest()[:8], 'big')
    return value / 2 ** 64


def assign(doc_ids, salt, fractions=None, seen_by_authors=()):
    fractions = fractions or DEFAULT_FRACTIONS
    seen = set(seen_by_authors)
    cut_train = fractions['train']
    cut_dev = cut_train + fractions['dev']
    split = {}
    for doc_id in sorted(set(doc_ids)):
        u = _unit(doc_id, salt)
        name = 'train' if u < cut_train else 'dev' if u < cut_dev else 'test'
        if name == 'test' and doc_id in seen:
            name = 'dev'  # seen documents can still be measured, but never as frozen test
        split[doc_id] = name
    return split


def manifest_digest(test_ids):
    return hashlib.sha256('\n'.join(sorted(test_ids)).encode()).hexdigest()


def freeze(split, path, salt, note=''):
    path = Path(path)
    if path.exists():
        raise FileExistsError(f'{path} exists: the frozen test is written once. Delete it only with a recorded reason.')
    test = sorted(d for d, s in split.items() if s == 'test')
    path.write_text(json.dumps({'salt': salt, 'test_ids': test, 'sha256': manifest_digest(test), 'note': note,
                                'counts': {name: sum(s == name for s in split.values())
                                           for name in ('train', 'dev', 'test')}}, indent=1), encoding='utf-8')
    return path


def load_frozen(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if manifest_digest(data['test_ids']) != data['sha256']:
        raise ValueError(f'{path}: the frozen test list does not match its sha256')
    return data


def tuning_ids(doc_ids, frozen_path=None):
    """Return doc_ids unchanged, or raise FrozenTestLeak if any is in the frozen test manifest."""
    if frozen_path is None or not Path(frozen_path).exists():
        return list(doc_ids)
    frozen = set(load_frozen(frozen_path)['test_ids'])
    leaked = sorted(set(doc_ids) & frozen)
    if leaked:
        raise FrozenTestLeak(f'{len(leaked)} frozen test document(s) were passed to a tuning step.')
    return list(doc_ids)


def frozen_test_ids(frozen_path):
    return load_frozen(frozen_path)['test_ids']


def main(argv=None):
    """Freeze the split once on the authorised machine:

        python -m spandan_bench.splits --docs <private doc_ids.txt> --seen <private seen_ids.txt> \
            --salt <recorded salt> --out bench/spandan_bench/frozen_test.json --note "<why and when>"

    Run from bench/. Ids must be pseudonymous (no FIR numbers or names): the manifest is committed.
    """
    import argparse
    parser = argparse.ArgumentParser(description='Assign documents to train/dev/test and freeze the test list.')
    parser.add_argument('--docs', required=True, help='text file, one pseudonymous document id per line')
    parser.add_argument('--seen', help='ids the rules or prompts were written from; never placed in test')
    parser.add_argument('--salt', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--note', default='')
    args = parser.parse_args(argv)
    read = lambda p: [line.strip() for line in Path(p).read_text(encoding='utf-8').splitlines() if line.strip()]
    split = assign(read(args.docs), args.salt, seen_by_authors=read(args.seen) if args.seen else ())
    path = freeze(split, args.out, args.salt, args.note)
    counts = {name: sum(s == name for s in split.values()) for name in ('train', 'dev', 'test')}
    print(f'{path}: {counts}')


if __name__ == '__main__':
    main()
