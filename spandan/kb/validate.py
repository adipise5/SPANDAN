"""Fail-closed validation for the versioned SPANDAN knowledge base.

This module validates structure and provenance, never legal correctness.  It
does not fill missing law, choose between conflicting sources, or change a
row's review status; those decisions remain with the project lead and legal
expert.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal, Mapping
from zipfile import BadZipFile, ZipFile

from .io import file_digest


Severity = Literal['error', 'warning', 'info']


@dataclass(frozen=True)
class Finding:
    """One actionable validation result."""

    severity: Severity
    code: str
    message: str
    path: str | None = None
    line: int | None = None
    row_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationReport:
    """Machine-readable and human-readable validation result."""

    root: str
    checked_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec='seconds'))
    findings: list[Finding] = field(default_factory=list)
    files_checked: int = 0
    rows_checked: int = 0

    def add(
        self,
        severity: Severity,
        code: str,
        message: str,
        *,
        path: str | None = None,
        line: int | None = None,
        row_id: str | None = None,
        **detail: Any,
    ) -> None:
        self.findings.append(Finding(severity, code, message, path, line, row_id, detail))

    @property
    def counts(self) -> dict[str, int]:
        counts = Counter(finding.severity for finding in self.findings)
        return {severity: counts[severity] for severity in ('error', 'warning', 'info')}

    @property
    def ok(self) -> bool:
        return self.counts['error'] == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            'ok': self.ok,
            'root': self.root,
            'checked_at': self.checked_at,
            'files_checked': self.files_checked,
            'rows_checked': self.rows_checked,
            'counts': self.counts,
            'findings': [finding.to_dict() for finding in self.findings],
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def summary(self) -> str:
        counts = self.counts
        state = 'PASS' if self.ok else 'FAIL'
        return (
            f"{state}: {counts['error']} error(s), {counts['warning']} warning(s), "
            f"{counts['info']} information finding(s); {self.rows_checked} row(s) in "
            f"{self.files_checked} file(s) checked."
        )


@dataclass(frozen=True)
class _Row:
    path: str
    line: int
    data: dict[str, Any]

    @property
    def identifier(self) -> str | None:
        return _raw_id(self.data)


RULE_PATHS = {
    'law/provisions.jsonl',
    'law/schedule.jsonl',
    'law/elements.jsonl',
    'law/exceptions.jsonl',
    'law/neighbours.jsonl',
    'law/old_new_map.jsonl',
    'law/special_law_detection.jsonl',
    'procedure/procedure_rules.jsonl',
    'procedure/evidence_requirements.jsonl',
    'fir/fir_fields.jsonl',
    'fir/drafting_rules.jsonl',
    'fir/missing_info.jsonl',
    'interpretation/judgments.jsonl',
    'language/glossary.jsonl',
}

OFFENCE_KINDS = {'offence', 'punishment', 'offence_definition', 'penalty'}
# Tables a draft release may leave empty; an empty one is reported as a warning, not an error.
OPTIONAL_TABLES = {
    'interpretation/judgments.jsonl', 'cases/historical_cases.jsonl', 'tests/golden_cases.jsonl',
    'law/old_new_map.jsonl', 'law/special_law_detection.jsonl', 'language/glossary.jsonl',
    'law/exceptions.jsonl', 'law/neighbours.jsonl', 'procedure/evidence_requirements.jsonl',
}


def load_scope(root):
    """Offences this release covers, from scope.json. None means every BNS offence is in scope."""
    path = Path(root) / 'scope.json'
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    return set(data.get('offences', []))
ACTIVE_STATUSES = {'draft', 'approved', 'conflict', 'ready_for_review'}
SHA256 = re.compile(r'^[0-9a-f]{64}$')
OLD_PROVISION = re.compile(r'^(?:IPC|CrPC|IEA|Evidence(?: Act)?):', re.I)

PRIVACY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('email', re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')),
    ('phone', re.compile(r'(?<![\d+])(?:\+91[ -]?)?[6-9]\d(?:[ -]?\d){8}(?![ -]?\d)')),
    ('identity_number', re.compile(r'(?<!\d)\d(?:[ -]?\d){11}(?![ -]?\d)')),
    ('vehicle_number', re.compile(r'\b[A-Z]{2}[ -]?\d{2}[ -]?[A-Z]{1,3}[ -]?\d{4}\b', re.I)),
    ('labelled_name', re.compile(r"\b(?:name|father(?:'s)? name|mother(?:'s)? name|victim)\s*[:=-]\s*[^,\n\d]{3,}", re.I)),
    ('address', re.compile(r'\b(?:address|house|flat|plot|door)\s*(?:no\.?\s*)?[:#=-]?\s*\d+[\w /.-]{2,}', re.I)),
    ('postal_code', re.compile(r'\b(?:pin|postal code)\s*[:=-]?\s*[1-9]\d{5}\b', re.I)),
)


def _normalise_path(path: str | Path) -> str:
    return Path(path).as_posix().lstrip('./')


def _dump_model(value: Any) -> dict[str, Any]:
    if hasattr(value, 'model_dump'):
        return value.model_dump(mode='json', by_alias=True)
    if isinstance(value, dict):
        return value
    raise TypeError(f'Unsupported validated row type: {type(value).__name__}')


def _raw_id(row: Mapping[str, Any]) -> str | None:
    for field_name in ('id', 'chunk_id', 'case_id', 'source_id'):
        value = row.get(field_name)
        if isinstance(value, str):
            return value
    return None


def _load_rows(
    root: Path,
    registry: Mapping[str | Path, Any],
    report: ValidationReport,
) -> dict[str, list[_Row]]:
    loaded: dict[str, list[_Row]] = {}
    global_ids: dict[tuple[str, int | None], _Row] = {}
    for registered_path, model in registry.items():
        relative = _normalise_path(registered_path)
        path = root / relative
        rows: list[_Row] = []
        loaded[relative] = rows
        if not path.is_file():
            report.add('error', 'file.missing', 'Required JSONL file is missing.', path=relative)
            continue
        report.files_checked += 1
        try:
            lines = path.read_text(encoding='utf-8').splitlines()
        except (OSError, UnicodeError) as error:
            report.add(
                'error', 'file.unreadable', 'JSONL file is not readable UTF-8.', path=relative,
                error=type(error).__name__,
            )
            continue
        populated = 0
        for number, text in enumerate(lines, 1):
            if not text.strip():
                continue
            populated += 1
            try:
                raw = json.loads(text)
            except json.JSONDecodeError as error:
                report.add(
                    'error', 'schema.invalid_json', 'Line is not valid JSON.', path=relative,
                    line=number, column=error.colno,
                )
                continue
            if not isinstance(raw, dict):
                report.add(
                    'error', 'schema.not_object', 'Each JSONL line must contain one JSON object.',
                    path=relative, line=number,
                )
                continue
            try:
                validated = model.model_validate(raw) if hasattr(model, 'model_validate') else model(raw)
                data = _dump_model(validated)
            except Exception as error:  # Pydantic versions expose different error classes.
                details = _json_safe(error.errors(include_url=False)) if hasattr(error, 'errors') else str(error)
                report.add(
                    'error', 'schema.invalid_row', 'Row does not satisfy its data contract.',
                    path=relative, line=number, row_id=_raw_id(raw), errors=details,
                )
                continue
            row = _Row(relative, number, data)
            rows.append(row)
            report.rows_checked += 1
            identifier = row.identifier
            if identifier:
                identity = (identifier, data.get('version') if relative in RULE_PATHS else None)
                previous = global_ids.get(identity)
                if previous:
                    report.add(
                        'error', 'id.duplicate', 'A stable identifier is reused.', path=relative,
                        line=number, row_id=identifier, first_path=previous.path, first_line=previous.line,
                    )
                else:
                    global_ids[identity] = row
        if populated == 0:
            if relative in OPTIONAL_TABLES:
                report.add('warning', 'file.empty_optional', 'Optional JSONL file contains no rows.', path=relative)
            else:
                report.add('error', 'file.empty', 'Required JSONL file contains no rows.', path=relative)
    return loaded


def _rows(data: Mapping[str, list[_Row]], path: str) -> list[_Row]:
    return data.get(path, [])


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def _source_checks(root: Path, data: Mapping[str, list[_Row]], report: ValidationReport) -> dict[str, _Row]:
    sources = {row.data['source_id']: row for row in _rows(data, 'sources/sources.jsonl')}
    for row in sources.values():
        item = row.data
        file_name = item.get('file')
        digest = item.get('sha256')
        if not file_name:
            report.add(
                'error', 'source.file_missing', 'Source metadata has no local original file.',
                path=row.path, line=row.line, row_id=row.identifier,
            )
            continue
        source_path = _inside(root, file_name)
        if source_path is None:
            report.add(
                'error', 'source.unsafe_path', 'Source file must remain inside the KB folder.',
                path=row.path, line=row.line, row_id=row.identifier, file=file_name,
            )
            continue
        if not source_path.is_file():
            report.add(
                'error', 'source.file_not_found', 'The registered source file does not exist.',
                path=row.path, line=row.line, row_id=row.identifier, file=file_name,
            )
            continue
        if not isinstance(digest, str) or not SHA256.fullmatch(digest.casefold()):
            report.add(
                'error', 'source.invalid_sha256', 'Source SHA-256 must contain 64 hexadecimal characters.',
                path=row.path, line=row.line, row_id=row.identifier,
            )
        else:
            actual = _file_digest(source_path)
            if actual != digest.casefold():
                report.add(
                    'error', 'source.checksum_mismatch', 'Source file checksum differs from its registry row.',
                    path=row.path, line=row.line, row_id=row.identifier, expected=digest, observed=actual,
                )
    return sources


def _inside(root: Path, relative: str | Path) -> Path | None:
    try:
        candidate = (root / relative).resolve()
        candidate.relative_to(root.resolve())
        return candidate
    except (OSError, ValueError):
        return None


def _file_digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def _citation_checks(
    data: Mapping[str, list[_Row]], sources: Mapping[str, _Row], report: ValidationReport,
) -> None:
    for relative, rows in data.items():
        for row in rows:
            citations = row.data.get('sources')
            if relative in RULE_PATHS and not citations:
                report.add(
                    'error', 'citation.missing', 'Every legal rule row must cite at least one source.',
                    path=row.path, line=row.line, row_id=row.identifier,
                )
                continue
            if not isinstance(citations, list):
                continue
            for index, citation in enumerate(citations):
                if not isinstance(citation, dict):
                    report.add(
                        'error', 'citation.invalid', 'Citation must contain source_id and locator.',
                        path=row.path, line=row.line, row_id=row.identifier, citation_index=index,
                    )
                    continue
                source_id = citation.get('source_id')
                locator = citation.get('locator')
                if source_id not in sources:
                    report.add(
                        'error', 'citation.unknown_source', 'Citation references an unregistered source.',
                        path=row.path, line=row.line, row_id=row.identifier, source_id=source_id,
                    )
                if not isinstance(locator, str) or not locator.strip():
                    report.add(
                        'error', 'citation.missing_locator', 'Citation requires an exact locator.',
                        path=row.path, line=row.line, row_id=row.identifier, source_id=source_id,
                    )
            if row.data.get('status') == 'conflict' and len(citations) < 2:
                report.add(
                    'error', 'conflict.sources', 'A conflict row must preserve at least two source citations.',
                    path=row.path, line=row.line, row_id=row.identifier,
                )

    for row in _rows(data, 'corpus/chunks.jsonl'):
        source_id = row.data.get('source_id')
        if source_id not in sources:
            report.add(
                'error', 'citation.unknown_source', 'Search chunk references an unregistered source.',
                path=row.path, line=row.line, row_id=row.identifier, source_id=source_id,
            )
        if not str(row.data.get('locator') or '').strip():
            report.add(
                'error', 'citation.missing_locator', 'Search chunk requires an exact source locator.',
                path=row.path, line=row.line, row_id=row.identifier,
            )


def _date_checks(data: Mapping[str, list[_Row]], report: ValidationReport) -> None:
    for relative, rows in data.items():
        versions = defaultdict(list)
        for row in rows:
            item = row.data
            if relative in RULE_PATHS and item.get('status') in ACTIVE_STATUSES and not item.get('effective_from'):
                report.add(
                    'error', 'date.missing_effective_from', 'A current rule requires effective_from.',
                    path=row.path, line=row.line, row_id=row.identifier,
                )
            start = _date(item.get('effective_from'))
            end = _date(item.get('effective_to'))
            if relative in RULE_PATHS and start:
                versions[row.identifier].append((start, end or date.max, row))
            if item.get('effective_from') and start is None:
                report.add(
                    'error', 'date.invalid_effective_from', 'effective_from must be an ISO calendar date.',
                    path=row.path, line=row.line, row_id=row.identifier,
                )
            if item.get('effective_to') and end is None:
                report.add(
                    'error', 'date.invalid_effective_to', 'effective_to must be an ISO calendar date.',
                    path=row.path, line=row.line, row_id=row.identifier,
                )
            if start and end and start > end:
                report.add(
                    'error', 'date.reversed', 'effective_from is later than effective_to.',
                    path=row.path, line=row.line, row_id=row.identifier,
                )
        for history in versions.values():
            last_end = date.min
            for start, end, row in sorted(history, key=lambda item: (item[0], item[2].line)):
                if start <= last_end:
                    report.add(
                        'error', 'date.overlapping_versions', 'Versions of the same rule overlap.',
                        path=row.path, line=row.line, row_id=row.identifier,
                    )
                last_end = max(last_end, end)


def _date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _link_checks(data: Mapping[str, list[_Row]], report: ValidationReport) -> tuple[set[str], set[str], set[str]]:
    provisions = {row.identifier for row in _rows(data, 'law/provisions.jsonl') if row.identifier}
    elements = {row.identifier for row in _rows(data, 'law/elements.jsonl') if row.identifier}
    steps = {row.identifier for row in _rows(data, 'procedure/procedure_rules.jsonl') if row.identifier}

    def require(row: _Row, values: Any, valid: set[str], code: str, field_name: str, *, old_ok: bool = False) -> None:
        if values is None:
            return
        items = values if isinstance(values, list) else [values]
        for value in items:
            if not isinstance(value, str):
                continue
            if old_ok and OLD_PROVISION.match(value):
                continue
            if value not in valid:
                report.add(
                    'error', code, f'{field_name} references an identifier that does not exist.',
                    path=row.path, line=row.line, row_id=row.identifier, field=field_name, target=value,
                )

    for row in _rows(data, 'law/provisions.jsonl'):
        require(row, row.data.get('linked'), provisions, 'link.unknown_provision', 'linked')
    for path, field_name in (
        ('law/schedule.jsonl', 'provision'),
        ('law/elements.jsonl', 'provision'),
    ):
        for row in _rows(data, path):
            require(row, row.data.get(field_name), provisions, 'link.unknown_provision', field_name)
    for row in _rows(data, 'law/exceptions.jsonl'):
        require(row, row.data.get('applies_to'), provisions, 'link.unknown_provision', 'applies_to')
    for row in _rows(data, 'law/schedule.jsonl'):
        require(row, row.data.get('checklist_provisions'), provisions, 'link.unknown_provision', 'checklist_provisions')
    for row in _rows(data, 'law/neighbours.jsonl'):
        require(row, row.data.get('from'), provisions, 'link.unknown_provision', 'from')
        require(row, row.data.get('to'), provisions, 'link.unknown_provision', 'to')
    for row in _rows(data, 'law/old_new_map.jsonl'):
        require(row, row.data.get('new'), provisions, 'link.unknown_provision', 'new')
    for row in _rows(data, 'fir/missing_info.jsonl'):
        require(row, row.data.get('applies_to'), provisions, 'link.unknown_provision', 'applies_to')
    for path in ('procedure/procedure_rules.jsonl', 'procedure/evidence_requirements.jsonl'):
        for row in _rows(data, path):
            require(row, row.data.get('legal_basis'), provisions, 'link.unknown_provision', 'legal_basis', old_ok=True)
            require(row, row.data.get('applies_to'), provisions, 'link.unknown_provision', 'applies_to')
    for row in _rows(data, 'procedure/evidence_requirements.jsonl'):
        require(row, row.data.get('applies_to_elements'), elements, 'link.unknown_element', 'applies_to_elements')
    investigation_steps = {row.identifier for row in _rows(data, 'procedure/procedure_rules.jsonl')
                           if row.data.get('investigation')}
    for row in _rows(data, 'procedure/procedure_rules.jsonl'):
        spec = row.data.get('investigation')
        if spec:
            require(row, spec['prerequisites'], investigation_steps, 'link.unknown_step', 'investigation.prerequisites')
    for row in _rows(data, 'interpretation/judgments.jsonl'):
        require(row, row.data.get('provisions'), provisions, 'link.unknown_provision', 'provisions', old_ok=True)
        require(row, row.data.get('elements'), elements, 'link.unknown_element', 'elements')
    for row in _rows(data, 'corpus/chunks.jsonl'):
        require(row, row.data.get('provisions'), provisions, 'link.unknown_provision', 'provisions', old_ok=True)
    for row in _rows(data, 'cases/historical_cases.jsonl'):
        require(row, row.data.get('mapped_sections'), provisions, 'link.unknown_provision', 'mapped_sections')
    for row in _rows(data, 'tests/golden_cases.jsonl'):
        for expected in row.data.get('expected_sections') or []:
            if isinstance(expected, dict):
                require(row, expected.get('provision'), provisions, 'link.unknown_provision', 'expected_sections.provision')
                element_map = expected.get('elements') or {}
                require(row, list(element_map), elements, 'link.unknown_element', 'expected_sections.elements')
        for withheld in row.data.get('expected_withheld') or []:
            if isinstance(withheld, dict):
                require(row, withheld.get('provision'), provisions, 'link.unknown_provision', 'expected_withheld.provision')
        require(row, row.data.get('expected_steps'), steps, 'link.unknown_step', 'expected_steps')
    return provisions, elements, steps


def _duplicate_checks(data: Mapping[str, list[_Row]], report: ValidationReport) -> None:
    checks = (
        ('law/elements.jsonl', lambda row: (row.get('provision'), _key(row.get('element'))), 'duplicate.element'),
        (
            'procedure/procedure_rules.jsonl',
            lambda row: (row.get('legal_basis'), _key(row.get('step')), _stable_json(row.get('trigger'))),
            'duplicate.procedure_step',
        ),
    )
    for path, signature, code in checks:
        seen: dict[Any, _Row] = {}
        for row in _rows(data, path):
            if row.data.get('status') in ('deprecated', 'conflict'):
                continue
            key = signature(row.data)
            if key in seen:
                first = seen[key]
                report.add(
                    'error', code, 'Two active rows describe the same rule.', path=row.path,
                    line=row.line, row_id=row.identifier, first_id=first.identifier, first_line=first.line,
                )
            else:
                seen[key] = row


def _key(value: Any) -> str:
    return re.sub(r'\s+', ' ', str(value or '').strip().casefold())


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _statute_text_checks(
    root: Path,
    data: Mapping[str, list[_Row]],
    sources: Mapping[str, _Row],
    report: ValidationReport,
) -> None:
    cache: dict[str, str | None] = {}
    for row in _rows(data, 'law/provisions.jsonl'):
        citations = row.data.get('sources') or []
        source_ids = [
            citation.get('source_id') for citation in citations
            if isinstance(citation, dict) and citation.get('source_id') in sources
        ]
        if not source_ids:
            continue
        available: list[str] = []
        unavailable: list[str] = []
        for source_id in source_ids:
            if source_id not in cache:
                cache[source_id] = _source_text(root, sources[source_id].data)
            text = cache[source_id]
            (available if text else unavailable).append(source_id)
        if not available:
            report.add(
                'error', 'statute.source_unreadable',
                'No cited source could be text-extracted for statutory text verification.',
                path=row.path, line=row.line, row_id=row.identifier, sources=unavailable,
            )
            continue
        corpora = [_normalise_text(cache[source_id] or '') for source_id in available]
        for field_name in ('text', 'explanations', 'illustrations', 'provisos'):
            values = row.data.get(field_name)
            if values is None:
                continue
            entries = values if isinstance(values, list) else [values]
            for index, value in enumerate(entries):
                # ' … ' joins verbatim pieces that a page break separated; each piece must be present.
                pieces = [piece for piece in str(value).split(' … ') if piece.strip()] if value else []
                if value and not all(any(_normalise_text(piece) in corpus for corpus in corpora) for piece in pieces):
                    report.add(
                        'error', 'statute.text_mismatch',
                        'Statutory text is not present verbatim (ignoring extraction whitespace) in its cited source.',
                        path=row.path, line=row.line, row_id=row.identifier, field=field_name,
                        entry=index, sources=available,
                    )


def _normalise_text(value: str) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', value)).strip()


def _source_text(root: Path, source: Mapping[str, Any]) -> str | None:
    from .pipeline import PipelineError, _extract_document

    original = _inside(root, source.get('file', ''))
    if original is None or not original.is_file():
        return None
    try:
        return re.sub(r'(?m)^--- PAGE \d+ ---$', '', _extract_document(original))
    except (OSError, PipelineError):
        return None


def _coverage_checks(data: Mapping[str, list[_Row]], report: ValidationReport, scope=None) -> None:
    provisions = {row.identifier: row for row in _rows(data, 'law/provisions.jsonl') if row.identifier}
    for act in ('BNS', 'BNSS', 'BSA'):
        if not any(row.data.get('act') == act for row in provisions.values()):
            report.add('error', 'coverage.missing_act', f'No provisions are registered for {act}.',
                       path='law/provisions.jsonl', act=act)
    schedule_rows = [row for row in _rows(data, 'law/schedule.jsonl')
                     if row.data.get('status') not in ('deprecated', 'conflict')]
    schedule_by_provision = {row.data.get('provision') for row in schedule_rows}
    elements = [row for row in _rows(data, 'law/elements.jsonl')
                if row.data.get('status') not in ('deprecated', 'conflict')]
    elements_by_id = {row.identifier: row for row in elements if row.identifier}
    tier_a = {row.data.get('provision') for row in elements if row.data.get('tier') == 'A'}

    bns_offences = {
        identifier for identifier, row in provisions.items()
        if str(row.data.get('act', '')).upper() == 'BNS' and _key(row.data.get('kind')) in OFFENCE_KINDS
    }
    if scope is not None:
        unknown = sorted(scope - bns_offences)
        for provision in unknown:
            report.add('error', 'scope.unknown', 'scope.json names a provision that is not a BNS offence.',
                       path='scope.json', row_id=provision)
        outside = sorted(bns_offences - scope)
        if outside:
            report.add('info', 'coverage.out_of_scope',
                       f'{len(outside)} BNS offences are outside this release scope; analysis withholds them.',
                       path='scope.json', count=len(outside))
        bns_offences = bns_offences & scope
    for provision in sorted(bns_offences - schedule_by_provision):
        row = provisions[provision]
        report.add(
            'error', 'coverage.schedule', 'BNS offence has no BNSS First Schedule row.',
            path=row.path, line=row.line, row_id=provision,
        )
    covered_by_elements = {row.data.get('provision') for row in elements}
    for provision in sorted(bns_offences - covered_by_elements):
        row = provisions[provision]
        if not any(s.data.get('provision') == provision
                   and covered_by_elements.intersection(s.data.get('checklist_provisions') or [])
                   for s in schedule_rows):
            report.add('error', 'coverage.offence_checklist', 'BNS offence has no element checklist.',
                       path='law/elements.jsonl', row_id=provision)
    if provisions and not bns_offences:
        report.add(
            'warning', 'coverage.offence_markers',
            'No BNS provision uses an offence/punishment kind, so complete schedule coverage cannot be proven.',
            path='law/provisions.jsonl',
        )

    paths = {
        'schedule': 'law/schedule.jsonl',
        'elements': 'law/elements.jsonl',
        'exceptions': 'law/exceptions.jsonl',
        'neighbours': 'law/neighbours.jsonl',
        'missing_information': 'fir/missing_info.jsonl',
        'procedure_rules': 'procedure/procedure_rules.jsonl',
    }
    for provision in sorted(provision for provision in tier_a if provision):
        source = provisions.get(provision)
        title = source.data.get('title') if source else provision
        schedule = next((row for row in schedule_rows if row.data.get('provision') == provision), None)
        max_years = schedule.data.get('max_years') if schedule else None
        for label, path in paths.items():
            if not any(row.data.get('status') not in ('deprecated', 'conflict')
                       and _applies(row.data, provision, title, max_years) for row in _rows(data, path)):
                report.add(
                    'error', f"coverage.tier_a.{label}",
                    f"Tier A offence lacks {label.replace('_', ' ')} coverage.",
                    path=path, row_id=provision,
                )
        element_ids = {identifier for identifier, row in elements_by_id.items() if row.data.get('provision') == provision}
        evidence = _rows(data, 'procedure/evidence_requirements.jsonl')
        if not any(set(row.data.get('applies_to_elements') or []) & element_ids for row in evidence):
            report.add(
                'error', 'coverage.tier_a.evidence_requirements',
                'Tier A offence lacks evidence requirements linked to its elements.',
                path='procedure/evidence_requirements.jsonl', row_id=provision,
            )

    tests = _rows(data, 'tests/golden_cases.jsonl')
    counts: Counter[str] = Counter()
    for row in tests:
        found = {
            item.get('provision') for item in row.data.get('expected_sections') or []
            if isinstance(item, dict) and item.get('provision')
        }
        counts.update(found)
    for provision in sorted(provision for provision in tier_a if provision):
        if counts[provision] < 3:
            report.add(
                'error', 'coverage.golden_cases', 'Tier A offence requires at least three golden cases.',
                path='tests/golden_cases.jsonl', row_id=provision, observed=counts[provision], required=3,
            )


def _applies(row: Mapping[str, Any], provision: str, title: Any, max_years: Any) -> bool:
    candidates: list[Any] = []
    for name in ('provision', 'applies_to', 'provisions'):
        value = row.get(name)
        candidates.extend(value if isinstance(value, list) else [value])
    if provision in candidates:
        return True
    if row.get('from') == provision:
        return True
    group = _key(row.get('offence_group'))
    if group and group in {_key(provision), _key(title)}:
        return True
    trigger = row.get('trigger')
    if isinstance(trigger, dict) and trigger.get('type') == 'max_punishment_years_gte':
        try:
            return float(max_years) >= float(trigger.get('value'))
        except (TypeError, ValueError):
            return False
    return False


def _old_law_checks(root: Path, data: Mapping[str, list[_Row]], report: ValidationReport) -> None:
    mapped = {
        row.data.get('old') for row in _rows(data, 'law/old_new_map.jsonl') if row.data.get('status') != 'deprecated'
    }
    referenced: set[str] = set()
    for row in _rows(data, 'cases/historical_cases.jsonl'):
        referenced.update(value for value in row.data.get('old_sections') or [] if isinstance(value, str))
    for row in _rows(data, 'interpretation/judgments.jsonl'):
        referenced.update(value for value in row.data.get('old_provisions') or [] if isinstance(value, str))
    inventory = root / 'law' / 'old_provisions.jsonl'
    if inventory.is_file():
        report.files_checked += 1
        try:
            for line in inventory.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    item = json.loads(line)
                    identifier = item.get('id') or item.get('provision')
                    if isinstance(identifier, str):
                        referenced.add(identifier)
        except (OSError, UnicodeError, json.JSONDecodeError, AttributeError) as error:
            report.add(
                'error', 'old_law.inventory_invalid', 'Old-law inventory cannot be read.',
                path='law/old_provisions.jsonl', error=type(error).__name__,
            )
    for identifier in sorted(referenced - mapped):
        report.add(
            'error', 'coverage.old_new_map', 'Referenced old-law provision has no current-law mapping.',
            path='law/old_new_map.jsonl', row_id=identifier,
        )


def _privacy_checks(root: Path, data: Mapping[str, list[_Row]], report: ValidationReport) -> None:
    files: dict[Path, tuple[str, int | None, str | None]] = {}
    for row in _rows(data, 'cases/historical_cases.jsonl'):
        _scan_privacy_text(
            str(row.data.get('summary') or ''), report, path=row.path, line=row.line, row_id=row.identifier,
        )
        if row.data.get('de_identified') is not True:
            report.add(
                'error', 'privacy.not_confirmed', 'Historical case is not marked de_identified=true.',
                path=row.path, line=row.line, row_id=row.identifier,
            )
        for file_name in row.data.get('documents') or []:
            candidate = _inside(root, file_name)
            if candidate is None or not candidate.is_relative_to(root / 'cases' / 'files'):
                report.add(
                    'error', 'privacy.unsafe_path', 'Historical case document must remain inside cases/files.',
                    path=row.path, line=row.line, row_id=row.identifier, file=file_name,
                )
            else:
                files[candidate] = (row.path, row.line, row.identifier)
    case_folder = root / 'cases' / 'files'
    if case_folder.is_dir():
        for candidate in case_folder.rglob('*'):
            if candidate.is_file():
                relative = candidate.relative_to(root).as_posix()
                if candidate.is_symlink() or candidate.resolve() not in files:
                    report.add('error', 'privacy.unregistered_file',
                               'Historical case files must be registered and cannot be symlinks.', path=relative)
    for path, context in files.items():
        relative, line, row_id = context
        if not path.is_file():
            report.add(
                'error', 'privacy.file_missing', 'Registered historical case file does not exist.',
                path=relative, line=line, row_id=row_id, file=str(path),
            )
            continue
        text = _document_text(path)
        if text is None or not text.strip():
            report.add(
                'error', 'privacy.unscannable', 'Historical case file could not be text-scanned for identifiers.',
                path=path.relative_to(root).as_posix(), row_id=row_id,
            )
            continue
        _scan_privacy_text(text, report, path=path.relative_to(root).as_posix(), row_id=row_id)


def _document_text(path: Path) -> str | None:
    try:
        suffix = path.suffix.casefold()
        if suffix in {'.txt', '.md', '.json', '.jsonl', '.csv', '.html', '.xml'}:
            return path.read_text(encoding='utf-8')
        if suffix == '.pdf':
            from pypdf import PdfReader

            return '\n'.join(page.extract_text() or '' for page in PdfReader(path).pages)
        if suffix == '.docx':
            with ZipFile(path) as archive:
                xml = archive.read('word/document.xml').decode('utf-8', 'replace')
            return re.sub(r'<[^>]+>', ' ', xml)
    except (OSError, UnicodeError, BadZipFile, KeyError, ValueError):
        return None
    return None


def _scan_privacy_text(
    text: str,
    report: ValidationReport,
    *,
    path: str,
    line: int | None = None,
    row_id: str | None = None,
) -> None:
    kinds = r'(?:PERSON|NAME|ADDRESS|PHONE|ID|VEHICLE|EMAIL|DOB|ACCOUNT)'
    scrubbed = re.sub(
        rf'(?:⟦{kinds}[^⟧]{{0,30}}⟧|(?:<|\[|\{{){kinds}[^>\]\}}]{{0,30}}(?:>|\]|\}}))',
        ' ', text, flags=re.I,
    )
    for label, pattern in PRIVACY_PATTERNS:
        match = pattern.search(scrubbed)
        if match:
            report.add(
                'error', 'privacy.identifier', f"Possible {label.replace('_', ' ')} remains in historical data.",
                path=path, line=line, row_id=row_id, kind=label,
            )


def _release_checks(root: Path, sources: Mapping[str, _Row], report: ValidationReport) -> None:
    from .pipeline import JSONL_FILES, _read_jsonl, _release_files, PipelineError

    path = root / 'RELEASE.json'
    if not path.is_file():
        report.add('warning', 'release.missing', 'RELEASE.json has not been created yet.', path='RELEASE.json')
        return
    report.files_checked += 1
    try:
        release = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        report.add(
            'error', 'release.invalid', 'RELEASE.json is not valid UTF-8 JSON.',
            path='RELEASE.json', error=type(error).__name__,
        )
        return
    if not isinstance(release, dict):
        report.add('error', 'release.invalid', 'RELEASE.json must contain an object.', path='RELEASE.json')
        return
    if not str(release.get('kb_version') or '').strip():
        report.add('error', 'release.version', 'Release requires a kb_version.', path='RELEASE.json')
    if _date(release.get('date')) is None:
        report.add('error', 'release.date', 'Release requires an ISO calendar date.', path='RELEASE.json')
    source_ids = release.get('sources_used')
    if not isinstance(source_ids, list) or sorted(sources) != source_ids:
        report.add('error', 'release.sources', 'Release source list differs from the source registry.', path='RELEASE.json')
    try:
        counts = {table: len(_read_jsonl(root, table)) for table in JSONL_FILES}
    except (OSError, UnicodeError, PipelineError):
        counts = None  # The table reader already reported these errors.
    if counts is not None and release.get('counts') != counts:
        report.add('error', 'release.counts', 'Release row counts differ from the KB tables.', path='RELEASE.json')
    checksums = release.get('checksums')
    if not isinstance(checksums, dict) or not checksums:
        report.add('error', 'release.checksums', 'Release requires a non-empty checksums object.', path='RELEASE.json')
        return
    expected_paths = {path.relative_to(root).as_posix() for path in _release_files(root)} - {'RELEASE.json'}
    if checksums.keys() != expected_paths:
        report.add('error', 'release.file_set', 'Release checksums do not cover exactly the packaged files.',
                   path='RELEASE.json', missing=sorted(expected_paths - checksums.keys()),
                   extra=sorted(checksums.keys() - expected_paths))
    for file_name, expected in checksums.items():
        target = _inside(root, file_name)
        if target is None:
            report.add(
                'error', 'release.unsafe_path', 'Release checksum path must remain inside the KB folder.',
                path='RELEASE.json', file=file_name,
            )
        elif not target.is_file():
            report.add(
                'error', 'release.file_missing', 'Release checksum references a missing file.',
                path='RELEASE.json', file=file_name,
            )
        elif not isinstance(expected, str):
            report.add(
                'error', 'release.checksum_mismatch', 'Release file checksum must be a hexadecimal string.',
                path='RELEASE.json', file=file_name,
            )
        else:
            observed = file_digest(target)
            if observed != expected.casefold():
                report.add(
                    'error', 'release.checksum_mismatch', 'Release file checksum does not match.',
                    path='RELEASE.json', file=file_name, expected=expected, observed=observed,
                )


def _conflict_checks(root: Path, data: Mapping[str, list[_Row]], report: ValidationReport) -> None:
    conflicts = [row for rows in data.values() for row in rows if row.data.get('status') == 'conflict']
    path = root / 'reports' / 'conflicts.md'
    if not path.is_file():
        report.add(
            'error' if conflicts else 'warning', 'conflict.report_missing',
            'reports/conflicts.md is required to record unresolved conflicts.', path='reports/conflicts.md',
        )
        return
    report.files_checked += 1
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        report.add(
            'error', 'conflict.report_unreadable', 'Conflict report is not readable UTF-8.',
            path='reports/conflicts.md',
        )
        return
    for row in conflicts:
        if row.identifier and row.identifier not in text:
            report.add(
                'error', 'conflict.not_reported', 'Conflict row is absent from reports/conflicts.md.',
                path='reports/conflicts.md', row_id=row.identifier,
            )


def validate_kb(
    root: str | Path,
    *,
    registry: Mapping[str | Path, Any] | None = None,
) -> ValidationReport:
    """Validate a KB folder without modifying it.

    The result is fail-closed: missing contract files, malformed rows, broken
    citations, unverifiable statute text, privacy risks, and incomplete release
    conditions are errors. Warnings identify build-stage omissions that do not
    make already-present legal rows unsafe.
    """

    folder = Path(root).resolve()
    report = ValidationReport(str(folder))
    if not folder.is_dir():
        report.add('error', 'root.missing', 'Knowledge-base root folder does not exist.', path=str(folder))
        return report
    if registry is None:
        try:
            from .schema import REGISTRY

            registry = REGISTRY
        except (ImportError, AttributeError) as error:
            report.add(
                'error', 'schema.registry', 'KB schema registry is unavailable.',
                path='spandan/kb/schema.py', error=type(error).__name__,
            )
            return report
    if not registry:
        report.add('error', 'schema.registry_empty', 'KB schema registry contains no data files.')
        return report

    data = _load_rows(folder, registry, report)
    sources = _source_checks(folder, data, report)
    _citation_checks(data, sources, report)
    _date_checks(data, report)
    _link_checks(data, report)
    _duplicate_checks(data, report)
    _statute_text_checks(folder, data, sources, report)
    _coverage_checks(data, report, load_scope(folder))
    _old_law_checks(folder, data, report)
    _privacy_checks(folder, data, report)
    _release_checks(folder, sources, report)
    _conflict_checks(folder, data, report)
    report.findings.sort(key=lambda finding: (
        {'error': 0, 'warning': 1, 'info': 2}[finding.severity],
        finding.path or '', finding.line or 0, finding.code,
    ))
    return report


__all__ = ['Finding', 'ValidationReport', 'validate_kb']
