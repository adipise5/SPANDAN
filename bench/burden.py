"""Officer burden baseline and before/after comparison (v7.1). Thin wrapper around spandan/burden.py.

    python bench/burden.py --data <data folder> --out <private dir>/burden_summary.json
    python bench/burden.py compare <before_summary.json> <after_summary.json>

Run it on the authorised machine against the real case database; share the summary (counts only).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from spandan.burden import main  # noqa: E402

if __name__ == '__main__':
    main()
