"""Strict data contracts for the versioned SPANDAN legal knowledge base.

The models in this module describe the JSON Lines files in the KB build brief.
They validate structure and provenance only; they do not assert that a legal
proposition is correct or grant expert approval.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


Identifier = Annotated[
    str,
    Field(min_length=2, max_length=180, pattern=r"^[A-Za-z0-9][A-Za-z0-9:._()/\-]*$"),
]
NonEmpty = Annotated[str, Field(min_length=1)]
Status = Literal['draft', 'ready_for_review', 'approved', 'conflict', 'deprecated']
ChecklistTier = Literal['A', 'B']
AuthorityTier = Annotated[int, Field(ge=1, le=5)]


class KBModel(BaseModel):
    """Base class shared by all KB rows and embedded values."""

    model_config = ConfigDict(
        extra='forbid', str_strip_whitespace=True, validate_assignment=True, populate_by_name=True,
    )


class SourceRef(KBModel):
    source_id: Identifier
    locator: NonEmpty


class RuleRow(KBModel):
    """Versioned, cited row that can influence an officer-facing result."""

    id: Identifier
    version: int = Field(ge=1)
    effective_from: date
    effective_to: date | None
    sources: list[SourceRef] = Field(min_length=1)
    authority_tier: AuthorityTier
    status: Status
    tier: ChecklistTier | None = None
    drafted_by: str | None = Field(default=None, min_length=1, max_length=200)
    approved_by: str | None = Field(default=None, min_length=1, max_length=200)
    approved_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @model_validator(mode='after')
    def check_dates_and_approval(self):
        if self.effective_to is not None and self.effective_from > self.effective_to:
            raise ValueError('effective_from must not be after effective_to')
        if self.status == 'approved' and not (self.approved_by and self.approved_at):
            raise ValueError('approved rows require approved_by and approved_at')
        if self.status != 'approved' and (self.approved_by or self.approved_at):
            raise ValueError('approval metadata is only valid on approved rows')
        return self


def _relative_path(value: str) -> str:
    if '\\' in value:
        raise ValueError('paths must use forward slashes')
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or '..' in path.parts or '.' in path.parts:
        raise ValueError('path must be a normalized relative POSIX path')
    return str(path)


class SourceRecord(KBModel):
    source_id: Identifier
    title: NonEmpty
    publisher: NonEmpty
    url: NonEmpty
    authority_tier: AuthorityTier
    accessed: date
    file: NonEmpty
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    licence: NonEmpty

    @field_validator('url')
    @classmethod
    def official_url(cls, value: str) -> str:
        if not value.startswith(('https://', 'http://')):
            raise ValueError('source URL must use HTTP or HTTPS')
        return value

    @field_validator('file')
    @classmethod
    def relative_file(cls, value: str) -> str:
        return _relative_path(value)


class ProvisionRow(RuleRow):
    act: Literal['BNS', 'BNSS', 'BSA', 'GPA']  # GPA: Gujarat Prohibition Act, 1949
    section: NonEmpty
    subsection: str | None = Field(default=None, min_length=1, max_length=100)
    title: NonEmpty
    kind: Literal['provision', 'definition', 'offence', 'punishment', 'exception', 'procedure', 'evidence', 'schedule']
    text: NonEmpty
    explanations: list[str] = Field(default_factory=list)
    illustrations: list[str] = Field(default_factory=list)
    provisos: list[str] = Field(default_factory=list)
    linked: list[Identifier] = Field(default_factory=list)


class ScheduleRow(RuleRow):
    provision: Identifier
    checklist_provisions: list[Identifier] = Field(default_factory=list)
    offence: NonEmpty
    punishment: NonEmpty
    max_years: float | None = Field(default=None, ge=0)
    cognizable: bool
    bailable: bool
    compoundable: str | bool
    triable_by: NonEmpty


class ElementRow(RuleRow):
    provision: Identifier
    order: int = Field(ge=1)
    element: NonEmpty
    must_be: Literal['reported', 'inferred', 'reported_or_inferred']
    may_be_inferred: bool
    inference_basis: str | None = Field(default=None, min_length=1)
    evidence_hint: str | None = Field(default=None, min_length=1)
    question_if_missing: str | None = Field(default=None, min_length=1)

    @model_validator(mode='after')
    def check_inference(self):
        if self.may_be_inferred and not self.inference_basis:
            raise ValueError('inferable elements require inference_basis')
        if not self.may_be_inferred and self.must_be == 'inferred':
            raise ValueError('an inferred element must allow inference')
        return self


class ExceptionRow(RuleRow):
    applies_to: list[Identifier] = Field(min_length=1)
    exception: NonEmpty
    facts_that_raise_it: NonEmpty


class NeighbourRow(RuleRow):
    from_provision: Identifier = Field(alias='from')
    to: Identifier
    relation: Literal['alternative', 'aggravated_form', 'lesser_form', 'overlap', 'exclusion']
    distinguishing_facts: NonEmpty
    question_to_distinguish: NonEmpty


class OldNewMapRow(RuleRow):
    old: Identifier
    new: list[Identifier] = Field(default_factory=list)
    relation: Literal['equivalent', 'split', 'merged', 'modified', 'new', 'repealed']
    note: str = ''

    @model_validator(mode='after')
    def check_targets(self):
        if self.relation == 'repealed' and self.new:
            raise ValueError('a repealed provision cannot have a current-law target')
        if self.relation != 'repealed' and not self.new:
            raise ValueError('a non-repealed mapping requires at least one current-law target')
        return self


class SpecialLawDetectionRow(RuleRow):
    law: NonEmpty
    signals: list[str] = Field(min_length=1)
    action: NonEmpty


TriggerValue = bool | int | float | str | list[str]


class Trigger(KBModel):
    type: Identifier
    value: TriggerValue


class InvestigationField(KBModel):
    id: Identifier
    label: NonEmpty
    kind: Literal['text', 'date', 'integer', 'confirmation'] = 'text'
    required: bool = False


class InvestigationSpec(KBModel):
    jurisdiction: str | None = None
    instructions: NonEmpty
    prerequisites: list[Identifier] = Field(default_factory=list)
    fields: list[InvestigationField] = Field(default_factory=list)
    attachment_kinds: list[Literal['document', 'photo', 'video', 'audio', 'other']] = Field(default_factory=list)
    due_days_after_registration: int | None = Field(default=None, ge=0, le=3650)
    requires_confirmation: bool = False

    @model_validator(mode='after')
    def distinct_entries(self):
        for entries in ([field.id for field in self.fields], self.prerequisites, self.attachment_kinds):
            if len(entries) != len(set(entries)):
                raise ValueError('Investigation fields, prerequisites and attachment kinds must be unique.')
        return self


class ReportTemplate(KBModel):
    jurisdiction: str | None = None
    fields: list[InvestigationField] = Field(min_length=1, max_length=50)

    @model_validator(mode='after')
    def unique_fields(self):
        if len({field.id for field in self.fields}) != len(self.fields):
            raise ValueError('Report field IDs must be unique.')
        return self


class ProcedureRuleRow(RuleRow):
    step: NonEmpty
    legal_basis: Identifier
    applies_to: list[Identifier] = Field(default_factory=list)
    trigger: Trigger
    deadline: str | None = Field(default=None, min_length=1)
    responsible_rank: str | None = Field(default=None, min_length=1)
    proof_of_completion: list[str] = Field(min_length=1)
    mandatory: bool
    investigation: InvestigationSpec | None = None
    report_template: ReportTemplate | None = None


class EvidenceRequirementRow(RuleRow):
    applies_when: NonEmpty
    requirement: NonEmpty
    legal_basis: Identifier
    applies_to_elements: list[Identifier] = Field(default_factory=list)
    annexure_kind: Literal['document', 'photo', 'video', 'audio', 'other'] | None = None


class FirFieldRow(RuleRow):
    order: int = Field(ge=1)
    field: NonEmpty
    subfields: list[str] = Field(default_factory=list)
    required: bool
    filled_from: NonEmpty
    if_missing: NonEmpty


class DraftingRuleRow(RuleRow):
    rule: NonEmpty
    example_good: NonEmpty
    example_bad: NonEmpty


class MissingInfoRow(RuleRow):
    offence_group: NonEmpty
    applies_to: list[Identifier] = Field(default_factory=list)
    ask: NonEmpty
    why: NonEmpty


class JudgmentRow(RuleRow):
    citation: NonEmpty
    url: NonEmpty
    provisions: list[Identifier] = Field(min_length=1)
    old_provisions: list[Identifier] = Field(default_factory=list)
    elements: list[Identifier] = Field(default_factory=list)
    holding_summary: NonEmpty
    key_paragraphs: list[str] = Field(min_length=1)

    @field_validator('url')
    @classmethod
    def judgment_url(cls, value: str) -> str:
        if not value.startswith(('https://', 'http://')):
            raise ValueError('judgment URL must use HTTP or HTTPS')
        return value


class GlossaryRow(RuleRow):
    en: NonEmpty
    hi: list[str] = Field(default_factory=list)
    gu: list[str] = Field(default_factory=list)
    transliterations: list[str] = Field(default_factory=list)
    note: str = ''


class ChunkRow(KBModel):
    chunk_id: Identifier
    text: NonEmpty
    source_id: Identifier
    locator: NonEmpty
    act: Literal['BNS', 'BNSS', 'BSA', 'GPA'] | None = None
    provisions: list[Identifier] = Field(default_factory=list)
    kind: Literal['statute', 'judgment', 'sop', 'handbook', 'form', 'commentary']
    authority_tier: AuthorityTier
    effective_from: date
    effective_to: date | None
    language: str = Field(min_length=2, max_length=12)

    @model_validator(mode='after')
    def check_dates(self):
        if self.effective_to is not None and self.effective_from > self.effective_to:
            raise ValueError('effective_from must not be after effective_to')
        return self


class HistoricalCaseRow(KBModel):
    case_id: Identifier
    year: int = Field(ge=1900, le=2200)
    documents: list[str] = Field(min_length=1)
    summary: NonEmpty
    old_sections: list[Identifier] = Field(default_factory=list)
    mapped_sections: list[Identifier] = Field(default_factory=list)
    sections_confirmed_by_expert: bool
    outcome: Literal['reported', 'investigating', 'closed', 'chargesheeted', 'acquitted', 'convicted', 'unknown']
    de_identified: bool

    @field_validator('documents')
    @classmethod
    def relative_documents(cls, values: list[str]) -> list[str]:
        return [_relative_path(value) for value in values]


ElementState = Literal['reported', 'inferred', 'missing', 'not_applicable']


class ExpectedSection(KBModel):
    provision: Identifier
    status: Literal['possible', 'recommended', 'withheld']
    elements: dict[Identifier, ElementState] = Field(default_factory=dict)


class ExpectedWithheld(KBModel):
    provision: Identifier
    reason: NonEmpty


class GoldenCaseRow(KBModel):
    case_id: Identifier
    facts: list[str] = Field(min_length=1)
    offence_date: date
    expected_sections: list[ExpectedSection] = Field(default_factory=list)
    expected_withheld: list[ExpectedWithheld] = Field(default_factory=list)
    expected_questions: list[str] = Field(default_factory=list)
    expected_steps: list[Identifier] = Field(default_factory=list)
    written_by: NonEmpty
    checked_by: str | None = Field(default=None, min_length=1)


REGISTRY: dict[str, type[BaseModel]] = {
    'sources/sources.jsonl': SourceRecord,
    'law/provisions.jsonl': ProvisionRow,
    'law/schedule.jsonl': ScheduleRow,
    'law/elements.jsonl': ElementRow,
    'law/exceptions.jsonl': ExceptionRow,
    'law/neighbours.jsonl': NeighbourRow,
    'law/old_new_map.jsonl': OldNewMapRow,
    'law/special_law_detection.jsonl': SpecialLawDetectionRow,
    'procedure/procedure_rules.jsonl': ProcedureRuleRow,
    'procedure/evidence_requirements.jsonl': EvidenceRequirementRow,
    'fir/fir_fields.jsonl': FirFieldRow,
    'fir/drafting_rules.jsonl': DraftingRuleRow,
    'fir/missing_info.jsonl': MissingInfoRow,
    'interpretation/judgments.jsonl': JudgmentRow,
    'language/glossary.jsonl': GlossaryRow,
    'corpus/chunks.jsonl': ChunkRow,
    'cases/historical_cases.jsonl': HistoricalCaseRow,
    'tests/golden_cases.jsonl': GoldenCaseRow,
}

