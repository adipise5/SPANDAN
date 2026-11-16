"""Import reviewed statute boundaries from a registered source."""

import hashlib
import json
import re
import unicodedata
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .io import load_table, write_table
from .pipeline import PipelineError, _extract_document, _file_sha256, _inside
from .schema import ProvisionRow


PAGE_JOIN = ' … '


class Span(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class ProvisionBoundary(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    section: str
    subsection: str | None = None
    title: str
    kind: str
    locator: str
    effective_from: str
    effective_to: str | None = None
    version: int = 1
    body: Span | list[Span]  # several spans when printing artefacts (page headers, margin notes) interrupt a section
    provisos: list[Span] = Field(default_factory=list)
    explanations: list[Span] = Field(default_factory=list)
    illustrations: list[Span] = Field(default_factory=list)
    linked: list[str] = Field(default_factory=list)


def import_statute(root, manifest_path):
    """Append draft rows using offsets in checksum-pinned extracted text."""
    root = Path(root).resolve()
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    if not isinstance(manifest, dict) or set(manifest) != {'source_id', 'extracted_sha256', 'act', 'provisions'}:
        raise PipelineError('Expected source_id, extracted_sha256, act and provisions in the boundary manifest.')
    sources = {source.source_id: source for source in load_table(root, 'sources/sources.jsonl')}
    source_id = manifest['source_id']
    source = sources.get(source_id) if isinstance(source_id, str) else None
    if not source or source.authority_tier != 1:
        raise PipelineError('Statutes require a registered Tier 1 source.')
    original = _inside(root, source.file)
    if _file_sha256(original) != source.sha256:
        raise PipelineError('Original source checksum has changed.')
    extracted = _inside(root, f'sources/extracted/{source_id}.txt').read_bytes()
    if hashlib.sha256(extracted).hexdigest() != manifest['extracted_sha256']:
        raise PipelineError('Extracted text checksum differs from the boundary manifest.')
    text = extracted.decode('utf-8')
    # Confirm the offset reference is still the extraction of the original.
    if text != unicodedata.normalize('NFC', _extract_document(original)).rstrip() + '\n':
        raise PipelineError('Extracted text differs from the registered original. Run extract again.')

    def get_text(span):
        if isinstance(span, list):
            # Pieces separated by page breaks; each stays verbatim, joined with PAGE_JOIN.
            return PAGE_JOIN.join(get_text(part) for part in span)
        if not span.start < span.end <= len(text):
            raise PipelineError('Statute boundary is outside the extracted text.')
        value = re.sub(r'(?m)^--- PAGE \d+ ---$', '', text[span.start:span.end]).strip()
        if not value:
            raise PipelineError('Statute boundary contains no text.')
        return value

    act = manifest['act']
    boundaries = manifest['provisions']
    if not isinstance(boundaries, list) or not boundaries:
        raise PipelineError('Provide at least one reviewed provision boundary.')
    table = 'law/provisions.jsonl'
    existing = load_table(root, table)
    by_id = {(row.id, row.version): row for row in existing}
    added = []
    for raw in boundaries:
        boundary = ProvisionBoundary.model_validate(raw)
        data = boundary.model_dump(exclude={'body', 'locator', 'provisos', 'explanations', 'illustrations'})
        row = ProvisionRow.model_validate({
            **data, 'act': act, 'text': get_text(boundary.body),
            **{field: [get_text(span) for span in getattr(boundary, field)]
               for field in ('provisos', 'explanations', 'illustrations')},
            'sources': [{'source_id': source.source_id, 'locator': boundary.locator}],
            'authority_tier': source.authority_tier, 'status': 'draft',
        })
        key = (row.id, row.version)
        if key in by_id:
            if by_id[key] == row:
                continue
            raise PipelineError(f'{row.id} version {row.version} already exists with different data.')
        by_id[key] = row
        added.append(row)
    if added:
        write_table(root, table, [*existing, *added])
    return len(added)
