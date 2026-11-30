"""Extract the text of local FIRs and chargesheets with SPANDAN's own intake, one .txt per document.

    python bench/checklist/extract_texts.py --out <scratch folder> <folder> [<folder> ...]

Write the output outside the repository: the texts contain names, phone numbers and addresses of real people.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from spandan.intake import extract  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True)
    parser.add_argument('folders', nargs='+')
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for folder in args.folders:
        for path in sorted(Path(folder).iterdir()):
            if not path.is_file():
                continue
            try:
                text = '\n\n'.join(block for _, block in extract(path.name, path.read_bytes()))
            except Exception as error:
                print('skipped', path.name, type(error).__name__)
                continue
            (out / (path.stem + '.txt')).write_text(text, encoding='utf-8')
    print('texts in', out)


if __name__ == '__main__':
    main()
