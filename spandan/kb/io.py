"""Deterministic JSON Lines I/O for SPANDAN KB tables."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .schema import REGISTRY


ModelT = TypeVar('ModelT', bound=BaseModel)


TEXT_SUFFIXES = {'.json', '.jsonl', '.md', '.txt', '.csv', '.py', '.yaml', '.yml'}


def content_digest(data: bytes, name: str = '') -> str:
    """SHA-256 of a KB file. Text files are hashed with LF line endings so that a Windows
    checkout (git autocrlf) and a Linux checkout of the same release produce the same digest."""
    import hashlib
    if not name or PurePosixPath(name).suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b'\r\n', b'\n')
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    return content_digest(Path(path).read_bytes(), Path(path).name)


class JSONLValidationError(ValueError):
    """A JSONL row could not be decoded or did not match its contract."""

    def __init__(self, path: Path, line: int, detail: str):
        self.path = path
        self.line = line
        self.detail = detail
        super().__init__(f'{path}:{line}: {detail}')


def canonical_table_path(value: str | PurePosixPath) -> str:
    """Return a safe canonical KB-relative table path."""

    raw = str(value)
    if '\\' in raw:
        raise ValueError('KB table paths must use forward slashes')
    path = PurePosixPath(raw)
    if path.is_absolute() or not path.parts or '..' in path.parts or '.' in path.parts:
        raise ValueError('KB table path must be a normalized relative path')
    canonical = str(path)
    if canonical not in REGISTRY:
        raise KeyError(f'Unknown KB table: {canonical}')
    return canonical


def table_path(root: str | Path, relative: str | PurePosixPath) -> Path:
    """Resolve a registered relative path beneath a KB root."""

    canonical = canonical_table_path(relative)
    root_path = Path(root).resolve()
    result = (root_path / canonical).resolve()
    if root_path not in result.parents:
        raise ValueError('KB table path escapes the KB root')
    return result


def iter_jsonl(path: str | Path, model: type[ModelT]) -> Iterator[ModelT]:
    """Stream validated rows from a UTF-8 JSONL file."""

    source = Path(path)
    number = 1
    try:
        with source.open('r', encoding='utf-8') as stream:
            for number, raw in enumerate(stream, 1):
                if not raw.strip():
                    continue
                try:
                    yield model.model_validate_json(raw)
                except (ValidationError, ValueError, json.JSONDecodeError) as error:
                    raise JSONLValidationError(source, number, str(error)) from error
    except UnicodeDecodeError as error:
        raise JSONLValidationError(source, number, 'file is not valid UTF-8') from error


def load_jsonl(path: str | Path, model: type[ModelT]) -> list[ModelT]:
    """Load a complete validated JSONL table."""

    return list(iter_jsonl(path, model))


def load_table(root: str | Path, relative: str | PurePosixPath) -> list[BaseModel]:
    """Load one table using the model registered for its canonical path."""

    canonical = canonical_table_path(relative)
    return load_jsonl(table_path(root, canonical), REGISTRY[canonical])


def load_tables(root: str | Path, *, allow_missing: bool = False) -> dict[str, list[BaseModel]]:
    """Load every registered KB table in canonical order."""

    result: dict[str, list[BaseModel]] = {}
    for relative, model in REGISTRY.items():
        path = table_path(root, relative)
        if allow_missing and not path.is_file():
            result[relative] = []
        else:
            result[relative] = load_jsonl(path, model)
    return result


def _validated_row(value: BaseModel | Mapping[str, Any], model: type[ModelT]) -> ModelT:
    if isinstance(value, model):
        return value
    if isinstance(value, BaseModel):
        value = value.model_dump(mode='python', by_alias=True)
    return model.model_validate(value)


def write_jsonl(
    path: str | Path,
    rows: Iterable[BaseModel | Mapping[str, Any]],
    model: type[ModelT],
) -> int:
    """Validate and atomically write a deterministic UTF-8 JSONL table."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            'w', encoding='utf-8', newline='\n', dir=destination.parent,
            prefix=f'.{destination.name}.', suffix='.tmp', delete=False,
        ) as temporary:
            temporary_name = temporary.name
            for value in rows:
                row = _validated_row(value, model)
                payload = row.model_dump(mode='json', by_alias=True, exclude_none=False)
                temporary.write(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')))
                temporary.write('\n')
                count += 1
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, destination)
    except Exception:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)
        raise
    return count


def write_table(
    root: str | Path,
    relative: str | PurePosixPath,
    rows: Iterable[BaseModel | Mapping[str, Any]],
) -> int:
    """Write one registered table beneath a KB root."""

    canonical = canonical_table_path(relative)
    return write_jsonl(table_path(root, canonical), rows, REGISTRY[canonical])

