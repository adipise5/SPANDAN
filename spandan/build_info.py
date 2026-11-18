"""Identify the application code actually serving the workspace, including its web assets."""

from functools import cache
from hashlib import sha256
from pathlib import Path


@cache
def application_revision():
    root = Path(__file__).parent
    digest = sha256()
    for path in sorted(root.rglob('*'), key=lambda item: item.relative_to(root).as_posix()):
        if not path.is_file() or '__pycache__' in path.parts:
            continue
        digest.update(path.relative_to(root).as_posix().encode('utf-8') + b'\0')
        digest.update(sha256(path.read_bytes().replace(b'\r\n', b'\n')).digest())
    return digest.hexdigest()
